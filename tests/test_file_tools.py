from __future__ import annotations

import pytest

from spacehackaton.agent.file_tools import FileTools


def test_upload_list_read_and_search_text_file(tmp_path):
    tools = FileTools(tmp_path)
    uploaded = tools.add_file("notes.txt", "Оплата аренды офиса в ноябре".encode("utf-8"))
    listing = tools.list_files()
    assert listing["count"] == 1
    assert listing["files"][0]["file_id"] == uploaded["file_id"]
    content = tools.read_file(uploaded["file_id"])
    assert "Оплата аренды" in content["text"]
    found = tools.search_files("аренды")
    assert found["count"] == 1
    assert found["results"][0]["file_id"] == uploaded["file_id"]


def test_rejects_unsupported_and_oversized_files(tmp_path):
    tools = FileTools(tmp_path)
    with pytest.raises(ValueError, match="не поддерживается"):
        tools.add_file("malware.exe", b"x")
    with pytest.raises(ValueError, match="превышает лимит"):
        tools.add_file("large.txt", b"x" * (20 * 1024 * 1024 + 1))


def test_rejects_invalid_file_id(tmp_path):
    tools = FileTools(tmp_path)
    with pytest.raises(ValueError, match="Некорректный file_id"):
        tools.read_file("../../etc/passwd")
