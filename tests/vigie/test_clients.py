"""Payload builders and response parsers of custom_components/vigie/clients.py."""

import asyncio
import base64
import json

import pytest

from vigie_core import clients  # noqa: E402 - loaded by conftest.py

SCHEMA = {"type": "object", "properties": {"human_detected": {"type": "boolean"}}}


def test_payload_labels_each_image_then_prompt():
    body = clients.gemini_payload("Is there a human?", [b"a", b"bc"], SCHEMA)
    parts = body["contents"][0]["parts"]
    assert [p.get("text") for p in parts[::2]] == ["Image 1:", "Image 2:", "Is there a human?"]
    assert base64.b64decode(parts[3]["inline_data"]["data"]) == b"bc"
    gc = body["generationConfig"]
    assert gc["responseMimeType"] == "application/json" and gc["responseJsonSchema"] == SCHEMA
    assert gc["temperature"] == 0 and "thinkingConfig" not in gc


def _resp(text, **extra):
    return {"candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 1200, "candidatesTokenCount": 40, "thoughtsTokenCount": 7},
            **extra}


def test_parse_ok_and_usage():
    data, usage = clients.gemini_parse(_resp(json.dumps({"human_detected": True})))
    assert data == {"human_detected": True}
    assert usage == {"in": 1200, "out": 40, "thoughts": 7}


def test_parse_skips_thought_parts():
    r = {"candidates": [{"content": {"parts": [{"text": "hmm", "thought": True}, {"text": "{\"a\": 1}"}]}}]}
    assert clients.gemini_parse(r)[0] == {"a": 1}


@pytest.mark.parametrize("resp,match", [
    ({"promptFeedback": {"blockReason": "SAFETY"}}, "SAFETY"),
    ({"candidates": [{"content": {"parts": []}, "finishReason": "MAX_TOKENS"}]}, "MAX_TOKENS"),
    (_resp("not json"), "not JSON"),
    (_resp("[1, 2]"), "not an object"),
])
def test_parse_bad_answers(resp, match):
    with pytest.raises(clients.ApiError, match=match) as e:
        clients.gemini_parse(resp)
    assert e.value.status == 0 and e.value.retryable


def test_error_kinds():
    assert clients.ApiError(429, "x").kind == "quota"
    assert clients.ApiError(503, "x").kind == "overloaded"
    assert clients.ApiError(0, "timeout after 40 s", "timeout").kind == "timeout"
    assert clients.ApiError(0, "whatever").kind == "bad answer"
    assert clients.ApiError(400, "x").kind == "HTTP 400" and not clients.ApiError(400, "x").retryable
    assert clients._error_message(400, '{"error": {"message": "API key not valid"}}') == "API key not valid"


def test_drive_needs_refresh_token():
    with pytest.raises(ValueError, match="refresh_token"):
        clients.Drive(None, {"client_id": "a", "client_secret": "b"}, "F")


class FakeResp:
    def __init__(self, status, body, headers=None):
        self.status, self._body, self.headers = status, body, headers or {}

    async def __aenter__(self):
        await asyncio.sleep(0.01)
        return self

    async def __aexit__(self, *a):
        return False

    async def text(self):
        return self._body


class FakeSession:
    """Drive API stand-in: token, folder lookup/creation, and a scripted upload answer."""

    def __init__(self, upload_answers=()):
        self.created, self.lookups, self.calls, self.bodies = 0, 0, [], []
        self.upload_answers = list(upload_answers)

    def request(self, method, url, **kw):
        self.calls.append((method, url))
        if "oauth2" in url:
            return FakeResp(200, json.dumps({"access_token": "T", "expires_in": 3600}))
        if method == "GET":
            self.lookups += 1
            return FakeResp(200, json.dumps({"files": []}))
        if method == "POST" and url.startswith(clients.DRIVE_FILES):
            self.created += 1
            return FakeResp(200, json.dumps({"id": f"folder{self.created}"}))
        if method == "POST" and "uploadType=resumable" in url:
            return FakeResp(200, "", {"Location": "https://upload/session"})
        self.bodies.append(kw.get("data"))
        status, body = self.upload_answers.pop(0) if self.upload_answers else (200, json.dumps({"id": "F"}))
        return FakeResp(status, body)


