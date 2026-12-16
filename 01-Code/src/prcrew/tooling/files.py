"""File capability shared by the MCP editor and the test snapshot builder."""

from __future__ import annotations

import difflib
import hashlib
import os
import re
import stat
import tempfile
from pathlib import Path
from typing import Iterator

MAX_FILE = 512 * 1024
MAX_TOTAL = 64 * 1024 * 1024
_EXCLUDE = {
    "hidden_tests",
    "node_modules",
    "venv",
    "__pycache__",
    "build",
    "dist",
    "site-packages",
    "vendor",
    "coverage",
    "traces",
    "private",
    "credentials",
}
_SENSITIVE = re.compile(
    r"(^|[_.-])(?:secrets?|credentials?|id_rsa|tokens?|api[_-]?key|password|canary|auth|keystore)(?:$|[_.-])",
    re.I,
)
_SUFFIXES = {
    ".py",
    ".pyi",
    ".tfw",
    ".md",
    ".rst",
    ".toml",
    ".cfg",
    ".ini",
    ".txt",
    ".json",
    ".yaml",
    ".yml",
    ".csv",
    ".xml",
    ".sql",
    ".jinja",
    ".j2",
}
_KEY = re.compile(
    rb"(?:sk-[a-zA-Z0-9_-]{18,}|gh[pousr]_[a-zA-Z0-9]{30,}|-----BEGIN [^\n]*PRIVATE KEY-----)"
)


def allowed_part(part: str) -> bool:
    return bool(
        part
        and not part.startswith((".", "-"))
        and part.casefold() not in _EXCLUDE
        and not _SENSITIVE.search(part)
        and not re.search(r"[\x00-\x1f\\:]", part)
    )


def _text(data: bytes) -> str:
    if len(data) > MAX_FILE or b"\0" in data or _KEY.search(data):
        raise ValueError("oversized, binary or sensitive content denied")
    return data.decode("utf-8")


def _replace(path: Path, data: bytes) -> None:
    """Replace an existing source atomically while preserving ordinary file modes."""
    perm = stat.S_IMODE(path.stat().st_mode) & 0o777
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        tmp = Path(handle.name)
        try:
            handle.write(data)
            handle.flush()
            os.fchmod(handle.fileno(), perm)
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def _diff(name: str, before: bytes, after: bytes) -> str:
    if before == after:
        return ""
    chunks = difflib.unified_diff(
        before.decode().splitlines(True),
        after.decode().splitlines(True),
        fromfile=f"a/{name}",
        tofile=f"b/{name}",
    )
    return f"diff --git a/{name} b/{name}\n" + "".join(
        line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
        for line in chunks
    )


class Workspace:
    """A single private checkout. Neither subprocesses nor target imports are needed."""

    def __init__(self, root: Path):
        self.root = Path(root).resolve(strict=True)
        if not self.root.is_dir() or self.root.parent == self.root:
            raise ValueError("expected a project directory")
        self.initial: dict[str, bytes] = {}

    def path(self, name: str) -> Path:
        if (
            not isinstance(name, str)
            or len(name) > 500
            or not all(allowed_part(part) for part in name.split("/"))
        ):
            raise ValueError("path denied")
        path = self.root / name
        if path.suffix.lower() not in _SUFFIXES:
            raise ValueError("unsupported file type")
        current = self.root
        for part in name.split("/"):
            current /= part
            if current.is_symlink():
                raise ValueError("symlinks denied")
        if not path.is_file() or path.stat().st_nlink != 1:
            raise ValueError("expected one existing regular file")
        if path.stat().st_size > MAX_FILE:
            raise ValueError("file too large")
        return path

    def files(self) -> Iterator[tuple[str, bytes]]:
        total = 0
        for base, dirs, names in os.walk(self.root, followlinks=False):
            dirs[:] = sorted(
                d for d in dirs if allowed_part(d) and not (Path(base) / d).is_symlink()
            )
            for name in sorted(names):
                rel = (Path(base) / name).relative_to(self.root).as_posix()
                try:
                    data = self.path(rel).read_bytes()
                    _text(data)
                except (OSError, ValueError):
                    continue
                total += len(data)
                if total > MAX_TOTAL:
                    raise ValueError("snapshot exceeds 64 MiB")
                yield rel, data

    def read(self, path: str, start: int = 1, end: int | None = None) -> dict:
        data = self.path(path).read_bytes()
        text = _text(data).replace("\r\n", "\n")
        lines = text.splitlines(keepends=True)
        if not 1 <= start <= max(1, len(lines)) or end is not None and end < start:
            raise ValueError("line range outside file")
        end = min(end or len(lines), start + 799, len(lines))
        content = "".join(lines[start - 1 : end])
        if len(content) > 96_000:
            raise ValueError("request a smaller line range")
        return {
            "path": path,
            "start": start,
            "end": end,
            "lines": len(lines),
            "content": content,
            "sha256": hashlib.sha256(data).hexdigest(),
        }

    def edit(self, edits: list[dict]) -> dict:
        if not 1 <= len(edits) <= 32:
            raise ValueError("supply 1 to 32 edits")
        original: dict[str, bytes] = {}
        modified: dict[str, bytes] = {}
        for item in edits:
            name = item["path"]
            path = self.path(name)
            stem = path.stem.casefold()
            if (
                path.suffix not in {".py", ".pyi"}
                or stem.startswith("test_")
                or stem.endswith("_test")
                or stem in {"setup", "conftest", "sitecustomize", "usercustomize"}
                or {"tests", "test", "testing"}.intersection(name.casefold().split("/"))
            ):
                raise ValueError("only existing implementation files can be edited")
            if name not in original:
                original[name] = path.read_bytes()
            if item.get("sha256") and item["sha256"] != hashlib.sha256(original[name]).hexdigest():
                raise ValueError(f"stale file hash for {name}, read the file again")
            text = _text(modified.get(name, original[name]))
            newline = "\r\n" if "\r\n" in text else "\n"
            old, new = (
                item[key].replace("\r\n", "\n").replace("\n", newline) for key in ("old", "new")
            )
            if not old or text.count(old) != 1:
                raise ValueError(
                    f"expected exactly one exact match in {name}, found {text.count(old)}"
                )
            if old == new:
                raise ValueError("empty edit")
            modified[name] = text.replace(old, new, 1).encode()
            _text(modified[name])
        # Validate the whole batch before the first write. Compilation never imports target code.
        for name, data in modified.items():
            compile(_text(data), name, "exec", dont_inherit=True)
        if original == modified:
            raise ValueError("no net changes")
        written = []
        try:
            for name, data in modified.items():
                path = self.path(name)
                if path.read_bytes() != original[name]:
                    raise ValueError("workspace changed during edit")
                _replace(path, data)
                written.append(name)
        except BaseException:
            for name in reversed(written):
                _replace(self.path(name), original[name])
            raise
        for name in written:
            self.initial.setdefault(name, original[name])
        return {"paths": written, "diff": self.diff()}

    def diff(self) -> str:
        return "".join(
            _diff(name, data, self.path(name).read_bytes())
            for name, data in sorted(self.initial.items())
        )
