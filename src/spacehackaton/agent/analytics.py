"""Аналитические вычисления поверх документов и балансов BankClient."""

from __future__ import annotations

import statistics
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from spacehackaton.agent.document_data import (
    ATTR_AMOUNT,
    ATTR_COUNTERPARTY,
    ATTR_COUNTERPARTY_ACCOUNT,
    ATTR_CUSTOMER_ACCOUNT,
    DocumentView,
    counterparty_key,
    document_payload,
    fetch_document_views_meta,
    group_by_currency,
    group_label,
    is_effective_payment,
    is_signable_status,
    is_terminal_status,
    iso_date,
    money,
    sum_amounts,
)
from spacehackaton.agent.tool_schemas import (
    CURRENCY_ALPHA_TO_ISO,
    CheckFundsArgs,
    ComparePeriodsArgs,
    CounterpartyProfileArgs,
    DocumentsSummaryArgs,
    ExplainDocumentArgs,
    FindAnomaliesArgs,
    ForecastCashflowArgs,
    SearchDocumentsArgs,
)
from spacehackaton.client import BankApiException, BankClient


def search_documents(bank_client: BankClient, params: SearchDocumentsArgs) -> dict[str, Any]:
    views, truncated = fetch_document_views_meta(
        bank_client,
        params.client_id,
        date_from=params.date_from,
        date_to=params.date_to,
    )
    matched = [
        view
        for view in views
        if _matches_search(view, params)
        and (params.status is not None or is_effective_payment(view))
    ]

    present = [view for view in matched if _sort_value(view, params.sort_by) is not None]
    absent = [view for view in matched if _sort_value(view, params.sort_by) is None]
    # Банк отдаёт документы по возрастанию id, а у документов одного дня дата совпадает:
    # без id «последним» оказывался самый ранний документ дня.
    present.sort(
        key=lambda view: (_sort_value(view, params.sort_by), view.id),  # type: ignore[arg-type, return-value]
        reverse=params.descending,
    )
    ordered = present + absent

    return {
        "total_matched": len(ordered),
        "returned": min(len(ordered), params.limit),
        "truncated": truncated,
        "documents": [document_payload(view) for view in ordered[: params.limit]],
    }


def documents_summary(bank_client: BankClient, params: DocumentsSummaryArgs) -> dict[str, Any]:
    views, truncated = fetch_document_views_meta(
        bank_client,
        params.client_id,
        date_from=params.date_from,
        date_to=params.date_to,
    )
    filtered = [
        view
        for view in views
        if _in_period(view.effective_date, params.date_from, params.date_to)
        and (params.group_by == "status" or is_effective_payment(view))
    ]

    currencies: dict[str, Any] = {}
    for currency, items in sorted(group_by_currency(filtered).items()):
        currencies[currency] = {
            **_summary(items),
            "groups": _group_summary(items, params.group_by, params.top_n),
        }

    return {
        "documents": len(filtered),
        "truncated": truncated,
        "period": {
            "date_from": iso_date(params.date_from),
            "date_to": iso_date(params.date_to),
        },
        "group_by": params.group_by,
        "currencies": currencies,
    }


def forecast_cashflow(bank_client: BankClient, params: ForecastCashflowArgs) -> dict[str, Any]:
    client = bank_client.get_client(params.client_id)
    accounts = (
        [params.account_number] if params.account_number is not None else list(client.accounts)
    )
    today = date.today()
    history_start = today - timedelta(days=params.history_days)
    horizon_end = today + timedelta(days=params.horizon_days)
    views, truncated = fetch_document_views_meta(bank_client, params.client_id)
    effective_views = [view for view in views if is_effective_payment(view)]
    has_account_attr = any(view.customer_account for view in effective_views)

    result: list[dict[str, Any]] = []
    for account in accounts:
        try:
            balance = bank_client.get_balance(account)
        except BankApiException as exc:
            result.append({"account": account, "error": exc.api_error.message})
            continue

        account_views = _filter_views_for_account(
            effective_views,
            account=account,
            currency_alpha=balance.currency.alpha_code,
            currency_code=balance.currency.code,
            has_account_attr=has_account_attr,
            total_accounts=len(client.accounts),
        )
        history = [
            view
            for view in account_views
            if view.amount is not None
            and view.effective_date is not None
            and history_start <= view.effective_date <= today
        ]
        history_ids = {view.id for view in history}
        spent = sum_amounts(history)
        observed_days = _observed_days(history, today, params.history_days)
        average_daily = spent / observed_days if observed_days else Decimal(0)

        upcoming = _upcoming_for_account(
            account_views,
            today=today,
            horizon_end=horizon_end,
            exclude_ids=history_ids,
        )
        upcoming_total = sum_amounts(upcoming)
        available = balance.balance - upcoming_total
        projected = available - average_daily * params.horizon_days

        result.append(
            {
                "account": account,
                "currency": balance.currency.alpha_code or balance.currency.code,
                "balance": money(balance.balance),
                "history_payments": len(history),
                "history_spent": money(spent),
                "history_observed_days": observed_days,
                "average_daily_outflow": money(average_daily),
                "upcoming_payments_count": len(upcoming),
                "upcoming_payments_total": money(upcoming_total),
                "horizon_days": params.horizon_days,
                "projected_balance": money(projected),
                "days_until_zero": (
                    max(0, int(available / average_daily)) if average_daily > 0 else None
                ),
                "sufficient": projected >= 0,
                "upcoming_payments": [document_payload(view) for view in upcoming[:10]],
            }
        )

    return {
        "as_of": today.isoformat(),
        "truncated": truncated,
        "assumption": "Учитываются только проведённые/принятые исходящие платежи; поступления не прогнозируются.",
        "accounts": result,
    }


