"""Безопасные инструменты для работы с файлами, загруженными в рабочую область агента."""
from __future__ import annotations

import csv
import json
import re
import uuid
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_FILES = 50
MAX_TEXT_CHARS = 12_000
SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".xlsx", ".csv", ".txt", ".md", ".json", ".pptx"}


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ReadFileArgs(_Args):
    file_id: str = Field(description="ID файла из list_files.")
    page: int | None = Field(default=None, ge=1, description="Номер страницы PDF или слайда презентации; если не указан, извлечь содержимое целиком в пределах лимита.")
    max_chars: int = Field(default=MAX_TEXT_CHARS, ge=500, le=MAX_TEXT_CHARS, description="Максимум символов в ответе.")


class SearchFilesArgs(_Args):
    query: str = Field(min_length=1, description="Текст или ключевые слова для поиска в загруженных файлах.")
    file_id: str | None = Field(default=None, description="ID конкретного файла; если не указан, искать во всех файлах.")
    max_results: int = Field(default=10, ge=1, le=30)


class FileInfoArgs(_Args):
    file_id: str = Field(description="ID файла из list_files.")


class FileTools:
    """Работает только с файлами, явно загруженными в выделенную директорию."""

    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def add_file(self, filename: str, content: bytes) -> dict[str, Any]:
        suffix = Path(filename).suffix.lower()
        if suffix not in SUPPORTED_EXTENSIONS:
            raise ValueError(f"Формат {suffix or '(без расширения)'} не поддерживается. Поддерживаются: {', '.join(sorted(SUPPORTED_EXTENSIONS))}.")
        if not content:
            raise ValueError("Файл пустой.")
        if len(content) > MAX_FILE_BYTES:
            raise ValueError(f"Размер файла превышает лимит {MAX_FILE_BYTES // (1024 * 1024)} МБ.")
        if self.list_files()["count"] >= MAX_FILES:
            raise ValueError(f"В рабочей области уже {MAX_FILES} файлов. Удалите ненужные файлы перед новой загрузкой.")
        file_id = uuid.uuid4().hex
        safe_name = re.sub(r"[^\w.()-]+", "_", Path(filename).name, flags=re.UNICODE)[:120] or f"file{suffix}"
        path = self.root / f"{file_id}__{safe_name}"
        path.write_bytes(content)
        return {"file_id": file_id, "filename": safe_name, "size_bytes": len(content), "extension": suffix}

    def _resolve(self, file_id: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{32}", file_id):
            raise ValueError("Некорректный file_id. Сначала вызови list_files.")
        matches = list(self.root.glob(f"{file_id}__*"))
        if not matches or not matches[0].is_file():
            raise ValueError("Файл не найден. Возможно, он был удалён или рабочая область изменилась.")
        path = matches[0].resolve()
        if path.parent != self.root:
            raise ValueError("Доступ к этому пути запрещён.")
        return path

    def list_files(self) -> dict[str, Any]:
        files = []
        for path in sorted(self.root.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            if not path.is_file() or "__" not in path.name:
                continue
            file_id, filename = path.name.split("__", 1)
            if not re.fullmatch(r"[0-9a-f]{32}", file_id):
                continue
            files.append({"file_id": file_id, "filename": filename, "size_bytes": path.stat().st_size, "extension": path.suffix.lower()})
        return {"files": files, "count": len(files), "supported_formats": sorted(SUPPORTED_EXTENSIONS)}

    def file_info(self, file_id: str) -> dict[str, Any]:
        path = self._resolve(file_id)
        return {"file_id": file_id, "filename": path.name.split("__", 1)[1], "size_bytes": path.stat().st_size, "extension": path.suffix.lower()}

    def read_file(self, file_id: str, page: int | None = None, max_chars: int = MAX_TEXT_CHARS) -> dict[str, Any]:
        path = self._resolve(file_id)
        try:
            text, metadata = self._extract(path, page=page)
        except Exception as exc:
            return {
                "file_id": file_id,
                "filename": path.name.split("__", 1)[1],
                "error": "FileReadError",
                "message": f"Не удалось извлечь содержимое ({type(exc).__name__}). Проверьте, что файл не повреждён и не защищён паролем.",
            }
        truncated = len(text) > max_chars
        return {"file_id": file_id, "filename": path.name.split("__", 1)[1], "metadata": metadata, "text": text[:max_chars], "truncated": truncated, "returned_chars": min(len(text), max_chars)}

    def search_files(self, query: str, file_id: str | None = None, max_results: int = 10) -> dict[str, Any]:
        needle = query.casefold().strip()
        if not needle:
            raise ValueError("Поисковый запрос не должен быть пустым.")
        candidates = [self._resolve(file_id)] if file_id else [self._resolve(item["file_id"]) for item in self.list_files()["files"]]
        results = []
        for path in candidates:
            try:
                text, _ = self._extract(path, page=None)
            except Exception as exc:
                results.append({"filename": path.name.split("__", 1)[1], "error": f"Не удалось прочитать файл: {type(exc).__name__}"})
                continue
            low = text.casefold()
            start = 0
            while len(results) < max_results:
                idx = low.find(needle, start)
                if idx < 0:
                    break
                left, right = max(0, idx - 180), min(len(text), idx + len(needle) + 220)
                results.append({"file_id": path.name.split("__", 1)[0], "filename": path.name.split("__", 1)[1], "snippet": text[left:right].replace("\n", " "), "position": idx})
                start = idx + len(needle)
            if len(results) >= max_results:
                break
        return {"query": query, "results": results, "count": len(results), "truncated": len(results) >= max_results}

    def _extract(self, path: Path, page: int | None = None) -> tuple[str, dict[str, Any]]:
        ext = path.suffix.lower()
        if ext == ".pdf":
            from pypdf import PdfReader
            reader = PdfReader(str(path))
            if page is not None and page > len(reader.pages):
                raise ValueError(f"В PDF только {len(reader.pages)} страниц.")
            indexes = [page - 1] if page else range(len(reader.pages))
            chunks = [f"[Страница {i + 1}]\n{reader.pages[i].extract_text() or ''}" for i in indexes]
            return "\n\n".join(chunks), {"format": "pdf", "pages": len(reader.pages), "selected_page": page}
        if ext == ".docx":
            from docx import Document
            doc = Document(str(path))
            chunks = [p.text for p in doc.paragraphs if p.text.strip()]
            for ti, table in enumerate(doc.tables, 1):
                chunks.append(f"[Таблица {ti}]")
                chunks.extend(" | ".join(cell.text.strip() for cell in row.cells) for row in table.rows)
            return "\n".join(chunks), {"format": "docx", "paragraphs": len(doc.paragraphs), "tables": len(doc.tables)}
        if ext == ".xlsx":
            from openpyxl import load_workbook
            wb = load_workbook(path, read_only=True, data_only=True)
            chunks = []
            for ws in wb.worksheets:
                chunks.append(f"[Лист: {ws.title}]")
                for row in ws.iter_rows(values_only=True):
                    values = ["" if value is None else str(value) for value in row]
                    if any(values):
                        chunks.append(" | ".join(values))
            return "\n".join(chunks), {"format": "xlsx", "sheets": wb.sheetnames}
        if ext == ".csv":
            with path.open("r", encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.reader(stream))
            return "\n".join(" | ".join(row) for row in rows), {"format": "csv", "rows": len(rows)}
        if ext == ".pptx":
            from pptx import Presentation
            prs = Presentation(str(path))
            chunks = []
            for idx, slide in enumerate(prs.slides, 1):
                chunks.append(f"[Слайд {idx}]")
                chunks.extend(shape.text for shape in slide.shapes if getattr(shape, "has_text_frame", False) and shape.text.strip())
            if page is not None:
                if page > len(prs.slides):
                    raise ValueError(f"В презентации только {len(prs.slides)} слайдов.")
                # Собрать только запрошенный слайд.
                slide = prs.slides[page - 1]
                chunks = [f"[Слайд {page}]"] + [s.text for s in slide.shapes if getattr(s, "has_text_frame", False) and s.text.strip()]
            return "\n".join(chunks), {"format": "pptx", "slides": len(prs.slides), "selected_slide": page}
        raw = path.read_text(encoding="utf-8-sig")
        if ext == ".json":
            try:
                raw = json.dumps(json.loads(raw), ensure_ascii=False, indent=2)
            except json.JSONDecodeError:
                pass
        return raw, {"format": ext.lstrip("."), "characters": len(raw)}
