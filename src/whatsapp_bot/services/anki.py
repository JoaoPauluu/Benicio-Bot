"""Async client for AnkiConnect (https://foosoft.net/projects/anki-connect/) plus Anki-safe HTML.

Every call goes through :meth:`Anki._invoke`, which wraps AnkiConnect's
``{"action", "version", "params"}`` envelope, so a new endpoint is one line.
"""

from __future__ import annotations

import html
import re
from itertools import groupby
from typing import Any

import httpx

DEFAULT_URL = "http://localhost:8765"


class AnkiError(Exception):
    """AnkiConnect unreachable or answered with an error."""


class Anki:
    def __init__(self, url: str = DEFAULT_URL, version: int = 6, timeout: float = 30,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.url = url.rstrip("/")
        self.version = version
        self.timeout = timeout
        self._transport = transport

    async def _invoke(self, action: str, **params: Any) -> Any:
        payload: dict[str, Any] = {"action": action, "version": self.version}
        if params:
            payload["params"] = params
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(self.timeout, connect=10),
                                         transport=self._transport) as http:
                resp = await http.post(self.url, json=payload)
                resp.raise_for_status()
        except httpx.ConnectError as e:
            raise AnkiError(f"não consegui falar com o AnkiConnect em {self.url}. O Anki está aberto?") from e
        except httpx.HTTPError as e:
            raise AnkiError(f"erro de rede com o AnkiConnect: {e}") from e
        try:
            body = resp.json()
        except ValueError as e:
            raise AnkiError("resposta inválida do AnkiConnect") from e
        if not isinstance(body, dict) or set(body) != {"result", "error"}:
            raise AnkiError(f"resposta inesperada do AnkiConnect: {body!r}"[:300])
        if body["error"] is not None:
            raise AnkiError(str(body["error"]))
        return body["result"]

    async def version_info(self) -> int:
        return await self._invoke("version")

    async def deck_names(self) -> list[str]:
        return sorted(await self._invoke("deckNames"), key=str.lower)

    async def add_note(self, deck: str, model: str, fields: dict[str, str], tags: list[str] | None = None,
                       allow_duplicate: bool = False) -> int:
        note = {"deckName": deck, "modelName": model, "fields": fields,
                "options": {"allowDuplicate": allow_duplicate}, "tags": tags or []}
        return await self._invoke("addNote", note=note)

    async def sync(self) -> None:
        await self._invoke("sync")


# ---- plain text -> Anki field HTML ----------------------------------------
# Anki fields are HTML: "\n" and "- item" collapse unless turned into <br>/<ul>.
# Deliberately narrow (line breaks, "-"/"*" bullets, "1."/"1)" numbering), not Markdown.
# Math delimiters \( \) \[ \] contain no HTML-special characters, so they pass through.

_BULLET_RE = re.compile(r"^[-*]\s+(.*)$")
_NUMBERED_RE = re.compile(r"^\d+[.)]\s+(.*)$")
_GAP = "<br><br>"


def _classify(line: str) -> str:
    stripped = line.strip()
    if not stripped:
        return "blank"
    if _BULLET_RE.match(stripped):
        return "bullet"
    if _NUMBERED_RE.match(stripped):
        return "numbered"
    return "text"


def _render_run(kind: str, lines: list[str]) -> str:
    if kind == "blank":
        return _GAP
    if kind in ("bullet", "numbered"):
        regex, tag = (_BULLET_RE, "ul") if kind == "bullet" else (_NUMBERED_RE, "ol")
        items = "".join(f"<li>{html.escape(regex.match(ln.strip()).group(1))}</li>" for ln in lines)  # type: ignore[union-attr]
        return f"<{tag}>{items}</{tag}>"
    return "<br>".join(html.escape(ln) for ln in lines)


def plain_to_anki_html(text: str) -> str:
    """Plain text (newlines, "- " bullets, "1. " numbering) -> HTML that Anki renders as written."""
    if not text:
        return text
    lines = text.replace("\r\n", "\n").replace("\r", "\n").strip("\n").split("\n")
    parts = [_render_run(kind, list(group)) for kind, group in groupby(lines, key=_classify)]
    while parts and parts[0] == _GAP:
        parts.pop(0)
    while parts and parts[-1] == _GAP:
        parts.pop()
    return "".join(parts)
