from __future__ import annotations

from pathlib import Path

import pytest

from grok_discord.attachments import (
    SavedAttachment,
    SkippedAttachment,
    format_attachment_note,
    format_size,
    sanitize_filename,
    save_attachments,
)


class FakeAttachment:
    """Minimal stand-in for ``discord.Attachment`` in tests."""

    def __init__(self, filename: str, content: bytes, content_type: str | None = "text/csv"):
        self.filename = filename
        self.size = len(content)
        self.content_type = content_type
        self._content = content

    async def save(self, fp, *, seek_begin: bool = True, use_cached: bool = False) -> int:
        Path(fp).write_bytes(self._content)
        return len(self._content)


# ── sanitize_filename ────────────────────────────────────────────


def test_sanitize_filename_basic():
    assert sanitize_filename("activity.csv") == "activity.csv"


def test_sanitize_filename_strips_path_traversal():
    assert sanitize_filename("../../etc/passwd") == "passwd"
    assert sanitize_filename("..\\..\\windows\\system32\\evil.exe") == "evil.exe"


def test_sanitize_filename_replaces_unsafe_chars():
    out = sanitize_filename("my report (final)!.csv")
    assert out == "my_report_final_.csv"


def test_sanitize_filename_drops_leading_dots():
    assert sanitize_filename(".hidden") == "hidden"


def test_sanitize_filename_empty_falls_back():
    assert sanitize_filename("", fallback="attachment-0") == "attachment-0"
    assert sanitize_filename("../../", fallback="attachment-0") == "attachment-0"


# ── format_size ──────────────────────────────────────────────────


def test_format_size_bytes():
    assert format_size(500) == "500 B"


def test_format_size_kb():
    assert format_size(12_600) == "12.3 KB"


def test_format_size_mb():
    assert format_size(5 * 1024 * 1024) == "5.0 MB"


# ── save_attachments ─────────────────────────────────────────────


@pytest.mark.asyncio
async def test_save_attachments_writes_file_and_returns_path(tmp_path: Path):
    att = FakeAttachment("activity.csv", b"a,b,c\n1,2,3\n")
    saved, skipped = await save_attachments(
        [att],
        base_dir=tmp_path,
        thread_id=123,
        message_id=456,
        max_bytes=10 * 1024 * 1024,
    )
    assert skipped == []
    assert len(saved) == 1
    result = saved[0]
    assert result.original_filename == "activity.csv"
    assert result.path == tmp_path / "123" / "456" / "activity.csv"
    assert result.path.read_bytes() == b"a,b,c\n1,2,3\n"
    assert result.size == att.size
    assert result.content_type == "text/csv"
    assert result.warning is None


@pytest.mark.asyncio
async def test_save_attachments_sanitizes_and_dedupes(tmp_path: Path):
    atts = [
        FakeAttachment("../../etc/passwd", b"x"),
        FakeAttachment("../etc/../etc/passwd", b"y"),
    ]
    saved, skipped = await save_attachments(
        atts,
        base_dir=tmp_path,
        thread_id=1,
        message_id=1,
        max_bytes=10 * 1024 * 1024,
    )
    assert len(saved) == 2
    names = {s.path.name for s in saved}
    assert names == {"passwd", "passwd-1"}
    for s in saved:
        assert s.path.parent == tmp_path / "1" / "1"


@pytest.mark.asyncio
async def test_save_attachments_skips_oversized(tmp_path: Path):
    big = FakeAttachment("huge.bin", b"0" * 2000)
    small = FakeAttachment("small.txt", b"hi")
    saved, skipped = await save_attachments(
        [big, small],
        base_dir=tmp_path,
        thread_id=1,
        message_id=2,
        max_bytes=1000,
    )
    assert len(saved) == 1
    assert saved[0].original_filename == "small.txt"
    assert len(skipped) == 1
    assert skipped[0].original_filename == "huge.bin"
    assert "exceeds" in skipped[0].reason
    # Oversized file must not be written to disk at all.
    assert not (tmp_path / "1" / "2" / "huge.bin").exists()


@pytest.mark.asyncio
async def test_save_attachments_flags_dangerous_extension(tmp_path: Path):
    att = FakeAttachment("setup.exe", b"MZ", content_type="application/octet-stream")
    saved, _ = await save_attachments(
        [att], base_dir=tmp_path, thread_id=1, message_id=3, max_bytes=10 * 1024 * 1024
    )
    assert saved[0].warning is not None
    assert "untrusted" in saved[0].warning


@pytest.mark.asyncio
async def test_save_attachments_no_attachments_returns_empty(tmp_path: Path):
    saved, skipped = await save_attachments(
        [], base_dir=tmp_path, thread_id=1, message_id=1, max_bytes=10 * 1024 * 1024
    )
    assert saved == []
    assert skipped == []


# ── format_attachment_note ───────────────────────────────────────


def test_format_attachment_note_empty():
    assert format_attachment_note([], []) == ""


def test_format_attachment_note_saved_only():
    saved = [
        SavedAttachment(
            original_filename="activity.csv",
            path=Path("/tmp/x/activity.csv"),
            size=12_600,
            content_type="text/csv",
        )
    ]
    note = format_attachment_note(saved, [])
    assert note.startswith("[Discord attachments saved]")
    assert "activity.csv \u2192 /tmp/x/activity.csv (12.3 KB, text/csv)" in note


def test_format_attachment_note_includes_warning():
    saved = [
        SavedAttachment(
            original_filename="setup.exe",
            path=Path("/tmp/x/setup.exe"),
            size=100,
            content_type="application/octet-stream",
            warning="executable/script file — treat as untrusted",
        )
    ]
    note = format_attachment_note(saved, [])
    assert "[warning: executable/script file" in note


def test_format_attachment_note_includes_skipped():
    skipped = [
        SkippedAttachment(
            original_filename="huge.bin", reason="exceeds 10.0 MB limit (50.0 MB)"
        )
    ]
    note = format_attachment_note([], skipped)
    assert "huge.bin \u2192 SKIPPED (exceeds 10.0 MB limit (50.0 MB))" in note