def check_funds(bank_client: BankClient, params: CheckFundsArgs) -> dict[str, Any]:
    client = bank_client.get_client(params.client_id)
    accounts = (
        [params.account_number] if params.account_number is not None else list(client.accounts)
    )
    today = date.today()
    horizon_end = today + timedelta(days=params.horizon_days)
    views, truncated = fetch_document_views_meta(bank_client, params.client_id)
    effective_views = [view for view in views if is_effective_payment(view)]
    has_account_attr = any(view.customer_account for view in effective_views)

    result: list[dict[str, Any]] = []
    for account in accounts:
        try:
            balance = bank_client.get_balance(account)
        except BankApiException as exc:
            result.append({"account": account, "error": exc.api_error.message})
            continue

        currency = balance.currency.alpha_code or balance.currency.code
        if params.currency is not None and params.currency.casefold() not in {
            currency.casefold(),
            balance.currency.code.casefold(),
        }:
            continue

        account_views = _filter_views_for_account(
            effective_views,
            account=account,
            currency_alpha=balance.currency.alpha_code,
            currency_code=balance.currency.code,
            has_account_attr=has_account_attr,
            total_accounts=len(client.accounts),
        )
        upcoming = _upcoming_for_account(
            account_views, today=today, horizon_end=horizon_end
        )
        upcoming_total = sum_amounts(upcoming) if params.include_upcoming else Decimal(0)
        available = balance.balance - upcoming_total

        result.append(
            {
                "account": account,
                "currency": currency,
                "balance": money(balance.balance),
                "upcoming_payments_total": money(upcoming_total),
                "available": money(available),
                "requested_amount": money(params.amount),
                "sufficient": available >= params.amount,
                "shortfall": money(max(Decimal(0), params.amount - available)),
            }
        )

    return {
        "requested_amount": money(params.amount),
        "currency": params.currency,
        "include_upcoming": params.include_upcoming,
        "horizon_days": params.horizon_days,
        "truncated": truncated,
        "accounts": result,
    }