def _drive(session):
    return clients.Drive(session, {"client_id": "a", "client_secret": "b", "refresh_token": "r"}, "ROOT")


def test_subfolder_created_once_under_concurrency():
    async def run():
        s = FakeSession()
        d = _drive(s)
        ids = await asyncio.gather(*(d.subfolder("incident_x") for _ in range(5)))
        return s, ids
    s, ids = asyncio.run(run())
    assert s.created == 1 and set(ids) == {"folder1"}


def test_forget_recreates_folder():
    async def run():
        s = FakeSession()
        d = _drive(s)
        await d.subfolder("2026-11-24")
        d.forget("2026-11-24")
        return s, await d.subfolder("2026-11-24")
    s, fid = asyncio.run(run())
    assert s.created == 2 and fid == "folder2"


def test_upload_bad_answer_is_api_error():
    async def run():
        d = _drive(FakeSession(upload_answers=[(200, "not json")]))
        await d.upload("a.jpg", b"x", "image/jpeg", "P")
    with pytest.raises(clients.ApiError, match="no id") as e:
        asyncio.run(run())
    assert e.value.kind == "bad answer" and e.value.retryable


def test_upload_small_in_one_request_big_resumable(monkeypatch):
    monkeypatch.setattr(clients, "MULTIPART_MAX", 10)
    s = FakeSession()

    async def run():
        d = _drive(s)
        small = await d.upload("a.jpg", b"jpeg", "image/jpeg", "P")
        n_small = len([c for c in s.calls if "upload/drive" in c[1]])
        big = await d.upload("b.mp4", b"x" * 20, "video/mp4", "P")
        return small, n_small, big
    small, n_small, big = asyncio.run(run())
    assert small == big == "F" and n_small == 1  # name and content in one POST
    assert b'"name": "a.jpg"' in s.bodies[0] and b"jpeg" in s.bodies[0] and b"Content-Type: image/jpeg" in s.bodies[0]
    assert any("uploadType=resumable" in c[1] for c in s.calls) and s.calls[-1][0] == "PUT"


def test_upload_a_file_is_streamed(tmp_path):
    f = tmp_path / "backfill_20261207_0900.tar.gz"
    f.write_bytes(b"z" * 20)
    s = FakeSession()

    async def run():
        return await _drive(s).upload(f.name, str(f), "application/gzip", "P")
    assert asyncio.run(run()) == "F"
    assert any("uploadType=resumable" in c[1] for c in s.calls) and s.calls[-1][0] == "PUT"
    assert getattr(s.bodies[-1], "name", None) == str(f)  # the open file, not its bytes


def test_rate_limit_is_retryable():
    assert clients.ApiError(403, "User rate limit exceeded.").retryable
    assert clients.ApiError(429, "x").rate_limited
    assert not clients.ApiError(403, "The user does not have sufficient permissions").retryable


def test_list_folders_and_trash():
    class S:
        def __init__(self):
            self.calls = []

        def request(self, method, url, **kw):
            self.calls.append((method, url, kw))
            if "oauth2" in url:
                return FakeResp(200, json.dumps({"access_token": "T", "expires_in": 3600}))
            if method == "GET" and "pageToken" not in kw.get("params", {}):
                return FakeResp(200, json.dumps({"files": [{"id": "1", "name": "2026-11-01"}], "nextPageToken": "p2"}))
            if method == "GET":
                return FakeResp(200, json.dumps({"files": [{"id": "2", "name": "incident_20261101_120000"}]}))
            return FakeResp(200, json.dumps({"id": "1"}))

    async def run():
        s = S()
        d = _drive(s)
        got = await d.list_folders("ROOT")
        await d.trash("1")
        return s, got
    s, got = asyncio.run(run())
    assert [f["name"] for f in got] == ["2026-11-01", "incident_20261101_120000"]
    method, url, kw = s.calls[-1]
    assert method == "PATCH" and url.endswith("/files/1") and kw["json"] == {"trashed": True}
    assert "folder" in s.calls[1][2]["params"]["q"]  # folders only


# --------------------------------------------------------------------------- OpenAI-compatible

