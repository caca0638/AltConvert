"""100% offline Ollama Vision & Turkish text post-processing providers for OCR."""

from __future__ import annotations

import base64
import json
import re
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from collections.abc import Callable

VALID_OCR_PROVIDERS: Final[set[str]] = {"auto", "ollama_vision", "winrt"}

OCR_PROVIDER_LABELS: Final[list[tuple[str, str]]] = [
    ("auto", "Otomatik (Akıllı Seçim)"),
    ("ollama_vision", "El Yazısı AI (Ollama Yerel)"),
    ("winrt", "Hızlı Sistem OCR (Windows)"),
]

DEFAULT_OLLAMA_URL: Final[str] = "http://127.0.0.1:11434"
DEFAULT_OLLAMA_VISION_MODEL: Final[str] = "glm-ocr"
DEFAULT_OLLAMA_TEXT_MODEL: Final[str] = "qwen2.5:3b"

_VISION_KEYWORDS: Final[tuple[str, ...]] = (
    "qwen3-vl",
    "qwen2.5vl",
    "qwen2.5-vl",
    "qwen2-vl",
    "glm-ocr",
    "deepseek-ocr",
    "minicpm-v",
    "llama3.2-vision",
    "granite3.2-vision",
    "llava",
    "moondream",
    "bakllava",
    "vision",
    "-vl",
)

_OCR_SYSTEM_PROMPT_TR = (
    "Sen uzman bir Türkçe ve çok dilli optik karakter tanıma (OCR) ve el yazısı "
    "transkripsiyon motorusun.\n"
    "Kurallar:\n"
    "1. Yalnızca görüntüde gerçekte yazan metni birebir aktar. Açıklama, giriş cümlesi, "
    "yorum, özet veya markdown kod bloğu ekleme.\n"
    "2. Satır yapısını, paragrafları, madde işaretlerini ve numaralandırmayı olduğu gibi koru.\n"
    "3. Türkçe harflere ve noktalama işaretlerine (ç, ğ, ı, İ, ö, ş, ü, Ç, Ğ, Ö, Ş, Ü) "
    "azami dikkat et; el yazısı kelimeleri dil bağlamıyla doğru harfle eşleştir.\n"
    "4. Tamamen okunamayan tekil bir kelime varsa kelime uydurma, sadece [?] yaz."
)

_CLEANUP_SYSTEM_PROMPT_TR = (
    "You are an expert multilingual OCR and handwriting proofreader (Turkish, English, "
    "Spanish, and other languages).\n"
    "The input is raw OCR output from handwriting or a scanned document. Fix obvious OCR "
    "spelling, character, and diacritic glitches using sentence context (e.g. Turkish "
    "ı/i, ş/s, ğ/g, ü/u, ö/o, ç/c; Spanish á/é/í/ó/ú/ñ; English OCR letter confusions).\n"
    "Strict rules:\n"
    "- ALWAYS keep the original language of the input text. NEVER translate to another language.\n"
    "- NEVER skip, summarize, or delete any line, heading, bullet item, or intro paragraph.\n"
    "- NEVER alter mathematical expressions, units, numbers, or variables (e.g. θ, ω, α, V, "
    "s(m,mm), dθ/dt, ds/dt, dV/dt, AB, CD).\n"
    "- NEVER renumber or change leading bullet labels (a), b), 1), i), j), k)).\n"
    "- Do NOT add explanations, comments, quotes, or markdown backticks/code blocks. "
    "Preserve line layout and return ONLY the corrected plain text."
)


_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def normalize_ollama_url(raw_url: str | None, *, allow_remote: bool = False) -> str:
    """Normalize Ollama HTTP base URL safely, restricting to loopback by default."""
    from urllib.parse import urlparse

    url = (raw_url or DEFAULT_OLLAMA_URL).strip().rstrip("/")
    if not url:
        return DEFAULT_OLLAMA_URL
    if not url.startswith(("http://", "https://")):
        url = f"http://{url}"
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or not host:
        return DEFAULT_OLLAMA_URL
    if not allow_remote and host not in _LOOPBACK_HOSTS:
        return DEFAULT_OLLAMA_URL
    return url


def is_vision_model_name(model_name: str) -> bool:
    """Return True if an Ollama model tag is a multimodal vision/OCR model."""
    low = (model_name or "").strip().lower()
    return any(tok in low for tok in _VISION_KEYWORDS)