def find_anomalies(bank_client: BankClient, params: FindAnomaliesArgs) -> dict[str, Any]:
    today = date.today()
    start = today - timedelta(days=params.history_days)
    raw_views, truncated = fetch_document_views_meta(
        bank_client, params.client_id, date_from=start, date_to=today
    )
    views = [
        view
        for view in raw_views
        if is_effective_payment(view)
        and view.amount is not None
        and view.effective_date is not None
        and start <= view.effective_date <= today
        and (view.counterparty or view.counterparty_unp)
    ]

    by_counterparty: dict[tuple[str, str], list[DocumentView]] = defaultdict(list)
    for view in views:
        by_counterparty[(counterparty_key(view), view.currency or "UNKNOWN")].append(view)

    anomalies: list[dict[str, Any]] = []
    for items in by_counterparty.values():
        if len(items) < params.min_history:
            continue
        amounts = [float(view.amount) for view in items if view.amount is not None]
        if len(amounts) < 2:
            continue

        # Leave-one-out: текущий платёж не включается в среднее и разброс,
        # иначе при N=3..4 выброс сам занижает свой z-score ниже 2.0.
        for idx, view in enumerate(items):
            if view.amount is None:
                continue
            others = [val for j, val in enumerate(amounts) if j != idx]
            baseline_mean = statistics.mean(others)
            baseline_std = statistics.pstdev(others) if len(others) > 1 else 0.0
            current = float(view.amount)
            if baseline_std > 0:
                z_score = (current - baseline_mean) / baseline_std
            elif baseline_mean > 0 and current > baseline_mean:
                z_score = current / baseline_mean
            else:
                z_score = 0.0

            if abs(z_score) < params.z_threshold:
                continue
            anomalies.append(
                {
                    "document": document_payload(view),
                    "counterparty": view.counterparty,
                    "counterparty_average": money(Decimal(str(round(baseline_mean, 2)))),
                    "counterparty_std": money(Decimal(str(round(baseline_std, 2)))),
                    "history_count": len(items),
                    "z_score": round(z_score, 2),
                }
            )

    anomalies.sort(key=lambda item: abs(item["z_score"]), reverse=True)

    duplicate_groups: dict[
        tuple[str, str, Decimal | None, date | None], list[DocumentView]
    ] = defaultdict(list)
    for view in views:
        duplicate_groups[
            (
                counterparty_key(view),
                view.currency or "UNKNOWN",
                view.amount,
                view.effective_date,
            )
        ].append(view)

    duplicates = [
        {
            "count": len(group),
            "documents": [document_payload(view) for view in group],
        }
        for group in duplicate_groups.values()
        if len(group) > 1
    ]
    duplicates.sort(key=lambda item: item["count"], reverse=True)

    return {
        "analyzed_documents": len(views),
        "truncated": truncated,
        "z_threshold": params.z_threshold,
        "anomalies": anomalies[: params.limit],
        "duplicates": duplicates[: params.limit],
    }


def compare_periods(bank_client: BankClient, params: ComparePeriodsArgs) -> dict[str, Any]:
    views, truncated = fetch_document_views_meta(bank_client, params.client_id)
    effective = [view for view in views if is_effective_payment(view)]
    period_a = [
        view
        for view in effective
        if view.effective_date is not None
        and params.period_a_from <= view.effective_date <= params.period_a_to
    ]
    period_b = [
        view
        for view in effective
        if view.effective_date is not None
        and params.period_b_from <= view.effective_date <= params.period_b_to
    ]

    return {
        "truncated": truncated,
        "period_a": {
            "date_from": iso_date(params.period_a_from),
            "date_to": iso_date(params.period_a_to),
            "documents": len(period_a),
        },
        "period_b": {
            "date_from": iso_date(params.period_b_from),
            "date_to": iso_date(params.period_b_to),
            "documents": len(period_b),
        },
        "currencies": _compare_currencies(period_a, period_b, params.top_n),
    }


def counterparty_profile(
    bank_client: BankClient, params: CounterpartyProfileArgs
) -> dict[str, Any]:
    today = date.today()
    start = today - timedelta(days=params.history_days)
    needle = params.counterparty.casefold()
    views, truncated = fetch_document_views_meta(
        bank_client, params.client_id, date_from=start, date_to=today
    )
    matched = [
        view
        for view in views
        if is_effective_payment(view)
        and view.effective_date is not None
        and start <= view.effective_date <= today
        and (
            needle in (view.counterparty or "").casefold()
            or needle in (view.counterparty_unp or "").casefold()
        )
    ]

    grouped: dict[str, list[DocumentView]] = defaultdict(list)
    for view in matched:
        grouped[counterparty_key(view)].append(view)

    profiles: list[dict[str, Any]] = []
    for items in grouped.values():
        dates = [view.effective_date for view in items if view.effective_date is not None]
        last_item = max(
            items, key=lambda view: (view.effective_date or date.min, view.id)
        )
        purposes = Counter(view.purpose for view in items if view.purpose)

        currency_totals: dict[str, Any] = {}
        for currency, currency_items in group_by_currency(items).items():
            monthly: dict[str, Decimal] = defaultdict(lambda: Decimal(0))
            for view in currency_items:
                if view.effective_date is not None and view.amount is not None:
                    monthly[view.effective_date.strftime("%Y-%m")] += view.amount
            currency_totals[currency] = {
                **_summary(currency_items),
                "monthly": [
                    {"month": month, "total": money(total)}
                    for month, total in sorted(monthly.items())
                ],
            }

        profiles.append(
            {
                "counterparty": items[0].counterparty,
                "unp": items[0].counterparty_unp,
                "payments": len(items),
                "currencies": currency_totals,
                "first_payment": iso_date(min(dates)) if dates else None,
                "last_payment": iso_date(last_item.effective_date),
                "last_amount": money(last_item.amount),
                "top_purposes": [
                    {"purpose": purpose, "count": count}
                    for purpose, count in purposes.most_common(5)
                ],
            }
        )

    profiles.sort(key=lambda profile: profile["payments"], reverse=True)
    return {
        "query": params.counterparty,
        "truncated": truncated,
        "profiles": profiles[:10],
    }


