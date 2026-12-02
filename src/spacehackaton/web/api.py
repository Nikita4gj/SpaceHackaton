"""FastAPI-приложение веб-интерфейса «Бизнес-Банк ИП»."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from spacehackaton.client import BankApiException, SignType
from spacehackaton.web.service import WebBankService, build_web_service

_PROJECT_ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_FRONTEND_DIST = _PROJECT_ROOT / "frontend" / "dist"


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


class ClientSwitchRequest(BaseModel):
    client_id: int = Field(gt=0)


class CreateDraftRequest(BaseModel):
    counterparty_name: str = Field(min_length=1)
    amount: str = Field(min_length=1)
    purpose: str = Field(min_length=1)
    customer_account: str | None = None


class UpdateDraftRequest(BaseModel):
    amount: str | None = None
    purpose: str | None = None
    counterparty: str | None = None


class SignDocumentBody(BaseModel):
    otp_code: str = Field(default="000000", min_length=1)
    sign_type: SignType = SignType.OTP_SMS
    certificate_serial: str | None = None


def create_app(
    service: WebBankService | None = None,
    *,
    frontend_dist: Path | None = _DEFAULT_FRONTEND_DIST,
) -> FastAPI:
    """Собирает FastAPI-приложение с API-ручками и раздачей собранного React SPA."""
    app = FastAPI(title="Бизнес-Банк ИП API", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    state = service or build_web_service()
    app.state.web_service = state

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return state.get_health()

    @app.get("/api/overview")
    def overview() -> dict[str, Any]:
        return state.get_overview()

    @app.post("/api/client")
    def switch_client(body: ClientSwitchRequest) -> dict[str, Any]:
        return state.set_active_client(body.client_id)

    @app.get("/api/accounts")
    def accounts() -> dict[str, Any]:
        try:
            items = state.get_accounts()
            return {"accounts": items, "overview": state.get_overview()}
        except BankApiException as exc:
            raise HTTPException(
                status_code=exc.status or 502, detail=exc.api_error.message
            ) from exc

    @app.get("/api/documents")
    def documents(
        search: str = Query(default=""),
        status: str = Query(default="Все статусы"),
        tab: str = Query(default="Все"),
    ) -> dict[str, Any]:
        try:
            return {"documents": state.get_documents(search=search, status=status, tab=tab)}
        except BankApiException as exc:
            raise HTTPException(
                status_code=exc.status or 502, detail=exc.api_error.message
            ) from exc

    @app.get("/api/documents/{document_id}")
    def document_detail(document_id: int) -> dict[str, Any]:
        try:
            doc = state.get_document(document_id)
        except BankApiException as exc:
            raise HTTPException(
                status_code=exc.status or 502, detail=exc.api_error.message
            ) from exc
        if doc is None:
            raise HTTPException(status_code=404, detail=f"Документ #{document_id} не найден")
        return {"document": doc}

    @app.post("/api/documents")
    def create_document(body: CreateDraftRequest) -> dict[str, Any]:
        try:
            created = state.create_draft_manual(
                counterparty_name=body.counterparty_name,
                amount=body.amount,
                purpose=body.purpose,
                customer_account=body.customer_account,
            )
            return {**created, "overview": state.get_overview()}
        except BankApiException as exc:
            raise HTTPException(
                status_code=exc.status or 502, detail=exc.api_error.message
            ) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.patch("/api/documents/{document_id}")
    def update_document(document_id: int, body: UpdateDraftRequest) -> dict[str, Any]:
        try:
            updated = state.update_draft_manual(
                document_id,
                amount=body.amount,
                purpose=body.purpose,
                counterparty=body.counterparty,
            )
            return {"document": updated, "overview": state.get_overview()}
        except BankApiException as exc:
            raise HTTPException(
                status_code=exc.status or 502, detail=exc.api_error.message
            ) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/documents/{document_id}/sign")
    def sign_document(document_id: int, body: SignDocumentBody | None = None) -> dict[str, Any]:
        otp = body.otp_code if body else "000000"
        sign_type = body.sign_type if body else SignType.OTP_SMS
        cert = body.certificate_serial if body else None
        try:
            return state.sign_document_by_id(
                document_id,
                otp_code=otp,
                sign_type=sign_type,
                certificate_serial=cert,
            )
        except BankApiException as exc:
            raise HTTPException(
                status_code=exc.status or 400, detail=exc.api_error.message
            ) from exc

    @app.post("/api/documents/{document_id}/cancel")
    def cancel_document(document_id: int) -> dict[str, Any]:
        return state.reject_pending(document_id)

    @app.get("/api/counterparties")
    def counterparties(query: str = Query(default="")) -> dict[str, Any]:
        try:
            return {"counterparties": state.get_counterparties(query=query)}
        except BankApiException as exc:
            raise HTTPException(
                status_code=exc.status or 502, detail=exc.api_error.message
            ) from exc

    @app.get("/api/audit")
    def audit_feed(limit: int = Query(default=50, ge=1, le=200)) -> dict[str, Any]:
        return {"events": state.get_audit_feed(limit=limit)}

    @app.post("/api/assistant/files")
    async def upload_assistant_file(file: UploadFile = File(...)) -> dict[str, Any]:
        """Загрузить файл в закрытую рабочую область инструментов агента."""
        try:
            content = await file.read(20 * 1024 * 1024 + 1)
            result = state.tools.file_tools.add_file(file.filename or "uploaded_file", content)
            return {"file": result, "message": "Файл загружен. Агент может прочитать его через list_files/read_file."}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        finally:
            await file.close()

    @app.get("/api/assistant/files")
    def list_assistant_files() -> dict[str, Any]:
        return state.tools.file_tools.list_files()

    @app.post("/api/assistant/chat")
    def assistant_chat(body: ChatRequest) -> dict[str, Any]:
        return state.chat(body.message)

    @app.post("/api/assistant/confirm")
    def assistant_confirm(body: SignDocumentBody | None = None) -> dict[str, Any]:
        draft = state.pending_draft
        if draft is None:
            return {"reply": "Нет черновика для подтверждения.", "overview": state.get_overview()}
        otp = body.otp_code if body else "000000"
        sign_type = body.sign_type if body else SignType.OTP_SMS
        cert = body.certificate_serial if body else None
        try:
            return state.sign_document_by_id(
                draft.document_id,
                otp_code=otp,
                sign_type=sign_type,
                certificate_serial=cert,
            )
        except BankApiException as exc:
            raise HTTPException(
                status_code=exc.status or 400, detail=exc.api_error.message
            ) from exc

    @app.post("/api/assistant/reject")
    def assistant_reject() -> dict[str, Any]:
        return state.reject_pending()

    @app.post("/api/assistant/reset")
    def assistant_reset() -> dict[str, Any]:
        return state.reset_chat()

    if frontend_dist is not None and (frontend_dist / "index.html").is_file():
        assets_dir = frontend_dist / "assets"
        fonts_dir = frontend_dist / "fonts"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")
        if fonts_dir.is_dir():
            app.mount("/fonts", StaticFiles(directory=fonts_dir), name="fonts")

        @app.get("/{full_path:path}")
        def serve_spa(full_path: str) -> FileResponse:
            if full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="API endpoint not found")
            return FileResponse(frontend_dist / "index.html")

    return app


app = create_app()
