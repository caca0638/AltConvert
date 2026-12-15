"""Deterministic Turkish OCR text normalization and post-processing."""

from __future__ import annotations

import re
import unicodedata

# Matches end-of-line hyphenation between two letters (e.g., "kelime-\nler" -> "kelimeler")
_HYPHEN_WRAP_RE = re.compile(
    r"([A-Za-zÇĞIİÖŞÜçğıöşü]{2,})-\s*\n([a-zçğıöşü]+)"
)
_MULTI_BLANK_RE = re.compile(r"\n{3,}")
_ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\ufeff]")
_NBSP_SPACE_RE = re.compile(r"[\u00a0\u2009\u202f]")
_MULTI_HSPACE_RE = re.compile(r"[ \t]{2,}")

_LATEX_FRAC_RE = re.compile(r"\\d?frac\s*\{([^{}]+)\}\s*\{([^{}]+)\}")
_LATEX_WRAP_CMD_RE = re.compile(r"\\(?:text|mathrm|mathbf|mathit|operatorname)\s*\{([^{}]+)\}")
_LATEX_BRACED_SUB_RE = re.compile(r"_\{([^{}]+)\}")
_LATEX_BRACED_SUP_RE = re.compile(r"\^\{([^{}]+)\}")
_LATEX_DOLLAR_RE = re.compile(r"\$\$\s*([^$\n]+?)\s*\$\$|\$\s*([^$\n]+?)\s*\$(?!\d)")
_CURRENCY_START_RE = re.compile(r"^\d+(?:[.,]\d+)?(?:\s|$)")
_MATH_TOKEN_RE = re.compile(r"[\\=^_{}()/*+±≤≥≠≈→·×°√θΘωΩαβγδΔπσΣφΦτμλ]")

_SUBSCRIPT_MAP = str.maketrans("0123456789+-", "₀₁₂₃₄₅₆₇₈₉₊₋")

_LATEX_COMMANDS: tuple[tuple[str, str], ...] = (
    (r"\rightarrow", "→"),
    (r"\leftarrow", "←"),
    (r"\approx", "≈"),
    (r"\theta", "θ"),
    (r"\Theta", "Θ"),
    (r"\omega", "ω"),
    (r"\Omega", "Ω"),
    (r"\alpha", "α"),
    (r"\delta", "δ"),
    (r"\Delta", "Δ"),
    (r"\sigma", "σ"),
    (r"\Sigma", "Σ"),
    (r"\gamma", "γ"),
    (r"\Gamma", "Γ"),
    (r"\lambda", "λ"),
    (r"\degree", "°"),
    (r"\times", "×"),
    (r"\beta", "β"),
    (r"\cdot", "·"),
    (r"\circ", "°"),
    (r"\sqrt", "√"),
    (r"\leq", "≤"),
    (r"\geq", "≥"),
    (r"\neq", "≠"),
    (r"\phi", "φ"),
    (r"\Phi", "Φ"),
    (r"\tau", "τ"),
    (r"\sin", "sin"),
    (r"\cos", "cos"),
    (r"\tan", "tan"),
    (r"\cot", "cot"),
    (r"\log", "log"),
    (r"\pi", "π"),
    (r"\mu", "μ"),
    (r"\pm", "±"),
    (r"\le", "≤"),
    (r"\ge", "≥"),
    (r"\to", "→"),
    (r"\ln", "ln"),
)
_LATEX_CMD_PATTERN = re.compile(
    "|".join(re.escape(cmd) for cmd, _ in _LATEX_COMMANDS) + r"(?![A-Za-z])"
)
_LATEX_CMD_LOOKUP = dict(_LATEX_COMMANDS)


def normalize_vlm_latex_and_unicode(text: str) -> str:
    """Convert raw VLM LaTeX math fragments and odd Unicode glyphs into readable plain text."""
    out = _NBSP_SPACE_RE.sub(" ", text).replace("\u037e", ";")

    def _replace_frac(match: re.Match[str]) -> str:
        num = match.group(1).strip()
        den = match.group(2).strip()
        if any(op in num for op in ("+", "-", " ")) and not num.startswith("("):
            num = f"({num})"
        if any(op in den for op in ("+", "-", " ")) and not den.startswith("("):
            den = f"({den})"
        return f"{num}/{den}"

    for _ in range(2):
        out = _LATEX_FRAC_RE.sub(_replace_frac, out)

    out = _LATEX_WRAP_CMD_RE.sub(r"\1", out)
    out = _LATEX_CMD_PATTERN.sub(lambda m: _LATEX_CMD_LOOKUP[m.group(0)], out)
    out = re.sub(r"\\(?:left|right)(?![A-Za-z])", "", out)
    out = out.replace("^°", "°")

    def _replace_sub(match: re.Match[str]) -> str:
        inner = match.group(1).strip()
        if inner.isdigit():
            return inner.translate(_SUBSCRIPT_MAP)
        return inner

    def _replace_sup(match: re.Match[str]) -> str:
        inner = match.group(1).strip()
        if inner == "°":
            return "°"
        if inner == "2":
            return "²"
        if inner == "3":
            return "³"
        return f"^{inner}"

    out = _LATEX_BRACED_SUB_RE.sub(_replace_sub, out)
    out = _LATEX_BRACED_SUP_RE.sub(_replace_sup, out)

    def _unwrap_dollar(match: re.Match[str]) -> str:
        is_display = match.group(1) is not None
        inner = (match.group(1) if is_display else match.group(2) or "").strip()
        if not inner or _CURRENCY_START_RE.match(inner):
            return match.group(0)
        if not is_display and not _MATH_TOKEN_RE.search(inner) and len(inner) > 4:
            return match.group(0)
        return _MULTI_HSPACE_RE.sub(" ", inner)

    return _LATEX_DOLLAR_RE.sub(_unwrap_dollar, out)


def clean_ocr_text(text: str, *, language: str = "auto") -> str:
    """Clean control artifacts, NFC-normalize Unicode, and rejoin wrapped hyphenated words."""
    if not text:
        return ""

    # Normalize decomposed Turkish characters (e.g. combining dot/cedilla) to canonical NFC
    normalized = unicodedata.normalize("NFC", text)
    normalized = _ZERO_WIDTH_RE.sub("", normalized)
    normalized = normalize_vlm_latex_and_unicode(normalized)
    normalized = normalized.replace("\r\n", "\n").replace("\r", "\n")

    lines = [ln.rstrip() for ln in normalized.splitlines()]
    joined = "\n".join(lines).strip()

    low = (language or "auto").lower()
    if low in ("auto", "tr", "tr-tr", "tur+eng") or low.startswith(("tr", "en")):
        joined = _HYPHEN_WRAP_RE.sub(r"\1\2", joined)

    joined = _MULTI_BLANK_RE.sub("\n\n", joined)
    return joined