def explain_document(bank_client: BankClient, params: ExplainDocumentArgs) -> dict[str, Any]:
    views = fetch_document_views_meta(bank_client, params.client_id)[0]
    view = next((item for item in views if item.id == params.document_id), None)
    if view is None:
        return {
            "found": False,
            "message": (
                f"Документ {params.document_id} не найден у клиента {params.client_id}."
            ),
        }

    required = {
        ATTR_CUSTOMER_ACCOUNT: "счёт плательщика",
        ATTR_COUNTERPARTY: "наименование контрагента",
        ATTR_COUNTERPARTY_ACCOUNT: "счёт контрагента",
        ATTR_AMOUNT: "сумма",
    }
    filled: dict[str, str] = {}
    missing: list[dict[str, str]] = []
    for attribute, title in required.items():
        value = view.attributes.get(attribute)
        if value:
            filled[attribute] = value
        else:
            missing.append({"attribute": attribute, "title": title})

    signable = is_signable_status(view)
    terminal = is_terminal_status(view)
    ready_to_sign = not missing and signable and not terminal

    if terminal:
        hint = (
            f"Документ уже находится в финальном статусе «{view.status_name}» "
            f"({view.status_description or view.status_id}) и не подлежит изменению или повторному подписанию."
        )
    elif missing:
        hint = (
            "Заполни отсутствующие реквизиты через update_document, "
            "затем снова проверь документ."
        )
    elif not signable:
        hint = (
            f"Реквизиты заполнены, но статус «{view.status_name}» ({view.status_id}) "
            "не позволяет подписание. Проверь статус документа в банке."
        )
    else:
        hint = (
            "Все обязательные реквизиты заполнены. Покажи реквизиты "
            "пользователю и запроси явное подтверждение перед подписанием."
        )

    return {
        "found": True,
        "document": document_payload(view),
        "required_filled": filled,
        "required_missing": missing,
        "status_allows_signing": signable and not terminal,
        "ready_to_sign": ready_to_sign,
        "hint": hint,
    }


def _filter_views_for_account(
    views: list[DocumentView],
    *,
    account: str,
    currency_alpha: str,
    currency_code: str,
    has_account_attr: bool,
    total_accounts: int,
) -> list[DocumentView]:
    if has_account_attr:
        return [view for view in views if view.customer_account == account]
    if total_accounts <= 1:
        return [
            view
            for view in views
            if _currency_matches(view.currency, currency_alpha, currency_code)
        ]
    return []


def _currency_matches(doc_curr: str | None, alpha: str, code: str) -> bool:
    if not doc_curr:
        return True
    norm = doc_curr.strip().upper()
    if norm in {alpha.upper(), code.upper()}:
        return True
    return CURRENCY_ALPHA_TO_ISO.get(norm) == code


def _upcoming_for_account(
    views: list[DocumentView],
    *,
    today: date,
    horizon_end: date,
    exclude_ids: set[int] | None = None,
) -> list[DocumentView]:
    excluded = exclude_ids or set()
    upcoming = [
        view
        for view in views
        if view.id not in excluded
        and view.amount is not None
        and view.execution_at is not None
        and today < view.execution_at.date() <= horizon_end
    ]
    upcoming.sort(key=lambda view: view.execution_at or datetime.min)
    return upcoming


def _matches_search(view: DocumentView, params: SearchDocumentsArgs) -> bool:
    if params.counterparty is not None:
        needle = params.counterparty.casefold()
        if (
            needle not in (view.counterparty or "").casefold()
            and needle not in (view.counterparty_unp or "").casefold()
        ):
            return False
    if params.purpose is not None and params.purpose.casefold() not in (view.purpose or "").casefold():
        return False
    if params.amount_min is not None and (view.amount is None or view.amount < params.amount_min):
        return False
    if params.amount_max is not None and (view.amount is None or view.amount > params.amount_max):
        return False
    if not _in_period(view.effective_date, params.date_from, params.date_to):
        return False
    if params.status is not None:
        if params.status.isascii() and params.status.isdigit():
            if view.status_id != int(params.status):
                return False
        elif params.status.casefold() not in view.status_name.casefold():
            return False
    if params.currency is not None:
        doc_curr = (view.currency or "").casefold()
        wanted = params.currency.casefold()
        mapped = CURRENCY_ALPHA_TO_ISO.get(params.currency.upper(), "").casefold()
        if doc_curr not in {wanted, mapped}:
            return False
    if params.doc_number is not None and params.doc_number.casefold() not in (view.doc_number or "").casefold():
        return False
    return True


