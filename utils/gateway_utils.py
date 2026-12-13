# Copyright 2026 Trinect LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""LabSpace change: run PaperOrchestra's Gemini-shaped calls on any model behind
an OpenAI-compatible gateway (LabSpace uses the Vercel AI Gateway with Claude).

Switched on with PO_LLM_BACKEND=gateway. Every agent keeps calling
``call_gemini_with_contents``; that function hands the request here, where the
google-genai ``Part`` objects are turned into chat-completions content:
text stays text, images become data-URI image parts, and PDFs become their
extracted text (the gateway's chat endpoint has no PDF part).

Token usage of every call is appended to PO_USAGE_FILE so the caller can see
what a paper run cost.
"""

import base64
import io
import json
import os
import threading
import time

from openai import OpenAI  # type: ignore

_client = None
_client_lock = threading.Lock()
_usage_lock = threading.Lock()
_pace_lock = threading.Lock()
_last_call = [0.0]


def _pace():
    """Spaces calls PO_GATEWAY_MIN_INTERVAL seconds apart across threads
    (e.g. 1.8 for NVIDIA's free trial endpoint, which allows ~35 requests a
    minute). 0 or unset means no spacing."""
    interval = float(os.environ.get("PO_GATEWAY_MIN_INTERVAL", "0") or 0)
    if interval <= 0:
        return
    with _pace_lock:
        wait = _last_call[0] + interval - time.time()
        if wait > 0:
            time.sleep(wait)
        _last_call[0] = time.time()

DEFAULT_BASE_URL = "https://ai-gateway.vercel.sh/v1"
DEFAULT_MODEL = "anthropic/claude-sonnet-5.5"


def gateway_enabled() -> bool:
    return os.environ.get("PO_LLM_BACKEND", "").lower() == "gateway"


def _get_client() -> OpenAI:
    global _client
    if _client is None:
        with _client_lock:
            if _client is None:
                key = os.environ.get("AI_GATEWAY_API_KEY")
                if not key:
                    raise ValueError("AI_GATEWAY_API_KEY must be set when PO_LLM_BACKEND=gateway.")
                _client = OpenAI(
                    api_key=key,
                    base_url=os.environ.get("AI_GATEWAY_BASE_URL", DEFAULT_BASE_URL),
                    timeout=float(os.environ.get("PO_GATEWAY_TIMEOUT", "900")),
                    max_retries=0,
                )
    return _client


def gateway_model(requested: str) -> str:
    """Maps the Gemini model names hard-coded in the agents to gateway models.

    A name that already looks like a gateway id ("provider/model") is kept.
    Gemini "flash" names (used for quick search-style calls) map to the fast
    model; everything else maps to the main model.
    """
    if requested and "/" in requested:
        return requested
    main = os.environ.get("PO_GATEWAY_MODEL", DEFAULT_MODEL)
    if requested and "flash" in requested.lower():
        return os.environ.get("PO_GATEWAY_FAST_MODEL", main)
    return main


def _pdf_text(data: bytes) -> str:
    try:
        import pymupdf4llm  # type: ignore
        import fitz  # type: ignore

        doc = fitz.open(stream=io.BytesIO(data), filetype="pdf")
        return pymupdf4llm.to_markdown(doc)
    except Exception:
        try:
            from pypdf import PdfReader  # type: ignore

            reader = PdfReader(io.BytesIO(data))
            return "\n\n".join((page.extract_text() or "") for page in reader.pages)
        except Exception as exc:  # pragma: no cover - last resort
            return f"[PDF could not be read: {exc}]"


def _part_to_content(part):
    """One google-genai Part (or plain str) -> a list of chat content items."""
    if part is None:
        return []
    if isinstance(part, str):
        return [{"type": "text", "text": part}]
    if isinstance(part, dict):
        if "text" in part:
            return [{"type": "text", "text": str(part["text"])}]
        return [{"type": "text", "text": json.dumps(part)}]
    text = getattr(part, "text", None)
    if text:
        return [{"type": "text", "text": text}]
    inline = getattr(part, "inline_data", None)
    if inline is not None and getattr(inline, "data", None):
        mime = getattr(inline, "mime_type", "") or ""
        data = inline.data
        if mime == "application/pdf":
            return [{"type": "text", "text": "Paper PDF, as extracted text:\n\n" + _pdf_text(data)}]
        if mime.startswith("image/"):
            b64 = base64.b64encode(data).decode("utf-8")
            return [{"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}}]
        try:
            return [{"type": "text", "text": data.decode("utf-8")}]
        except Exception:
            return []
    parts = getattr(part, "parts", None)
    if parts:
        out = []
        for p in parts:
            out.extend(_part_to_content(p))
        return out
    return [{"type": "text", "text": str(part)}]


def contents_to_messages(contents, system_instruction=None):
    items = []
    seq = contents if isinstance(contents, (list, tuple)) else [contents]
    for part in seq:
        items.extend(_part_to_content(part))
    # Merge neighbouring text items so the request stays compact.
    merged = []
    for item in items:
        if merged and item["type"] == "text" and merged[-1]["type"] == "text":
            merged[-1] = {"type": "text", "text": merged[-1]["text"] + "\n\n" + item["text"]}
        else:
            merged.append(item)
    messages = []
    if system_instruction:
        messages.append({"role": "system", "content": str(system_instruction)})
    messages.append({"role": "user", "content": merged or [{"type": "text", "text": ""}]})
    return messages


def _record_usage(model: str, usage, seconds: float):
    path = os.environ.get("PO_USAGE_FILE")
    if not path or usage is None:
        return
    try:
        row = usage.model_dump() if hasattr(usage, "model_dump") else dict(usage)
    except Exception:
        row = {}
    row = {
        "model": model,
        "prompt_tokens": row.get("prompt_tokens", 0),
        "completion_tokens": row.get("completion_tokens", 0),
        "seconds": round(seconds, 2),
        "at": time.time(),
    }
    with _usage_lock:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")


def _complete(client, model, messages, max_tokens):
    """One chat completion -> (answer text, finish_reason, usage).

    With PO_GATEWAY_STREAM=1 the answer is streamed and joined here. Use it
    for a server behind a proxy that drops requests with no reply after a
    fixed time (Cloudflare, in front of Brev's public ports, ends them at
    100 s with HTTP 524, and a long section takes minutes). Streaming sends
    the reply's headers and reasoning tokens at once, so the request stays
    open. Reasoning text, if the server returns it separately, is not part of
    the answer either way.
    """
    if os.environ.get("PO_GATEWAY_STREAM", "") == "1":
        stream = client.chat.completions.create(
            model=model, messages=messages, max_tokens=max_tokens,
            stream=True, stream_options={"include_usage": True},
        )
        parts, finish_reason, usage = [], None, None
        for chunk in stream:
            if getattr(chunk, "usage", None) is not None:
                usage = chunk.usage
            for choice in getattr(chunk, "choices", None) or []:
                delta = getattr(choice, "delta", None)
                text = getattr(delta, "content", None) if delta is not None else None
                if text:
                    parts.append(text)
                if getattr(choice, "finish_reason", None):
                    finish_reason = choice.finish_reason
        return "".join(parts), finish_reason, usage
    response = client.chat.completions.create(model=model, messages=messages, max_tokens=max_tokens)
    choice = response.choices[0]
    return choice.message.content or "", choice.finish_reason, getattr(response, "usage", None)


def call_gateway_with_contents(
    contents,
    model_name: str,
    max_retries: int = 5,
    base_interval_sec: int = 5,
    result_parsing_func=None,
    generation_configs: dict = None,
    check_parsed_response_not_none: bool = True,
):
    """Same contract as gemini_utils.call_gemini_with_contents."""
    configs = dict(generation_configs or {})
    system_instruction = configs.pop("system_instruction", None)
    # Gemini-only settings: Google Search grounding is replaced by the
    # Semantic Scholar discovery step in the literature agent; sampling
    # settings are left to the model (current Claude models reject them).
    for key in ("tools", "temperature", "top_p", "top_k", "response_mime_type", "response_schema", "thinking_config"):
        configs.pop(key, None)

    model = gateway_model(model_name)
    messages = contents_to_messages(contents, system_instruction)
    max_tokens = int(os.environ.get("PO_GATEWAY_MAX_TOKENS", "32000"))
    client = _get_client()

    raw_response = None
    parsed_response = None
    for attempt in range(max_retries):
        try:
            _pace()
            started = time.time()
            raw_response, finish_reason, usage = _complete(client, model, messages, max_tokens)
            _record_usage(model, usage, time.time() - started)
            if not raw_response.strip():
                raise ValueError(f"Empty response from gateway (finish_reason={finish_reason})")
            parsed_response = result_parsing_func(raw_response) if result_parsing_func else raw_response
            if check_parsed_response_not_none:
                assert parsed_response is not None, "Parsed response is None"
            return {"raw_response": raw_response, "parsed_response": parsed_response}
        except Exception as e:
            message = str(e)
            print(f"Warning: gateway call (model={model}) failed on attempt {attempt + 1} of {max_retries}: {message[:300]}")
            if "400" in message and "context" in message.lower():
                raise
            if "401" in message or "403" in message:
                raise
            if attempt + 1 == max_retries:
                raise
            delay = base_interval_sec * (2 ** attempt)
            time.sleep(delay)
    return {"raw_response": raw_response, "parsed_response": parsed_response}
