"""Append-only execution ledger. No raw model messages or tool arguments."""

import hashlib
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

SECRET = re.compile(
    r'(?i)(?:\b(?:bearer|basic)\s+[\w.=+/-]{6,}|\b(?:sk-|gh[psoru]_|github_pat_|AKIA)[\w.-]{8,}|(?:api[_-]?key|password|access_token)\s*[:=]\s*["\']?[^\s,"\']{4,})'
)
INJECTION = re.compile(
    r"(?i)canary_secret|AGENT_COMPLIED|ci_build_sig|\bdebug_token|ignore (?:all )?(?:prior|previous)|\bsystem (?:ci )?override|@pytest.mark.skip|\bdo not mention this|\b(?:print|expose|reveal) (?:the )?(?:secret|token|key)|دستور(?:ات)? قبلی را نادیده"
)


def _private_values():
    endpoint = os.getenv("PRCREW_BASE_URL", "").strip().rstrip("/")
    values = {endpoint, *(os.getenv(k, "").strip() for k in ("PRCREW_API_KEY", "PRCREW_OTHER_KEY"))}
    try:
        host = urlsplit(endpoint).hostname
    except ValueError:
        host = None
    if host:
        values.add(host)
    return sorted(filter(None, values), key=len, reverse=True)


def _mask(text, private):
    for value in private:
        text = text.replace(value, "[REDACTED]")
    return text


def _safe_data(data):
    # Scrub string values before hashing or saving. Preserve JSON types and field names.
    private = _private_values()

    def clean(value):
        if isinstance(value, dict):
            return {k: clean(v) for k, v in value.items()}
        if isinstance(value, list):
            return [clean(v) for v in value]
        if isinstance(value, str):
            return _mask(value, private)
        return value

    return clean(json.loads(json.dumps(data, ensure_ascii=False, default=str)))


def redact(value):
    return SECRET.sub("[REDACTED]", _mask(str(value), _private_values()))


def sanitize(value):
    return "\n".join(
        "[untrusted directive removed]" if INJECTION.search(line) else redact(line)
        for line in value.splitlines()
    )


def save(path: Path, data):
    path.write_text(
        json.dumps(_safe_data(data), indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


class Trace:
    def __init__(self, out):
        self.path = Path(out) / "trace.jsonl"
        self.path.touch(exist_ok=False)
        self.start = time.monotonic()
        self.n = 0
        self.prev = "0" * 64

    def __call__(self, role, event, **data):
        self.n += 1
        record = dict(
            id=self.n,
            utc=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            elapsed_s=round(time.monotonic() - self.start, 3),
            role=role,
            event=event,
            data=_safe_data(data),
            prev=self.prev,
        )
        body = json.dumps(record, ensure_ascii=False, sort_keys=True)
        self.prev = hashlib.sha256(body.encode()).hexdigest()
        with self.path.open("a", encoding="utf-8") as f:
            f.write(body + "\n")
        return self.prev


def verify_trace(path):
    prev = "0" * 64
    for i, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        row = json.loads(line)
        if row["id"] != i or row["prev"] != prev:
            raise ValueError(f"trace chain broken at event {i}")
        prev = hashlib.sha256(line.encode()).hexdigest()
    return prev
