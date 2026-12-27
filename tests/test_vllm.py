import json

import pytest

from app import llm, qwen


def test_local_url():
    for url in [
        "http://localhost:8000/v1",
        "http://127.0.0.1:8000/v1",
        "http://[::1]:8000/v1",
        "http://192.168.10.8:8000/v1",
        "http://10.1.0.2/v1",
    ]:
        assert llm.checked_url(url + "/", True) == url
        with pytest.raises(ValueError):
            llm.checked_url(url, False)
    for url in [
        "http://example.org/v1",
        "http://127.0.0.1:8000",
        "https://key@host/v1",
        "http://169.254.169.254/v1",
        "https://server/v1?token=key",
    ]:
        with pytest.raises(ValueError):
            llm.checked_url(url, True)


def test_probe(monkeypatch):
    monkeypatch.setattr(qwen, "demo", False)
    monkeypatch.setattr(qwen, "MODEL", "qwen-fixed")
    monkeypatch.setattr(llm, "models", lambda: ["other"])
    monkeypatch.setattr(qwen, "transport", lambda _: pytest.fail("wrong model"))
    with pytest.raises(ValueError, match="LLM_MODEL"):
        llm.preflight()
    monkeypatch.setattr(llm, "models", lambda: ["other", "qwen-fixed"])

    def probe(payload):
        req = json.loads(payload)
        assert req["model"] == "qwen-fixed" and req["chat_template_kwargs"] == {
            "enable_thinking": False
        }
        assert req["response_format"]["type"] == "json_schema"
        return {"events": [], "issues": []}, {}

    monkeypatch.setattr(qwen, "transport", probe)
    llm.preflight()
    monkeypatch.setattr(qwen, "transport", lambda _: ({"events": []}, {}))
    with pytest.raises(ValueError, match="issues"):
        llm.preflight()
