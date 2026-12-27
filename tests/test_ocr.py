import pytest
import requests

from rmsend import ocr


class _Resp:
    def __init__(self, status, payload=None, text=""):
        self.status_code, self._payload, self.text = status, payload, text
        self.ok = status < 400

    def json(self):
        return self._payload


def _answer(content, finish="stop", reasoning=""):
    return _Resp(200, {"choices": [{"finish_reason": finish, "message": {
        "role": "assistant", "content": content, "reasoning_content": reasoning}}]})


def test_asks_thinking_models_not_to_think(monkeypatch):
    sent = []
    monkeypatch.setattr(requests, "post", lambda url, json, **kw: sent.append(json) or _answer("[[1]] Hi"))
    assert ocr.Ocr("http://x/v1").complete("Hola") == "[[1]] Hi"
    assert sent[0]["chat_template_kwargs"] == {"enable_thinking": False}


def test_server_refusing_the_option_gets_it_again_without(monkeypatch):
    sent = []

    def post(url, json, **kw):
        sent.append(json)
        if "chat_template_kwargs" in json:
            return _Resp(400, text="unknown field chat_template_kwargs")
        return _answer("fine")
    monkeypatch.setattr(requests, "post", post)
    assert ocr.Ocr("http://x/v1").complete("p") == "fine"
    assert len(sent) == 2 and "chat_template_kwargs" not in sent[1]


def test_an_answer_used_up_by_thinking_is_an_error_not_silence(monkeypatch):
    monkeypatch.setattr(requests, "post",
                        lambda url, json, **kw: _answer("", "length", "Let me think..."))
    with pytest.raises(ocr.OcrError, match="thinking"):
        ocr.Ocr("http://x/v1").complete("p")
