"""Read handwriting with a local vision model behind an OpenAI-compatible
API (llama-server, LM Studio, Ollama...). Nothing is sent anywhere else."""

from __future__ import annotations

import base64
import io
import os

import requests
from PIL import Image

# Bump when a prompt changes, so cached results from the old prompt are re-read.
PROMPT_VERSION = "2"
NOTEBOOK_PROMPT = (
    "Transcribe the handwriting on this notebook page as Markdown, top to bottom. "
    "Write only words that are actually written on the page; never guess or add words. "
    "Keep the writer's line breaks. For each drawing, diagram or symbol (boxes, arrows, "
    "shapes), write [drawing: short description] where it appears. "
    "Output only the transcription. If nothing is legible, output NONE."
)
MARGIN_PROMPT = (
    "This is a page of a document a reader annotated. Their handwriting is in "
    "red ink; printed text is black or blue. Transcribe only the red "
    "handwritten notes, exactly as written, one note per line. Write only words "
    "that are actually written in red; never guess or add words. If a red mark "
    "is a drawing, arrow or underline rather than words, skip it. Output only "
    "the notes. If there are no handwritten words, output NONE."
)


class OcrError(RuntimeError):
    pass


class Ocr:
    def __init__(self, url: str, model: str = "", api_key_env: str = "", timeout: float = 300):
        self.url = url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.headers = {}
        key = os.environ.get(api_key_env, "") if api_key_env else ""
        if key:
            self.headers["Authorization"] = f"Bearer {key}"

    def available(self) -> bool:
        try:
            r = requests.get(self.url + "/models", headers=self.headers, timeout=3)
            return r.ok
        except requests.RequestException:
            return False

    def _ask(self, body: dict, what: str) -> str:
        """POST a chat request; the answer's text. Thinking models are asked
        not to think (llama.cpp's chat_template_kwargs; servers that refuse the
        option get the request again without it): their thoughts would use up
        the answer's tokens and leave it empty."""
        if self.model:
            body["model"] = self.model
        body = {**body, "chat_template_kwargs": {"enable_thinking": False}}
        for attempt in range(2):
            try:
                r = requests.post(self.url + "/chat/completions", json=body, headers=self.headers,
                                  timeout=self.timeout)
            except requests.RequestException as exc:
                raise OcrError(f"{what} not reachable at {self.url}: {exc}") from exc
            if r.status_code in (400, 422) and "chat_template_kwargs" in body and attempt == 0:
                body = {k: v for k, v in body.items() if k != "chat_template_kwargs"}
                continue
            break
        if not r.ok:
            raise OcrError(f"{what} error {r.status_code}: {r.text[:300]}")
        choice = r.json()["choices"][0]
        text = (choice["message"].get("content") or "").strip()
        if not text and choice.get("finish_reason") == "length":
            raise OcrError(f"{what} ran out of room before answering"
                           + (" (it spent it thinking: turn thinking off for this model)"
                              if choice["message"].get("reasoning_content") else ""))
        return text

    def complete(self, prompt: str, max_tokens: int = 4000) -> str:
        """A text-only request (used to translate articles)."""
        body = {"messages": [{"role": "user", "content": prompt}], "temperature": 0,
                "max_tokens": max_tokens}
        return self._ask(body, "local model")

    def read(self, image: Image.Image, prompt: str) -> str:
        image = image.copy()
        image.thumbnail((1600, 1600))  # plenty for handwriting, keeps requests small
        buf = io.BytesIO()
        image.save(buf, format="PNG")
        data = base64.b64encode(buf.getvalue()).decode()
        body = {
            "messages": [{"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{data}"}},
                {"type": "text", "text": prompt},
            ]}],
            "temperature": 0,
            "max_tokens": 1500,
        }
        text = self._ask(body, "vision model")
        text = text.strip()
        if text.startswith("```"):
            text = text.strip("`").removeprefix("markdown").strip()
        return "" if text.upper().rstrip(".") == "NONE" else text