def _sort_value(view: DocumentView, sort_by: str) -> Decimal | date | None:
    return view.amount if sort_by == "amount" else view.effective_date


def _in_period(value: date | None, date_from: date | None, date_to: date | None) -> bool:
    if value is None:
        return date_from is None and date_to is None
    if date_from is not None and value < date_from:
        return False
    if date_to is not None and value > date_to:
        return False
    return True


def _summary(items: list[DocumentView]) -> dict[str, Any]:
    amounts = [view.amount for view in items if view.amount is not None]
    total = sum(amounts, Decimal(0))
    return {
        "count": len(items),
        "total": money(total),
        "average": money(total / len(amounts)) if amounts else None,
        "min": money(min(amounts)) if amounts else None,
        "max": money(max(amounts)) if amounts else None,
    }


def _group_summary(
    items: list[DocumentView], group_by: str, top_n: int
) -> list[dict[str, Any]]:
    if group_by == "none":
        return []
    grouped: dict[str, list[DocumentView]] = defaultdict(list)
    for view in items:
        grouped[group_label(view, group_by)].append(view)

    result = [
        {"key": key, **_summary(group_items)}
        for key, group_items in grouped.items()
    ]
    result.sort(key=lambda item: Decimal(item["total"] or "0"), reverse=True)
    return result[:top_n]


def _observed_days(
    history: list[DocumentView], today: date, configured_days: int
) -> int:
    dates = [view.effective_date for view in history if view.effective_date is not None]
    if not dates:
        return configured_days
    observed = (today - min(dates)).days + 1
    return max(1, min(configured_days, observed))


def _compare_currencies(
    period_a: list[DocumentView], period_b: list[DocumentView], top_n: int
) -> dict[str, Any]:
    result: dict[str, Any] = {}
    currencies = sorted({view.currency or "UNKNOWN" for view in period_a + period_b})
    for currency in currencies:
        a_items = [view for view in period_a if (view.currency or "UNKNOWN") == currency]
        b_items = [view for view in period_b if (view.currency or "UNKNOWN") == currency]
        a_total = sum_amounts(a_items)
        b_total = sum_amounts(b_items)
        delta = b_total - a_total

        result[currency] = {
            "period_a_total": money(a_total),
            "period_b_total": money(b_total),
            "delta": money(delta),
            "delta_percent": _percent(delta, a_total),
            "top_changes": _counterparty_changes(a_items, b_items, top_n),
        }
    return result


def _counterparty_changes(
    period_a: list[DocumentView], period_b: list[DocumentView], top_n: int
) -> list[dict[str, Any]]:
    a_totals: dict[str, Decimal] = defaultdict(lambda: Decimal(0))
    b_totals: dict[str, Decimal] = defaultdict(lambda: Decimal(0))
    names: dict[str, str] = {}

    for view in period_a:
        key = counterparty_key(view)
        names.setdefault(key, view.counterparty or "Без контрагента")
        if view.amount is not None:
            a_totals[key] += view.amount

    for view in period_b:
        key = counterparty_key(view)
        names.setdefault(key, view.counterparty or "Без контрагента")
        if view.amount is not None:
            b_totals[key] += view.amount

    changes: list[dict[str, Any]] = []
    for key in set(a_totals) | set(b_totals):
        a_total = a_totals[key]
        b_total = b_totals[key]
        delta = b_total - a_total
        if delta == 0:
            continue
        changes.append(
            {
                "counterparty": names[key],
                "period_a": money(a_total),
                "period_b": money(b_total),
                "delta": money(delta),
                "delta_percent": _percent(delta, a_total),
            }
        )

    changes.sort(key=lambda item: abs(Decimal(item["delta"] or "0")), reverse=True)
    return changes[:top_n]


def _percent(delta: Decimal, base: Decimal) -> float | None:
    if base == 0:
        return None
    return round(float(delta / base * 100), 1)
