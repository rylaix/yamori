# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import InProcessParser
from yamori.sources.telegram_export import ExportFormatError
from yamori.sources.telegram_export import load_saved_messages as _load_saved_messages


def load_saved_messages(path: Path) -> list[Any]:
    return _load_saved_messages(path, InProcessParser())


def _message(
    mid: int, text: object, entities: list[dict[str, str]] | None = None
) -> dict[str, object]:
    return {
        "id": mid,
        "type": "message",
        "date": "2026-11-01T10:00:00",
        "date_unixtime": "1793527200",
        "text": text,
        "text_entities": entities or [],
    }


def test_single_chat_export(tmp_path: Path) -> None:
    export = {
        "name": "Saved Messages",
        "type": "saved_messages",
        "id": 1,
        "messages": [
            _message(
                1,
                "https://x.com/a/status/11?s=20",
                [{"type": "link", "text": "https://x.com/a/status/11?s=20"}],
            ),
            _message(
                2,
                [
                    "look ",
                    {
                        "type": "text_link",
                        "text": "here",
                        "href": "https://twitter.com/b/status/22",
                    },
                ],
            ),
            _message(3, "nothing interesting"),
            {"id": 4, "type": "service", "text": "https://x.com/c/status/33"},
        ],
    }
    path = tmp_path / "result.json"
    path.write_text(json.dumps(export), encoding="utf-8")

    found = load_saved_messages(tmp_path)

    assert [d.link.post_id for d in found] == ["11", "22"]
    assert found[0].message_id == 1
    assert found[0].sent_at is not None


def test_full_account_export_only_reads_saved_messages(tmp_path: Path) -> None:
    export = {
        "chats": {
            "list": [
                {"type": "personal_chat", "messages": [_message(1, "https://x.com/a/status/1")]},
                {"type": "saved_messages", "messages": [_message(2, "https://x.com/b/status/2")]},
            ]
        }
    }
    path = tmp_path / "result.json"
    path.write_text(json.dumps(export), encoding="utf-8")

    assert [d.link.post_id for d in load_saved_messages(path)] == ["2"]


def test_full_export_without_saved_messages_is_an_error(tmp_path: Path) -> None:
    path = tmp_path / "result.json"
    path.write_text(json.dumps({"chats": {"list": []}}), encoding="utf-8")
    with pytest.raises(ExportFormatError):
        load_saved_messages(path)


def test_html_export_ignores_scripts(tmp_path: Path) -> None:
    (tmp_path / "messages.html").write_text(
        '<div class="text"><a href="https://x.com/a/status/5">link</a></div>'
        "<script>var u='https://x.com/evil/status/6'</script>",
        encoding="utf-8",
    )
    (tmp_path / "messages2.html").write_text("<p>x.com/b/status/7</p>", encoding="utf-8")

    assert [d.link.post_id for d in load_saved_messages(tmp_path)] == ["5", "7"]


def test_picking_one_html_page_imports_all_pages_in_order(tmp_path: Path) -> None:
    for number, post_id in ((1, "1"), (2, "2"), (10, "10"), (3, "3")):
        name = "messages.html" if number == 1 else f"messages{number}.html"
        (tmp_path / name).write_text(f"<p>https://x.com/a/status/{post_id}</p>", encoding="utf-8")
    (tmp_path / "other.html").write_text("<p>https://x.com/a/status/99</p>", encoding="utf-8")

    found = load_saved_messages(tmp_path / "messages3.html")

    assert [d.link.post_id for d in found] == ["1", "2", "3", "10"]


def test_rejects_garbage(tmp_path: Path) -> None:
    path = tmp_path / "result.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ExportFormatError):
        load_saved_messages(path)