def test_openai_payload_labels_each_image_then_prompt():
    body = clients.openai_payload("qwen3-vl", "Is there a human?", [b"a", b"bc"], SCHEMA)
    assert body["model"] == "qwen3-vl" and body["temperature"] == 0
    assert body["messages"][0]["role"] == "system"
    content = body["messages"][1]["content"]
    assert [c.get("text") for c in content[::2]] == ["Image 1:", "Image 2:", "Is there a human?"]
    url = content[3]["image_url"]["url"]
    assert url.startswith("data:image/jpeg;base64,") and base64.b64decode(url.split(",", 1)[1]) == b"bc"
    rf = body["response_format"]
    assert rf["type"] == "json_schema" and rf["json_schema"]["schema"] == SCHEMA and "strict" not in rf["json_schema"]


def _oresp(content, finish="stop", **usage):
    return {"choices": [{"message": {"role": "assistant", "content": content}, "finish_reason": finish}],
            "usage": {"prompt_tokens": 900, "completion_tokens": 50, **usage}}


def test_openai_parse_ok_and_usage():
    data, usage = clients.openai_parse(_oresp(json.dumps({"human_detected": False}),
                                              completion_tokens_details={"reasoning_tokens": 20}))
    assert data == {"human_detected": False}
    assert usage == {"in": 900, "out": 30, "thoughts": 20}


def test_openai_parse_strips_a_code_fence_and_reads_content_parts():
    assert clients.openai_parse(_oresp('```json\n{"a": 1}\n```'))[0] == {"a": 1}
    assert clients.openai_parse(_oresp([{"type": "text", "text": '{"a": 2}'}]))[0] == {"a": 2}


@pytest.mark.parametrize("resp,match", [
    ({"choices": []}, "no choice"),
    (_oresp(None, "length"), "empty \\(length\\)"),
    (_oresp("nope"), "not JSON"),
    (_oresp("[1]"), "not an object"),
    ({"choices": [{"message": {"refusal": "I can't"}}]}, "refused"),
])
def test_openai_parse_bad_answers(resp, match):
    with pytest.raises(clients.ApiError, match=match) as e:
        clients.openai_parse(resp)
    assert e.value.status == 0 and e.value.retryable


class _Resp:
    def __init__(self, status, text):
        self.status, self._text = status, text

    async def text(self):
        return self._text

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class _Session:
    def __init__(self, status, text):
        self.status, self.text, self.calls = status, text, []

    def post(self, url, json, headers):
        self.calls.append((url, json, headers))
        return _Resp(self.status, self.text)


def test_vision_client_routes_by_provider():
    s = _Session(200, json.dumps(_oresp('{"a": 1}')))
    c = clients.VisionClient(s, "openai", "", "http://ollama:11434/v1/")
    data, _ = asyncio.run(c.ask("m", "p", [b"x"], SCHEMA))
    url, body, headers = s.calls[0]
    assert data == {"a": 1} and url == "http://ollama:11434/v1/chat/completions" and headers == {}
    assert body["model"] == "m"
    clients.VisionClient(s, "openai", "sk-1", clients.OPENAI_URL)._request("m", "p", [], SCHEMA)
    assert clients.VisionClient(s, "openai", "sk-1", "u")._request("m", "p", [], SCHEMA)[2] == \
        {"Authorization": "Bearer sk-1"}
    g = _Session(200, json.dumps(_resp('{"b": 2}')))
    data, usage = asyncio.run(clients.VisionClient(g, "gemini", "K").ask("gemini-x", "p", [], SCHEMA))
    assert data == {"b": 2} and usage["in"] == 1200
    assert g.calls[0][0].endswith("/models/gemini-x:generateContent") and g.calls[0][2] == {"x-goog-api-key": "K"}


def test_vision_client_http_error():
    s = _Session(429, '{"error": {"message": "slow down"}}')
    with pytest.raises(clients.ApiError, match="slow down") as e:
        asyncio.run(clients.VisionClient(s, "openai", "k", "http://x/v1").ask("m", "p", [], SCHEMA))
    assert e.value.kind == "quota"
    with pytest.raises(ValueError):
        clients.VisionClient(s, "claude", "k")