def _http_json(
    url: str,
    *,
    payload: dict[str, Any] | None = None,
    timeout: float = 5.0,
) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    parsed = json.loads(raw)
    return parsed if isinstance(parsed, dict) else {}


def is_ollama_running(base_url: str = DEFAULT_OLLAMA_URL, timeout: float = 1.5) -> bool:
    """Return True if local Ollama daemon responds cleanly."""
    clean_url = normalize_ollama_url(base_url)
    try:
        data = _http_json(f"{clean_url}/api/version", timeout=timeout)
        return "version" in data
    except Exception:
        return False


def probe_ollama_status(
    base_url: str = DEFAULT_OLLAMA_URL, timeout: float = 0.8
) -> tuple[bool, list[str]]:
    """Probe local Ollama daemon and fetch installed model names in a single request."""
    clean_url = normalize_ollama_url(base_url)
    try:
        data = _http_json(f"{clean_url}/api/tags", timeout=timeout)
    except Exception:
        return False, []
    models_raw = data.get("models")
    if not isinstance(models_raw, list):
        return True, []
    names = [
        str(item["name"])
        for item in models_raw
        if isinstance(item, dict) and item.get("name")
    ]
    return True, names


def list_ollama_models(base_url: str = DEFAULT_OLLAMA_URL, timeout: float = 2.0) -> list[str]:
    """Return installed Ollama model names (empty list if daemon is unreachable)."""
    _, names = probe_ollama_status(base_url=base_url, timeout=timeout)
    return names


def pick_best_ollama_vision_model(
    models: list[str],
    preferred: str = DEFAULT_OLLAMA_VISION_MODEL,
) -> str | None:
    """Select the preferred vision model or best installed fallback."""
    if not models:
        return None
    pref_low = (preferred or "").strip().lower()
    if pref_low:
        for m in models:
            if m.lower() == pref_low or m.lower().startswith(f"{pref_low}:"):
                return m

    priority = (
        "glm-ocr",
        "qwen2.5vl:3b",
        "qwen3-vl:4b",
        "qwen3-vl:2b",
        "deepseek-ocr",
        "minicpm-v",
    )
    for target in priority:
        for m in models:
            if m.lower() == target or m.lower().startswith(target):
                return m

    for m in models:
        if is_vision_model_name(m):
            return m
    return None


_OCR_ONLY_VISION_MODELS = ("glm-ocr", "deepseek-ocr", "olmocr")


def pick_best_ollama_text_model(
    models: list[str],
    preferred: str = DEFAULT_OLLAMA_TEXT_MODEL,
) -> str | None:
    """Select an installed Ollama text model for Turkish OCR cleanup."""
    if not models:
        return None
    pref_low = (preferred or "").strip().lower()
    if pref_low:
        for m in models:
            if m.lower() == pref_low or m.lower().startswith(f"{pref_low}:"):
                return m
    for m in models:
        if not is_vision_model_name(m):
            return m
    for m in models:
        low = m.lower()
        if not any(tag in low for tag in _OCR_ONLY_VISION_MODELS):
            return m
    return None


def strip_model_wrappers(raw_text: str) -> str:
    """Strip accidental <think> blocks or outer markdown code fences returned by VLMs."""
    cleaned = re.sub(r"<think>.*?</think>", "", raw_text or "", flags=re.DOTALL | re.IGNORECASE)
    cleaned = cleaned.strip()
    fence_match = re.fullmatch(r"```[a-zA-Z0-9_-]*\n?(.*?)\n?```", cleaned, flags=re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1).strip()
    return cleaned


def collapse_repetition_loops(text: str, *, min_repeats: int = 4) -> str:
    """Truncate runaway VLM n-gram repetition loops (>= min_repeats consecutive blocks)."""
    lines = text.splitlines()
    if len(lines) < min_repeats:
        return text

    norm = [ln.strip().lower() for ln in lines]
    i = 0
    out: list[str] = []
    n = len(lines)
    while i < n:
        collapsed = False
        for k in (1, 2, 3, 4):
            if i + k * min_repeats > n:
                continue
            unit_norm = norm[i : i + k]
            if not any(unit_norm):
                continue
            repeats = 1
            while (
                i + (repeats + 1) * k <= n
                and norm[i + repeats * k : i + (repeats + 1) * k] == unit_norm
            ):
                repeats += 1
            if repeats >= min_repeats:
                out.extend(lines[i : i + k])
                i += repeats * k
                collapsed = True
                break
        if not collapsed:
            out.append(lines[i])
            i += 1
    return "\n".join(out).strip()


