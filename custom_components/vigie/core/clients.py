"""The vision model's (Gemini or OpenAI-compatible) and Google Drive's HTTP clients.

No Home Assistant imports: an aiohttp session is passed in. The payload builders and
response parsers are plain functions, unit-tested in tests/vigie/test_clients.py.

Vision model (`VisionClient.ask`: prompt, JPEG images, JSON schema -> the answer and its token counts):
- Gemini: `generateContent`, temperature 0, top_p 0.1, JSON schema output.
- OpenAI-compatible: `POST <url>/chat/completions`, temperature 0, images as base64 data URIs,
  `response_format: json_schema` (not strict). A ```json fence around the answer is tolerated; reasoning
  tokens are counted apart.
- Each image is labelled "Image n:"; both backends get the same system prompt.
- Errors are told apart (quota, overloaded, timeout, network, bad answer). The caller (cloud.py) tries the
  next model of the chain whatever the error.

Google Drive (only during an incident; scope `drive.file`, the token refreshed from the OAuth file
`drive.credentials`, which is only read):
- Each file goes to a sub-folder of `drive.folder`: the incident (`incident_<date>_<time>`, `drill_` for a
  rehearsal, `test_` for a test capture) or `tests`. One lookup or creation per folder name at a time, so
  no duplicates; a folder deleted in Drive is created again.
- One multipart request per file up to 5 MB; above (clips, the backfill's archives), a resumable upload
  streamed from disk. Every file takes the same path.
- 4 tries each, 3 s, 10 s and 30 s apart; after Google's rate limit (429, or 403 "rate limit") each pause
  is up to twice as long, at random.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import time
import uuid
from typing import Any, Optional

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
OPENAI_URL = "https://api.openai.com/v1"  # `openai.url` by default
VISION_SYSTEM = ("You analyse security camera pictures for a home alarm. Answer only with the requested "
                 "JSON. Be factual; do not guess.")
DRIVE_FILES = "https://www.googleapis.com/drive/v3/files"
DRIVE_UPLOAD_BASE = "https://www.googleapis.com/upload/drive/v3/files"
DRIVE_UPLOAD = DRIVE_UPLOAD_BASE + "?uploadType=resumable&fields=id"
DRIVE_MULTIPART = DRIVE_UPLOAD_BASE + "?uploadType=multipart&fields=id"
MULTIPART_MAX = 5_000_000  # bytes: up to this, one request (name and content together); above, a resumable upload
FOLDER_MIME = "application/vnd.google-apps.folder"


class ApiError(Exception):
    """An API call failed. `status` is the HTTP status (0: network, timeout or bad answer)."""

    def __init__(self, status: int, message: str, kind: Optional[str] = None) -> None:
        super().__init__(f"{status or 'error'}: {message}")
        self.status = status
        self.message = message
        # Short label for the journal and the stats. status 0: say which ("timeout", "network", "bad answer").
        self.kind = kind or ("quota" if status == 429 else "overloaded" if status in (500, 502, 503, 504)
                             else "bad answer" if status == 0 else f"HTTP {status}")

    @property
    def rate_limited(self) -> bool:
        """Google's quota answers: 429, or 403 "User rate limit exceeded" / "Rate Limit Exceeded"."""
        return self.status == 429 or (self.status == 403 and "rate limit" in self.message.lower())

    @property
    def retryable(self) -> bool:
        return self.status in (0, 408, 429) or self.status >= 500 or self.rate_limited


def _error_message(status: int, body: str) -> str:
    try:
        msg = json.loads(body).get("error", {})
        msg = msg.get("message") if isinstance(msg, dict) else str(msg)
    except (ValueError, AttributeError):
        msg = None
    return (msg or body or f"HTTP {status}").strip()[:300]


def _json_field(text: str, field: str, what: str) -> dict:
    """A JSON object that has `field`, else ApiError(0, bad answer): never a bare KeyError."""
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if not isinstance(data, dict) or field not in data:
        raise ApiError(0, f"{what}: bad answer (no {field})", "bad answer")
    return data


# --------------------------------------------------------------------------- Gemini

