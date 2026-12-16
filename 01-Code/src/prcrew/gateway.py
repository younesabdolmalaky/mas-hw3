"""A bounded OpenAI-compatible JSON client. Never forward the hosted key to a local model."""

import asyncio
import json
import math
import os
import time
from urllib.parse import urlsplit
import httpx
from .regions import parse_regions, parse_module

DEFAULT_MODEL = "gemma-4-26b-a4b-it"


class Limit(RuntimeError):
    pass


def parse_object(s):
    if not isinstance(s, str):
        raise ValueError("empty model response")
    s = s.strip()
    if s.startswith("```") and s.endswith("```"):
        s = s.partition("\n")[2][:-3]
    obj = json.loads(s)
    if not isinstance(obj, dict):
        raise ValueError("expected JSON object")
    return obj


class Gateway:
    def __init__(self, trace, *, token_limit=90000, calls=12, model=None, base_url=None):
        configured = os.getenv("PRCREW_BASE_URL", "").strip().rstrip("/")
        self.url = configured if base_url is None else base_url.strip().rstrip("/")
        if not self.url:
            raise ValueError("Set PRCREW_BASE_URL to a compatible model service before inference")
        try:
            parts = urlsplit(self.url)
            # Check port syntax here so a transport exception cannot echo its value.
            _ = parts.port
            httpx.URL(self.url)
        except (ValueError, httpx.InvalidURL):
            raise ValueError("Invalid model service configuration") from None
        local = parts.hostname in {"localhost", "127.0.0.1", "::1"}
        if (
            parts.username is not None
            or parts.password is not None
            or "?" in self.url
            or "#" in self.url
            or "\\" in self.url
            or any(ch.isspace() or ord(ch) < 32 for ch in self.url)
            or not parts.hostname
            or (parts.scheme != "https" and not (local and parts.scheme == "http"))
        ):
            raise ValueError("Use HTTPS or a loopback HTTP endpoint")
        self.model = model or os.getenv("PRCREW_MODEL") or DEFAULT_MODEL
        self.trace = trace
        self.headers = {}
        if not local:
            # Overrides never inherit a credential for another endpoint.
            variable = "PRCREW_API_KEY" if self.url == configured else "PRCREW_OTHER_KEY"
            key = os.getenv(variable, "").strip()
            if not key or not key.isascii() or not key.isprintable() or " " in key:
                raise ValueError(f"Set a valid {variable} for this model service")
            self.headers = {"Authorization": "Bearer " + key}
        self.limit = token_limit
        self.call_limit = calls
        self.tokens = self.calls = 0
        self.rate = float(os.getenv("PRCREW_PRICE_PER_MILLION") or 0)
        self.dollars = float(os.getenv("PRCREW_LIMIT_USD") or 0)
        if not all(math.isfinite(n) and n >= 0 for n in (self.rate, self.dollars)) or (
            self.dollars and not self.rate
        ):
            raise ValueError("Set a positive worst-case price per million when using a USD cap")
        self.trace(
            "supervisor",
            "budget",
            model=self.model,
            max_calls=calls,
            max_tokens=token_limit,
            usd_cap=self.dollars or None,
            price_per_million=self.rate or None,
        )

    def reserve(self, n):
        if (
            self.calls >= self.call_limit
            or self.tokens + n > self.limit
            or (self.dollars and (self.tokens + n) * self.rate > self.dollars * 1_000_000)
        ):
            self.trace(
                "supervisor", "budget_block", tokens=self.tokens, requested=n, calls=self.calls
            )
            raise Limit("Call, token or estimated price cap reached before inference")
        self.calls += 1
        self.tokens += n

    async def ask(self, role, system, evidence, maximum=1800):
        data = json.dumps(evidence, ensure_ascii=False, separators=(",", ":"))
        for retry in range(2):
            messages = [{"role": "system", "content": system}, {"role": "user", "content": data}]
            blocks = role == "editor" and (retry or os.getenv("PRCREW_PATCH_FORMAT") == "blocks")
            if blocks:
                from .prompts import BLOCK_EDITOR

                messages[0]["content"] = BLOCK_EDITOR
                self.trace(role, "protocol", format="search_replace")
            elif role == "module_editor":
                self.trace(role, "protocol", format="complete_module")
            elif role == "region_editor":
                if retry:
                    messages[0]["content"] += (
                        " Only REPLACE n m and END blocks. All lines need original indentation."
                    )
            elif retry:
                messages[0]["content"] += (
                    " Return ONE valid JSON object without fences. Escape newlines inside strings."
                )
            payload = {
                "model": self.model,
                "temperature": 0.12,
                "max_tokens": maximum,
                "messages": messages,
            }
            allowance = sum(len(m["content"].encode()) for m in messages) + maximum + 160
            self.reserve(allowance)
            t = time.monotonic()
            try:
                async with httpx.AsyncClient(
                    timeout=105, trust_env=False, follow_redirects=False
                ) as client:
                    r = await client.post(
                        self.url + "/chat/completions", headers=self.headers, json=payload
                    )
                if r.status_code != 200:
                    self.trace(role, "gateway_error", status=r.status_code)
                    if r.status_code in (429, 502, 503, 504) and not retry:
                        await asyncio.sleep(2)
                        continue
                    raise RuntimeError(f"Model endpoint HTTP {r.status_code}")
                response = r.json()
                usage = response.get("usage") or {}
                count = int(usage.get("total_tokens") or allowance)
                if count <= 0:
                    count = allowance
                self.tokens += count - allowance
                self.trace(
                    role,
                    "generation",
                    model=self.model,
                    seconds=round(time.monotonic() - t, 2),
                    tokens=count,
                    input_tokens=usage.get("prompt_tokens"),
                    output_tokens=usage.get("completion_tokens"),
                    estimated_upper_usd=(round(count * self.rate / 1e6, 6) if self.rate else None),
                    reason=response["choices"][0].get("finish_reason"),
                )
                return (
                    parse_module
                    if role == "module_editor"
                    else parse_regions
                    if role == "region_editor"
                    else parse_blocks
                    if blocks
                    else parse_object
                )(response["choices"][0]["message"]["content"])
            except (ValueError, KeyError, IndexError, TypeError, httpx.TransportError) as exc:
                self.trace(
                    role, "retry" if not retry else "invalid_response", reason=type(exc).__name__
                )
                if retry:
                    raise ValueError("No usable model response after retry") from None


def parse_blocks(text):
    """An alternative lossless protocol for code containing quotes and backslashes."""
    import re

    if not isinstance(text, str):
        raise ValueError("Missing replacement blocks")
    rows = text.strip().splitlines()
    if rows and rows[0].startswith("```") and rows[-1] == "```":
        rows = rows[1:-1]
    if not rows or not rows[0].startswith("TITLE "):
        raise ValueError("Missing patch title")
    title = rows.pop(0)[6:]
    edits = []
    i = 0
    while i < len(rows):
        if not rows[i].strip():
            i += 1
            continue
        header = re.fullmatch("FILE (.+)", rows[i])
        if not header or i + 1 >= len(rows) or rows[i + 1] != "<<<<<<< SEARCH":
            raise ValueError("Invalid block header")
        mid = rows.index("=======", i + 2)
        end = rows.index(">>>>>>> REPLACE", mid + 1)

        def lines(a, b):
            return "".join(line + "\n" for line in rows[a:b])

        edits.append(dict(path=header[1], old=lines(i + 2, mid), new=lines(mid + 1, end)))
        i = end + 1
    if not edits:
        raise ValueError("Empty patch")
    return dict(title=title, edits=edits)