def _chat_ollama(
    *,
    base_url: str,
    model: str,
    messages: list[dict[str, Any]],
    timeout: float,
    num_ctx: int = 2048,
    num_predict: int = 4096,
    cancel_event: threading.Event | None = None,
) -> str:
    clean_url = normalize_ollama_url(base_url)
    # Note: Do NOT pass "think": False for qwen3-vl on Ollama 0.40.x — it triggers runaway
    # thinking tokens ending in done_reason="length" with empty message.content.
    use_stream = cancel_event is not None
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "stream": use_stream,
        "options": {
            "temperature": 0.0,
            "num_ctx": num_ctx,
            "num_predict": num_predict,
            "repeat_penalty": 1.08,
            "repeat_last_n": 64,
        },
    }
    try:
        if use_stream:
            body = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                f"{clean_url}/api/chat",
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            parts: list[str] = []
            done_reason = ""
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                for raw_line in resp:
                    if cancel_event is not None and cancel_event.is_set():
                        raise RuntimeError("OCR işlemi iptal edildi.")
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line:
                        continue
                    try:
                        chunk = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(chunk, dict):
                        continue
                    if chunk.get("error"):
                        raise RuntimeError(f"Ollama hatası: {chunk['error']}")
                    msg_chunk = chunk.get("message")
                    if isinstance(msg_chunk, dict) and msg_chunk.get("content"):
                        parts.append(str(msg_chunk["content"]))
                    elif chunk.get("response"):
                        parts.append(str(chunk["response"]))
                    if chunk.get("done_reason"):
                        done_reason = str(chunk["done_reason"])
                    if chunk.get("done"):
                        break
            raw_out = strip_model_wrappers("".join(parts))
            resp_done_reason = done_reason
        else:
            resp_obj = _http_json(f"{clean_url}/api/chat", payload=payload, timeout=timeout)
            if resp_obj.get("error"):
                raise RuntimeError(f"Ollama hatası: {resp_obj['error']}")
            msg = resp_obj.get("message")
            if isinstance(msg, dict):
                raw_out = strip_model_wrappers(str(msg.get("content", "")))
            elif "response" in resp_obj:
                raw_out = strip_model_wrappers(str(resp_obj.get("response", "")))
            else:
                raw_out = ""
            resp_done_reason = str(resp_obj.get("done_reason", ""))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Ollama HTTP hatası ({exc.code}): {exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(
            f"Yerel Ollama servisine bağlanılamadı ({clean_url}). Ollama açık mı?"
        ) from exc
    except TimeoutError as exc:
        raise RuntimeError("Yerel Ollama yanıt süresi doldu (zaman aşımı).") from exc

    if raw_out:
        raw_out = collapse_repetition_loops(raw_out)

    if not raw_out and resp_done_reason == "length":
        raise RuntimeError(
            "Yerel AI modeli bağlam sınırına ulaştı ve yanıt üretemedi. "
            "Daha küçük veya daha net bir bölge seçmeyi deneyin."
        )
    return raw_out


def run_ollama_vision_ocr(
    image_path: Path,
    *,
    model: str = DEFAULT_OLLAMA_VISION_MODEL,
    language: str = "auto",
    base_url: str = DEFAULT_OLLAMA_URL,
    cancel_event: threading.Event | None = None,
    timeout: float = 120.0,
) -> str:
    """Run local Ollama Vision-Language OCR on a preprocessed image file."""
    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("OCR işlemi iptal edildi.")

    img_bytes = image_path.read_bytes()
    b64_img = base64.b64encode(img_bytes).decode("ascii")

    model_low = (model or "").strip().lower()
    low = (language or "auto").lower()
    if "glm-ocr" in model_low:
        user_prompt = "Text Recognition:"
    elif low.startswith("en"):
        user_prompt = "Read all English text in this image verbatim."
    elif low in ("auto", "tr", "tr-tr", "tur+eng"):
        user_prompt = "Read all Turkish text in this image verbatim."
    else:
        user_prompt = f"Read all {language} text in this image verbatim."

    messages: list[dict[str, Any]] = [
        {"role": "user", "content": user_prompt, "images": [b64_img]},
    ]
    text = _chat_ollama(
        base_url=base_url,
        model=model,
        messages=messages,
        timeout=timeout,
        num_ctx=4096,
        num_predict=4096,
        cancel_event=cancel_event,
    )
    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("OCR işlemi iptal edildi.")
    return text


_BULLET_PREFIX_RE = re.compile(r"^([A-Za-zÇĞIİÖŞÜçğıöşü0-9]{1,3}[).])\s+(.*)$")


def _preserve_cleanup_invariants(raw_text: str, cleaned_text: str) -> str:
    """Guard against Ollama cleanup dropping lines or shifting bullet prefixes."""
    if not cleaned_text.strip():
        return raw_text

    raw_nonempty = [ln for ln in raw_text.splitlines() if ln.strip()]
    clean_lines = cleaned_text.splitlines()
    clean_nonempty = [ln for ln in clean_lines if ln.strip()]

    # Reject accidental aggressive summarization/truncation by local LLM
    if len(raw_nonempty) >= 4 and len(clean_nonempty) < int(len(raw_nonempty) * 0.70):
        return raw_text

    # When non-empty line counts align, lock original bullet labels (a), b), i), j), 1), ...)
    if len(raw_nonempty) == len(clean_nonempty):
        fixed_nonempty: list[str] = []
        for raw_ln, cln_ln in zip(raw_nonempty, clean_nonempty, strict=True):
            m_raw = _BULLET_PREFIX_RE.match(raw_ln.strip())
            m_cln = _BULLET_PREFIX_RE.match(cln_ln.strip())
            if m_raw and m_cln and m_raw.group(1) != m_cln.group(1):
                fixed_nonempty.append(f"{m_raw.group(1)} {m_cln.group(2)}")
            else:
                fixed_nonempty.append(cln_ln)
        it = iter(fixed_nonempty)
        return "\n".join(next(it) if ln.strip() else "" for ln in clean_lines).strip()

    return cleaned_text


def run_ollama_turkish_cleanup(
    raw_text: str,
    *,
    model: str = DEFAULT_OLLAMA_TEXT_MODEL,
    base_url: str = DEFAULT_OLLAMA_URL,
    timeout: float = 120.0,
    cancel_event: threading.Event | None = None,
) -> str:
    """Repair OCR spelling/diacritic glitches offline while preserving input language."""
    if not raw_text.strip():
        return raw_text
    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("AI metin düzeltme işlemi iptal edildi.")
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": _CLEANUP_SYSTEM_PROMPT_TR},
        {"role": "user", "content": raw_text},
    ]
    ctx_size = max(4096, min(16384, len(raw_text) * 2 + 1024))
    cleaned = _chat_ollama(
        base_url=base_url,
        model=model,
        messages=messages,
        timeout=timeout,
        num_ctx=ctx_size,
        num_predict=max(512, len(raw_text) + 256),
        cancel_event=cancel_event,
    )
    if not cleaned:
        return raw_text
    return _preserve_cleanup_invariants(raw_text, cleaned)


def pull_ollama_model(
    model: str,
    *,
    base_url: str = DEFAULT_OLLAMA_URL,
    progress_callback: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
    timeout: float = 1800.0,
) -> None:
    """Stream model download via local Ollama /api/pull endpoint."""
    clean_url = normalize_ollama_url(base_url)
    payload = json.dumps({"model": model, "stream": True}).encode("utf-8")
    req = urllib.request.Request(
        f"{clean_url}/api/pull",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        for raw_line in resp:
            if cancel_event is not None and cancel_event.is_set():
                raise RuntimeError("Model indirme iptal edildi.")
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                evt = json.loads(line)
            except json.JSONDecodeError:
                continue
            if evt.get("error"):
                raise RuntimeError(f"Ollama indirme hatası: {evt['error']}")
            if progress_callback:
                status = str(evt.get("status", ""))
                total = int(evt.get("total", 0) or 0)
                completed = int(evt.get("completed", 0) or 0)
                if total > 0:
                    pct = int((completed / total) * 100)
                    progress_callback(f"{status} (%{pct})")
                elif status:
                    progress_callback(status)