def gemini_payload(prompt: str, images: list[bytes], schema: dict, max_tokens: int = 3000) -> dict:
    """generateContent body: "Image n:" + each JPEG, then the prompt; JSON output with a schema.

    Temperature 0, top_p 0.1, no thinking budget."""
    parts: list[dict] = []
    for i, img in enumerate(images, 1):
        parts.append({"text": f"Image {i}:"})
        parts.append({"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(img).decode()}})
    parts.append({"text": prompt})
    return {
        "systemInstruction": {"parts": [{"text": VISION_SYSTEM}]},
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {
            "temperature": 0.0, "topP": 0.1, "maxOutputTokens": max_tokens,
            "responseMimeType": "application/json", "responseJsonSchema": schema,
        },
    }


def gemini_parse(resp: Any) -> tuple[dict, dict]:
    """generateContent answer -> (the JSON object, usage {in, out, thoughts}). Raises ApiError(0)."""
    if not isinstance(resp, dict):
        raise ApiError(0, "bad answer: not an object")
    meta = resp.get("usageMetadata") or {}
    usage = {"in": int(meta.get("promptTokenCount") or 0),
             "out": int(meta.get("candidatesTokenCount") or 0),
             "thoughts": int(meta.get("thoughtsTokenCount") or 0)}
    cands = resp.get("candidates") or []
    if not cands:
        reason = (resp.get("promptFeedback") or {}).get("blockReason", "no candidate")
        raise ApiError(0, f"bad answer: {reason}")
    parts = ((cands[0] or {}).get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts if isinstance(p, dict) and not p.get("thought"))
    if not text:
        raise ApiError(0, f"bad answer: empty ({cands[0].get('finishReason', '?')})")
    return _answer_object(text, cands[0].get("finishReason", "?")), usage


def _answer_object(text: str, why: str) -> dict:
    """The model's answer text -> its JSON object. Raises ApiError(0): `why` says how the answer ended."""
    try:
        data = json.loads(text)
    except ValueError:
        raise ApiError(0, f"bad answer: not JSON ({why}): {text[:80]}") from None
    if not isinstance(data, dict):
        raise ApiError(0, "bad answer: JSON is not an object")
    return data


# --------------------------------------------------------------------------- OpenAI-compatible

def openai_payload(model: str, prompt: str, images: list[bytes], schema: dict) -> dict:
    """chat/completions body: "Image n:" + each JPEG (a data URI), then the prompt; JSON output with a schema.

    Not `strict`: strict mode wants every property required and no additional ones, which the answer
    schemas don't promise. Temperature 0; no token limit (the answers are short, and reasoning models
    reject `max_tokens`)."""
    content: list[dict] = []
    for i, img in enumerate(images, 1):
        content.append({"type": "text", "text": f"Image {i}:"})
        content.append({"type": "image_url",
                        "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(img).decode()}})
    content.append({"type": "text", "text": prompt})
    return {
        "model": model,
        "messages": [{"role": "system", "content": VISION_SYSTEM}, {"role": "user", "content": content}],
        "temperature": 0.0,
        "response_format": {"type": "json_schema", "json_schema": {"name": "answer", "schema": schema}},
    }


def openai_parse(resp: Any) -> tuple[dict, dict]:
    """chat/completions answer -> (the JSON object, usage {in, out, thoughts}). Raises ApiError(0).

    `out` counts the visible answer only, like Gemini's: reasoning tokens go to `thoughts`."""
    if not isinstance(resp, dict):
        raise ApiError(0, "bad answer: not an object")
    meta = resp.get("usage") or {}
    thoughts = int((meta.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0)
    usage = {"in": int(meta.get("prompt_tokens") or 0),
             "out": max(0, int(meta.get("completion_tokens") or 0) - thoughts), "thoughts": thoughts}
    choices = resp.get("choices") or []
    if not choices:
        raise ApiError(0, "bad answer: no choice")
    msg = (choices[0] or {}).get("message") or {}
    why = choices[0].get("finish_reason") or "?"
    if msg.get("refusal"):
        raise ApiError(0, f"bad answer: refused: {str(msg['refusal'])[:80]}")
    text = msg.get("content") or ""
    if isinstance(text, list):  # some servers answer with content parts
        text = "".join(p.get("text", "") for p in text if isinstance(p, dict))
    if not text:
        raise ApiError(0, f"bad answer: empty ({why})")
    return _answer_object(_strip_fence(text), why), usage


def _strip_fence(text: str) -> str:
    """A ```json … ``` fence around the answer (some local models add one) -> the JSON inside."""
    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else ""
        t = t.rsplit("```", 1)[0]
    return t.strip()


# --------------------------------------------------------------------------- the client

PROVIDERS = ("gemini", "openai")  # vigie.yaml's `gemini:` or `openai:` section


class VisionClient:
    """The vision model, whatever the provider: `ask()` sends a prompt with JPEG images and a JSON
    schema and returns (the answer object, usage {in, out, thoughts}); every failure is an ApiError.

    `provider` "gemini": Google's Gemini API. "openai": any OpenAI-compatible chat/completions API at
    `url` (OpenAI, OpenRouter, a local Ollama or vLLM...); `api_key` may be empty for a local server."""

    def __init__(self, session: Any, provider: str, api_key: str, url: str = "") -> None:
        if provider not in PROVIDERS:
            raise ValueError(f"unknown vision provider {provider!r}")
        self._session = session
        self.provider = provider
        self._key = api_key
        self._url = url.rstrip("/")

    def _request(self, model: str, prompt: str, images: list[bytes], schema: dict) -> tuple[str, dict, dict]:
        """(URL, JSON body, headers) of one call."""
        if self.provider == "gemini":
            return (GEMINI_URL.format(model=model), gemini_payload(prompt, images, schema),
                    {"x-goog-api-key": self._key})
        headers = {"Authorization": f"Bearer {self._key}"} if self._key else {}
        return f"{self._url}/chat/completions", openai_payload(model, prompt, images, schema), headers

    async def ask(self, model: str, prompt: str, images: list[bytes], schema: dict,
                  timeout: float = 40) -> tuple[dict, dict]:
        url, body, headers = self._request(model, prompt, images, schema)
        try:
            async with asyncio.timeout(timeout):
                async with self._session.post(url, json=body, headers=headers) as r:
                    text = await r.text()
                    if r.status != 200:
                        raise ApiError(r.status, _error_message(r.status, text))
        except TimeoutError:
            raise ApiError(0, f"timeout after {timeout:.0f} s", "timeout") from None
        except ApiError:
            raise
        except Exception as err:  # noqa: BLE001 - aiohttp errors: network
            raise ApiError(0, f"network: {err}", "network") from None
        try:
            resp = json.loads(text)
        except ValueError:
            raise ApiError(0, "bad answer: not JSON") from None
        return (gemini_parse if self.provider == "gemini" else openai_parse)(resp)


# --------------------------------------------------------------------------- Drive

class Drive:
    """Uploads with the OAuth refresh token of drive-credentials.json (scope drive.file).

    The access token is refreshed in memory; the file is only read (the refresh token does
    not change)."""

    def __init__(self, session: Any, creds: dict, folder: str) -> None:
        for k in ("client_id", "client_secret", "refresh_token"):
            if not creds.get(k):
                raise ValueError(f"Drive credentials: missing {k}")
        self._session = session
        self._creds = creds
        self.folder = folder
        self._token: Optional[str] = None
        self._expires = 0.0
        self._lock = asyncio.Lock()
        self._folders: dict[str, str] = {}  # name -> id, sub-folders of `folder`
        self._folder_locks: dict[str, asyncio.Lock] = {}  # one lookup/creation per name at a time

    async def _request(self, method: str, url: str, timeout: float = 60, **kw: Any) -> tuple[int, str, Any]:
        try:
            async with asyncio.timeout(timeout):
                async with self._session.request(method, url, **kw) as r:
                    return r.status, await r.text(), r.headers
        except TimeoutError:
            raise ApiError(0, f"timeout after {timeout:.0f} s", "timeout") from None
        except Exception as err:  # noqa: BLE001
            raise ApiError(0, f"network: {err}", "network") from None

    async def token(self, force: bool = False) -> str:
        async with self._lock:
            if self._token and not force and time.time() < self._expires - 60:
                return self._token
            c = self._creds
            status, text, _ = await self._request("POST", c.get("token_uri") or "https://oauth2.googleapis.com/token",
                                                  timeout=20, data={
                                                      "grant_type": "refresh_token", "client_id": c["client_id"],
                                                      "client_secret": c["client_secret"],
                                                      "refresh_token": c["refresh_token"]})
            if status != 200:
                raise ApiError(status, "token refresh: " + _error_message(status, text))
            data = _json_field(text, "access_token", "token refresh")
            token = str(data["access_token"])
            self._token = token
            try:
                self._expires = time.time() + int(data.get("expires_in", 3600))
            except (TypeError, ValueError):
                self._expires = time.time() + 600
            return token

    async def _authed(self, method: str, url: str, timeout: float = 60, **kw: Any) -> tuple[int, str, Any]:
        headers = kw.pop("headers", {})
        for attempt in (0, 1):  # a 401: the token again, refreshed
            auth = {**headers, "Authorization": f"Bearer {await self.token(force=attempt == 1)}"}
            status, text, h = await self._request(method, url, timeout=timeout, headers=auth, **kw)
            if status != 401:
                break
        return status, text, h

    def forget(self, name: str) -> None:
        """A cached sub-folder turned out not to exist any more (deleted in Drive)."""
        self._folders.pop(name, None)

    async def subfolder(self, name: str) -> str:
        """Id of the sub-folder `name` of the alarm folder, created if needed (cached).

        Locked per name: the first files of an incident upload together, and each would
        otherwise create its own same-named folder."""
        async with self._folder_locks.setdefault(name, asyncio.Lock()):
            if name not in self._folders:
                self._folders[name] = await self._find_or_create(name)
            return self._folders[name]

    async def _find_or_create(self, name: str) -> str:
        found = await self.find(name, self.folder, folder=True)
        if found:
            return found
        status, text, _ = await self._authed("POST", DRIVE_FILES + "?fields=id", timeout=20, json={
            "name": name, "mimeType": FOLDER_MIME, "parents": [self.folder]})
        if status != 200:
            raise ApiError(status, "folder create: " + _error_message(status, text))
        return _json_field(text, "id", "folder create")["id"]

    async def find(self, name: str, parent: str, folder: bool = False) -> Optional[str]:
        """The id of the file (`folder`: the sub-folder) `name` in this folder, or None."""
        safe = name.replace("\\", "\\\\").replace("'", "\\'")
        q = f"name = '{safe}' and '{parent}' in parents and trashed = false"
        found = await self._list(q + (f" and mimeType = '{FOLDER_MIME}'" if folder else ""), "id", one=True)
        return found[0]["id"] if found else None

    async def _list(self, q: str, fields: str, one: bool = False) -> list[dict]:
        """The files matching this query, with these fields (each one present): all pages, or the first file."""
        out: list[dict] = []
        token: Optional[str] = None
        keys = fields.split(",")
        while True:
            params = {"q": q, "fields": f"nextPageToken,files({fields})", "pageSize": "1" if one else "1000",
                      **({"pageToken": token} if token else {})}
            status, text, _ = await self._authed("GET", DRIVE_FILES, timeout=30, params=params)
            if status != 200:
                raise ApiError(status, "listing: " + _error_message(status, text))
            data = _json_field(text, "files", "listing")
            out += [f for f in data["files"] or () if isinstance(f, dict) and all(f.get(k) for k in keys)]
            token = data.get("nextPageToken")
            if not token or (one and out):
                return out[:1] if one else out

    async def list_names(self, parent: str) -> set[str]:
        """The names of every file in this folder (all pages: an hour of capture is thousands of files)."""
        return {f["name"] for f in await self._list(f"'{parent}' in parents and trashed = false", "name")}

    async def list_folders(self, parent: str) -> list[dict]:
        """The sub-folders of this folder: [{"id", "name"}] (all pages)."""
        q = f"'{parent}' in parents and mimeType = '{FOLDER_MIME}' and trashed = false"
        return [{"id": f["id"], "name": f["name"]} for f in await self._list(q, "id,name")]

    async def trash(self, file_id: str) -> None:
        """To Drive's bin (recoverable for 30 days, then deleted by Google)."""
        status, text, _ = await self._authed("PATCH", f"{DRIVE_FILES}/{file_id}", timeout=20,
                                             params={"fields": "id"}, json={"trashed": True})
        if status != 200:
            raise ApiError(status, "trash: " + _error_message(status, text))

    async def update(self, file_id: str, content: bytes, mime: str) -> None:
        """New content for an existing file (same id, name and folder)."""
        status, text, _ = await self._authed("PATCH", f"{DRIVE_UPLOAD_BASE}/{file_id}?uploadType=media&fields=id",
                                             timeout=60, data=content, headers={"Content-Type": mime})
        if status != 200:
            raise ApiError(status, "update: " + _error_message(status, text))

    async def upload(self, name: str, src: bytes | str, mime: str, parent: str) -> str:
        """A new file in folder `parent`; `src` its content, or the path of a file on disk. Returns its id.

        Content up to MULTIPART_MAX: one request (multipart). Bigger, or a file: a resumable upload, the file
        streamed from disk (never whole in memory: the incident's archives)."""
        if isinstance(src, bytes) and len(src) <= MULTIPART_MAX:
            boundary = uuid.uuid4().hex
            meta = json.dumps({"name": name, "parents": [parent]}).encode()
            body = (f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n".encode() + meta
                    + f"\r\n--{boundary}\r\nContent-Type: {mime}\r\n\r\n".encode() + src
                    + f"\r\n--{boundary}--\r\n".encode())
            status, text, _ = await self._authed("POST", DRIVE_MULTIPART, timeout=60, data=body,
                                                 headers={"Content-Type": f"multipart/related; boundary={boundary}"})
        else:
            size = len(src) if isinstance(src, bytes) else os.path.getsize(src)
            status, text, headers = await self._authed(
                "POST", DRIVE_UPLOAD, timeout=20, json={"name": name, "parents": [parent]},
                headers={"X-Upload-Content-Type": mime, "X-Upload-Content-Length": str(size)})
            if status != 200 or not headers.get("Location"):
                raise ApiError(status, "upload session: " + _error_message(status, text))
            put = {"headers": {"Content-Type": mime, "Content-Length": str(size)}}
            if isinstance(src, bytes):
                status, text, _ = await self._request("PUT", headers["Location"], timeout=300, data=src, **put)
            else:
                with open(src, "rb") as f:  # noqa: ASYNC230 - aiohttp reads a file payload in its executor
                    status, text, _ = await self._request("PUT", headers["Location"], timeout=3600, data=f, **put)
        if status not in (200, 201):
            raise ApiError(status, "upload: " + _error_message(status, text))
        return _json_field(text, "id", "upload")["id"]
