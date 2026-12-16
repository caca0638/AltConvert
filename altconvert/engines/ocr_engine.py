"""OCR (Optical Character Recognition) Engine for AltConvert.

Supports Windows Media OCR (WinRT native) as primary engine and Tesseract OCR
as fallback. Converts images and PDFs to text or searchable PDFs with invisible
text overlay (render_mode=3) using Arial for full Turkish character support.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

import pymupdf
from PIL import Image

from altconvert.config import get_tools_dir
from altconvert.engines import BaseEngine, ConversionError
from altconvert.engines._proc import run_cancellable_process, safe_temp_dir
from altconvert.engines.ocr_postprocess import clean_ocr_text
from altconvert.engines.ocr_preprocess import (
    MAX_OCR_DIM,
    VLM_DEFAULT_MAX_DIM,
    apply_preprocessing_pil,
    load_rgb_with_exif,
    preprocess_image_file,
    split_two_column_page_pil,
    upscale_vlm_block_pil,
)
from altconvert.engines.ocr_providers import (
    DEFAULT_OLLAMA_URL,
    DEFAULT_OLLAMA_VISION_MODEL,
    VALID_OCR_PROVIDERS,
    list_ollama_models,
    pick_best_ollama_vision_model,
    run_ollama_vision_ocr,
)

if TYPE_CHECKING:
    from collections.abc import Callable

_log = logging.getLogger("altconvert.ocr")

_TESS_LANG_MAP: dict[str, str] = {
    "tr": "tur+eng",
    "en": "eng",
    "es": "spa+eng",
    "de": "deu+eng",
    "fr": "fra+eng",
    "it": "ita+eng",
    "pt": "por+eng",
    "ru": "rus+eng",
    "ar": "ara+eng",
    "zh": "chi_sim+eng",
    "ja": "jpn+eng",
    "ko": "kor+eng",
}


@dataclass(frozen=True)
class OcrWord:
    """Individual recognized word with pixel coordinates."""

    text: str
    x: float
    y: float
    width: float
    height: float


@dataclass(frozen=True)
class OcrLine:
    """A line of text containing one or more words."""

    text: str
    words: list[OcrWord] = field(default_factory=list)


@dataclass(frozen=True)
class OcrPageResult:
    """OCR results for a single page or image."""

    text: str
    lines: list[OcrLine] = field(default_factory=list)
    image_width: int = 0
    image_height: int = 0

    @property
    def all_words(self) -> list[OcrWord]:
        words: list[OcrWord] = []
        for line in self.lines:
            words.extend(line.words)
        return words


WINDOWS_OCR_POWERSHELL_SCRIPT = """
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$extMethods = [System.WindowsRuntimeSystemExtensions].GetMethods()
$asTaskGeneric = ($extMethods | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

Function Await($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    $netTask.Result
}

[Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime] | Out-Null
$imgType = (
    'Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType = WindowsRuntime'
)
[Type]::GetType($imgType) | Out-Null
$storageType = 'Windows.Storage.StorageFile, Windows.Foundation, ContentType = WindowsRuntime'
[Type]::GetType($storageType) | Out-Null

if ($PathsFile -and (Test-Path -LiteralPath $PathsFile)) {
    $loaded = Get-Content -LiteralPath $PathsFile -Raw -Encoding UTF8 | ConvertFrom-Json
    $Paths = @($loaded)
}

$engine = $null
if ($TargetLang -and $TargetLang -ne 'auto') {
    $langs = [Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages
    foreach ($lg in $langs) {
        $cmp = [System.StringComparison]::OrdinalIgnoreCase
        if ($lg.LanguageTag -ieq $TargetLang -or $lg.LanguageTag.StartsWith($TargetLang, $cmp)) {
            $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lg)
            if ($null -ne $engine) { break }
        }
    }
}
if ($null -eq $engine) {
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
}
if ($null -eq $engine) {
    $langs = [Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages
    if ($langs.Count -gt 0) {
        $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($langs[0])
    }
}

if ($null -eq $engine) {
    Write-Output '{"error": "No OCR language recognizer available"}'
    exit 0
}

$results = @()
foreach ($p in $Paths) {
    $stream = $null
    $bitmap = $null
    try {
        $fAsync = [Windows.Storage.StorageFile]::GetFileFromPathAsync($p)
        $file = Await ($fAsync) ([Windows.Storage.StorageFile])
        $openAsync = $file.OpenAsync([Windows.Storage.FileAccessMode]::Read)
        $stream = Await ($openAsync) ([Windows.Storage.Streams.IRandomAccessStream])
        $decAsync = [Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)
        $decoder = Await ($decAsync) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bmpAsync = $decoder.GetSoftwareBitmapAsync()
        $bitmap = Await ($bmpAsync) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $ocrResult = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])

        $linesData = @()
        foreach ($line in $ocrResult.Lines) {
            $wordsData = @()
            foreach ($w in $line.Words) {
                $wordsData += @{
                    text = $w.Text
                    x = [math]::Round($w.BoundingRect.X, 2)
                    y = [math]::Round($w.BoundingRect.Y, 2)
                    w = [math]::Round($w.BoundingRect.Width, 2)
                    h = [math]::Round($w.BoundingRect.Height, 2)
                }
            }
            $linesData += @{ text = $line.Text; words = $wordsData }
        }
        $results += @{ path = $p; text = $ocrResult.Text; lines = $linesData; success = $true }
    } catch {
        $results += @{ path = $p; error = $_.Exception.Message; success = $false }
    } finally {
        if ($null -ne $bitmap) { try { $bitmap.Dispose() } catch {} }
        if ($null -ne $stream) { try { $stream.Dispose() } catch {} }
    }
}

$results | ConvertTo-Json -Depth 5 -Compress
"""


def find_tesseract_binary() -> str | None:
    """Find tesseract executable in AltConvert local tools, PATH, or standard install dirs."""
    tools_tess = get_tools_dir() / "tesseract"
    if tools_tess.exists():
        for cand in tools_tess.rglob("tesseract.exe"):
            if cand.is_file():
                return str(cand)

    which_path = shutil.which("tesseract") or shutil.which("tesseract.exe")
    if which_path:
        return which_path

    standard_paths = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        / "Tesseract-OCR"
        / "tesseract.exe",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
        / "Tesseract-OCR"
        / "tesseract.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Tesseract-OCR" / "tesseract.exe",
    ]
    for p in standard_paths:
        if p.is_file():
            return str(p)
    return None


_OCR_LANGUAGES_CACHE: list[tuple[str, str]] | None = None


def get_available_ocr_languages(force_refresh: bool = False) -> list[tuple[str, str]]:
    """Return available OCR languages as (code, display_name) pairs."""
    global _OCR_LANGUAGES_CACHE
    if _OCR_LANGUAGES_CACHE is not None and not force_refresh:
        return list(_OCR_LANGUAGES_CACHE)

    langs: list[tuple[str, str]] = [("auto", "Otomatik (Sistem Dili)")]
    seen = {"auto"}
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        cmd = (
            "Add-Type -AssemblyName System.Runtime.WindowsRuntime; "
            "[Windows.Media.Ocr.OcrEngine, Windows.Foundation, "
            "ContentType = WindowsRuntime] | Out-Null; "
            "[Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | "
            "ForEach-Object { \"$($_.LanguageTag)|$($_.DisplayName)\" }"
        )
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            creationflags=creationflags,
        )
        if proc.returncode == 0:
            for line in proc.stdout.splitlines():
                if "|" not in line:
                    continue
                tag, disp = line.split("|", 1)
                tag = tag.strip()
                disp = disp.strip() or tag
                if tag and tag not in seen:
                    seen.add(tag)
                    langs.append((tag, f"{disp} ({tag})"))
    except Exception:
        pass

    if find_tesseract_binary() is not None and "tur+eng" not in seen:
        langs.append(("tur+eng", "Tesseract (Türkçe + İngilizce)"))

    _OCR_LANGUAGES_CACHE = list(langs)
    return langs


_WINRT_BATCH_CHUNK = 15
_SAFE_OCR_LANG_RE = re.compile(r"^[A-Za-z0-9_+-]{1,32}$")


def sanitize_ocr_language(language: str | None) -> str:
    """Validate OCR language tag against strict allowlist to prevent shell/arg injection."""
    cand = (language or "auto").strip()
    if not cand or not _SAFE_OCR_LANG_RE.fullmatch(cand):
        return "auto"
    return cand


def run_windows_ocr_batch(
    image_paths: list[Path],
    language: str = "auto",
    cancel_event: threading.Event | None = None,
) -> list[OcrPageResult]:
    """Execute Windows Media OCR in safe chunked batches via temp JSON path list."""
    if not image_paths:
        return []

    safe_lang = sanitize_ocr_language(language)
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    results: list[OcrPageResult] = []
    errors: list[str] = []

    with safe_temp_dir(prefix="altconvert_winrt_") as batch_dir:
        for chunk_idx in range(0, len(image_paths), _WINRT_BATCH_CHUNK):
            if cancel_event is not None and cancel_event.is_set():
                raise ConversionError("OCR işlemi iptal edildi.")

            chunk = image_paths[chunk_idx : chunk_idx + _WINRT_BATCH_CHUNK]
            paths_file = batch_dir / f"paths_{chunk_idx}.json"
            paths_file.write_text(
                json.dumps([str(p.resolve()) for p in chunk], ensure_ascii=False),
                encoding="utf-8",
            )
            sub_env = os.environ.copy()
            sub_env["ALTCONVERT_OCR_LANG"] = safe_lang
            sub_env["ALTCONVERT_OCR_PATHS"] = str(paths_file.resolve())
            command = (
                "$TargetLang = $env:ALTCONVERT_OCR_LANG; "
                "$PathsFile = $env:ALTCONVERT_OCR_PATHS; "
                "$Paths = @(); "
                f"{WINDOWS_OCR_POWERSHELL_SCRIPT}"
            )
            cmd = [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                command,
            ]

            if cancel_event is not None:
                res = run_cancellable_process(
                    cmd, timeout=120.0, cancel_event=cancel_event, env=sub_env
                )
                if res.cancelled:
                    raise ConversionError("OCR işlemi iptal edildi.")
                if res.timed_out:
                    raise RuntimeError("Windows Media OCR zaman aşımına uğradı (120 sn).")
                rc, stdout_str, stderr_str = res.returncode, res.stdout, res.stderr
            else:
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=creationflags,
                    env=sub_env,
                    timeout=120,
                )
                rc, stdout_str, stderr_str = proc.returncode, proc.stdout, proc.stderr

            if rc != 0:
                raise RuntimeError(f"Windows Media OCR süreci başarısız: {stderr_str.strip()}")

            raw_output = stdout_str.strip()
            if not raw_output:
                raise RuntimeError("Windows Media OCR boş çıktı döndürdü.")

            data = json.loads(raw_output)
            if isinstance(data, dict) and "error" in data:
                raise RuntimeError(f"Windows Media OCR hatası: {data['error']}")

            items = [data] if isinstance(data, dict) else data
            for item in items:
                if not item.get("success", False):
                    if item.get("error"):
                        errors.append(str(item["error"]))
                    results.append(OcrPageResult(text="", lines=[]))
                    continue

                lines: list[OcrLine] = []
                for l_data in item.get("lines", []):
                    words = [
                        OcrWord(
                            text=str(w.get("text", "")),
                            x=float(w.get("x", 0.0)),
                            y=float(w.get("y", 0.0)),
                            width=float(w.get("w", 0.0)),
                            height=float(w.get("h", 0.0)),
                        )
                        for w in l_data.get("words", [])
                    ]
                    lines.append(OcrLine(text=str(l_data.get("text", "")), words=words))

                joined_lines = "\n".join(ln.text for ln in lines if ln.text)
                full_text = (joined_lines or str(item.get("text", ""))).strip()
                results.append(OcrPageResult(text=full_text, lines=lines))

    if errors and len(errors) == len(image_paths):
        raise RuntimeError(f"Windows Media OCR tüm sayfalarda başarısız oldu: {errors[0]}")
    return results


def _resolve_tesseract_lang(language: str) -> str:
    low = (language or "auto").strip().lower()
    if not low or low == "auto":
        return "tur+eng"
    prefix = low.replace("_", "-").split("-", 1)[0]
    return _TESS_LANG_MAP.get(prefix, "tur+eng")


def run_tesseract_ocr_single(
    image_path: Path,
    language: str = "auto",
    cancel_event: threading.Event | None = None,
) -> OcrPageResult:
    """Execute single-pass Tesseract CLI with TSV output, timeout, and language fallback."""
    tesseract_cmd = find_tesseract_binary()
    if not tesseract_cmd:
        raise RuntimeError("Tesseract çalıştırılabilir dosyası bulunamadı.")

    tess_lang = _resolve_tesseract_lang(language)
    langs_to_try = [tess_lang] + (["eng"] if tess_lang != "eng" else [])

    tsv_stdout = ""
    last_err = ""
    succeeded = False
    for lang_arg in langs_to_try:
        res = run_cancellable_process(
            [tesseract_cmd, str(image_path), "stdout", "tsv", "-l", lang_arg],
            timeout=120.0,
            cancel_event=cancel_event,
        )
        if res.cancelled:
            raise ConversionError("OCR işlemi iptal edildi.")
        if res.timed_out:
            raise RuntimeError("Tesseract OCR zaman aşımına uğradı (120 sn).")
        if res.returncode == 0:
            tsv_stdout = res.stdout
            succeeded = True
            break
        last_err = res.stderr.strip()

    if not succeeded:
        raise RuntimeError(f"Tesseract OCR başarısız: {last_err or 'bilinmeyen hata'}")

    words_by_line: dict[tuple[int, int, int], list[OcrWord]] = {}
    lines_text: dict[tuple[int, int, int], list[str]] = {}

    rows = tsv_stdout.splitlines()
    for row in rows[1:]:
        cols = row.split("\t")
        if len(cols) >= 12 and cols[0] == "5":  # Level 5 = word
            try:
                conf = float(cols[10])
            except ValueError:
                conf = 0.0
            word_txt = cols[11].strip()
            if word_txt and conf > 0:
                line_key = (int(cols[2]), int(cols[3]), int(cols[4]))
                word = OcrWord(
                    text=word_txt,
                    x=float(cols[6]),
                    y=float(cols[7]),
                    width=float(cols[8]),
                    height=float(cols[9]),
                )
                words_by_line.setdefault(line_key, []).append(word)
                lines_text.setdefault(line_key, []).append(word_txt)

    lines: list[OcrLine] = []
    for key, line_words in words_by_line.items():
        line_str = " ".join(lines_text[key])
        lines.append(OcrLine(text=line_str, words=line_words))

    full_text = "\n".join(ln.text for ln in lines if ln.text).strip()
    return OcrPageResult(text=full_text, lines=lines)


class OcrEngine(BaseEngine):
    """OCR Engine supporting Windows Media OCR and Tesseract."""

    id = "ocr"
    display_name = "OCR (Optik Karakter Tanıma)"
    installable = True

    MAX_OCR_DIM: ClassVar[int] = MAX_OCR_DIM

    IMAGE_INPUTS: ClassVar[set[str]] = {
        "png",
        "jpg",
        "jpeg",
        "webp",
        "bmp",
        "tiff",
        "heic",
        "avif",
        "gif",
        "jfif",
    }

    _availability_cache: ClassVar[bool | None] = None

    def __init__(
        self,
        language: str = "auto",
        enhance_contrast: bool = False,
        *,
        provider: str = "auto",
        preprocess_mode: str = "auto",
        ollama_base_url: str = DEFAULT_OLLAMA_URL,
        ollama_vision_model: str = DEFAULT_OLLAMA_VISION_MODEL,
    ) -> None:
        self.language = language or "auto"
        self.enhance_contrast = bool(enhance_contrast)
        self.provider = provider if provider in VALID_OCR_PROVIDERS else "auto"
        self.preprocess_mode = preprocess_mode or "auto"
        self.ollama_base_url = ollama_base_url or DEFAULT_OLLAMA_URL
        self.ollama_vision_model = ollama_vision_model or DEFAULT_OLLAMA_VISION_MODEL
        self._active_region_crop = False
        self._last_normalize_pad: tuple[int, int] = (0, 0)
        self._last_probe_timed_out = False

    def _check_winrt_ocr(self) -> bool:
        """Probe Windows Media OCR availability."""
        self._last_probe_timed_out = False
        try:
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            check_cmd = (
                "Add-Type -AssemblyName System.Runtime.WindowsRuntime; "
                "[Windows.Media.Ocr.OcrEngine, Windows.Foundation, "
                "ContentType = WindowsRuntime] | Out-Null; "
                "[Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages.Count"
            )
            probe = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-NonInteractive",
                    "-Command",
                    check_cmd,
                ],
                capture_output=True,
                text=True,
                timeout=15,
                creationflags=creationflags,
            )
            return probe.returncode == 0 and int(probe.stdout.strip()) > 0
        except subprocess.TimeoutExpired:
            self._last_probe_timed_out = True
            return False
        except Exception:
            return False

    def _check_tesseract(self) -> bool:
        """Probe Tesseract OCR availability."""
        return find_tesseract_binary() is not None

    def _check_ollama_ocr(self) -> bool:
        """Probe whether local Ollama daemon has a usable vision model."""
        try:
            return self._available_ollama_vision_model() is not None
        except Exception:
            return False

    @classmethod
    def reset_availability_cache(cls) -> None:
        """Clear cached availability probe so newly installed engines are detected."""
        cls._availability_cache = None

    def with_config(
        self,
        *,
        language: str | None = None,
        enhance_contrast: bool | None = None,
        provider: str | None = None,
        preprocess_mode: str | None = None,
        ollama_base_url: str | None = None,
        ollama_vision_model: str | None = None,
        region_crop: bool | None = None,
    ) -> OcrEngine:
        """Return an isolated OcrEngine copy with per-request settings (thread-safe)."""
        clone = type(self)(
            language=self.language if language is None else language,
            enhance_contrast=(
                self.enhance_contrast if enhance_contrast is None else bool(enhance_contrast)
            ),
            provider=(
                provider
                if provider is not None and provider in VALID_OCR_PROVIDERS
                else self.provider
            ),
            preprocess_mode=self.preprocess_mode if preprocess_mode is None else preprocess_mode,
            ollama_base_url=self.ollama_base_url if ollama_base_url is None else ollama_base_url,
            ollama_vision_model=(
                self.ollama_vision_model if ollama_vision_model is None else ollama_vision_model
            ),
        )
        clone._active_region_crop = (
            self._active_region_crop if region_crop is None else bool(region_crop)
        )
        # Preserve any instance-level test hooks monkeypatched onto this engine.
        for hook_name in ("_recognize_words", "_recognize_words_from_image"):
            if hook_name in self.__dict__:
                clone.__dict__[hook_name] = self.__dict__[hook_name]
        return clone

    def is_available(self) -> bool:
        """Return True if configured offline OCR backend (WinRT, Tesseract, or Ollama) is ready."""
        if self.provider == "ollama_vision":
            return self._check_ollama_ocr()

        if self._availability_cache is not None:
            return self._availability_cache

        ready = self._check_winrt_ocr() or self._check_tesseract()
        if not ready and self.provider == "auto":
            ready = self._check_ollama_ocr()
        if ready or not self._last_probe_timed_out:
            OcrEngine._availability_cache = ready
        return ready

    def supported_conversions(self) -> set[tuple[str, str]]:
        """Return all supported input/output format pairs."""
        pairs: set[tuple[str, str]] = set()
        for img in self.IMAGE_INPUTS:
            pairs.add((img, "txt"))
            pairs.add((img, "pdf"))
        pairs.add(("pdf", "txt"))
        pairs.add(("pdf", "pdf"))
        return pairs

    def convert(self, src: Path, dst: Path) -> None:
        """Synchronous convert."""
        self.convert_cancellable(src, dst, cancel_event=None)

    def convert_cancellable(
        self,
        src: Path,
        dst: Path,
        cancel_event: threading.Event | None = None,
        progress_callback: Callable[[int], None] | None = None,
    ) -> None:
        """Convert with cancellation and progress reporting."""
        if not src.exists():
            raise ConversionError(f"Kaynak dosya bulunamadı: {src}")

        if cancel_event is not None and cancel_event.is_set():
            raise ConversionError("OCR işlemi iptal edildi.")

        src_ext = src.suffix.lower().lstrip(".")
        dst_ext = dst.suffix.lower().lstrip(".")

        try:
            if src_ext in self.IMAGE_INPUTS and dst_ext == "txt":
                self._convert_image_to_txt(src, dst, cancel_event)
            elif src_ext in self.IMAGE_INPUTS and dst_ext == "pdf":
                self._convert_image_to_searchable_pdf(src, dst, cancel_event)
            elif src_ext == "pdf" and dst_ext == "txt":
                self._convert_pdf_to_txt(src, dst, cancel_event, progress_callback)
            elif src_ext == "pdf" and dst_ext == "pdf":
                self._convert_pdf_to_searchable_pdf(src, dst, cancel_event, progress_callback)
            else:
                raise ConversionError(f"Desteklenmeyen OCR dönüşümü: {src_ext} -> {dst_ext}")
        except ConversionError:
            if dst.resolve() != src.resolve():
                dst.unlink(missing_ok=True)
            raise
        except Exception as exc:
            if dst.resolve() != src.resolve():
                dst.unlink(missing_ok=True)
            raise ConversionError(f"OCR dönüşüm hatası ({src.name}): {exc}") from exc

    def extract_text(
        self,
        src: Path,
        cancel_event: threading.Event | None = None,
        *,
        language: str | None = None,
        enhance_contrast: bool | None = None,
        provider: str | None = None,
        preprocess_mode: str | None = None,
        ollama_base_url: str | None = None,
        ollama_vision_model: str | None = None,
        region_crop: bool = False,
    ) -> str:
        """Extract text directly to string without mutating shared engine state."""
        runner = self.with_config(
            language=language,
            enhance_contrast=enhance_contrast,
            provider=provider,
            preprocess_mode=preprocess_mode,
            ollama_base_url=ollama_base_url,
            ollama_vision_model=ollama_vision_model,
            region_crop=region_crop,
        )
        with safe_temp_dir(prefix="altconvert_txt_") as tmp_dir:
            tmp_path = tmp_dir / "ocr_out.txt"
            runner.convert_cancellable(src, tmp_path, cancel_event=cancel_event)
            return tmp_path.read_text(encoding="utf-8")

    def extract_text_from_image(
        self,
        pil_image: Image.Image,
        cancel_event: threading.Event | None = None,
        *,
        language: str | None = None,
        enhance_contrast: bool | None = None,
        provider: str | None = None,
        preprocess_mode: str | None = None,
        ollama_base_url: str | None = None,
        ollama_vision_model: str | None = None,
        region_crop: bool = False,
    ) -> str:
        """Run OCR directly on an in-memory PIL image (clipboard / screen snip / canvas crop)."""
        with safe_temp_dir(prefix="altconvert_mem_ocr_") as tmp_dir:
            tmp_img = tmp_dir / "capture.png"
            pil_image.save(tmp_img, format="PNG")
            return self.extract_text(
                tmp_img,
                cancel_event=cancel_event,
                language=language,
                enhance_contrast=enhance_contrast,
                provider=provider,
                preprocess_mode=preprocess_mode,
                ollama_base_url=ollama_base_url,
                ollama_vision_model=ollama_vision_model,
                region_crop=region_crop,
            )

    def build_preprocessed_preview(
        self, pil_image: Image.Image, *, region_crop: bool = False
    ) -> Image.Image:
        """Return preprocessed PIL image matching current settings for UI inspection."""
        provider_hint = self._effective_provider_for_preprocessing()
        processed, _, _, _, _ = apply_preprocessing_pil(
            pil_image,
            mode=self.preprocess_mode,
            provider=provider_hint,
            enhance_contrast=self.enhance_contrast,
            region_crop=region_crop,
        )
        return processed

    def make_searchable_pdf(
        self,
        src: Path,
        dst: Path,
        cancel_event: threading.Event | None = None,
        progress_callback: Callable[[int], None] | None = None,
    ) -> None:
        """Generate searchable PDF from image or existing PDF."""
        self.convert_cancellable(
            src, dst, cancel_event=cancel_event, progress_callback=progress_callback
        )

    # --- Test Hooks & Internal Dispatch ---

    def _recognize_words(self, image_path: Path) -> list[OcrWord] | None:
        """Hook for test suites to inject mock word recognitions."""
        return None

    def _recognize_words_from_image(self, page_pix: object) -> list[OcrWord] | None:
        """Hook for test suites to inject mock word recognitions from pixmaps."""
        return None

    def _available_ollama_vision_model(self) -> str | None:
        models = list_ollama_models(base_url=self.ollama_base_url)
        return pick_best_ollama_vision_model(models, preferred=self.ollama_vision_model)

    def _effective_provider_for_preprocessing(self) -> str:
        if self.provider == "winrt":
            return "winrt"
        if self.provider == "ollama_vision":
            return "ollama_vision"
        if self._active_region_crop and self._available_ollama_vision_model() is not None:
            return "ollama_vision"
        if self.preprocess_mode == "handwriting_vlm":
            return "ollama_vision"
        if self.preprocess_mode in ("handwriting_classic", "document"):
            if self._available_ollama_vision_model() is not None:
                return "ollama_vision"
        return "winrt"

    def _run_ollama_ocr_batch(
        self,
        image_paths: list[Path],
        cancel_event: threading.Event | None = None,
    ) -> list[OcrPageResult]:
        chosen_model = self._available_ollama_vision_model()
        if not chosen_model:
            raise ConversionError(
                f"Yerel Ollama servisinde görsel OCR modeli bulunamadı "
                f"(beklenen: '{self.ollama_vision_model}'). "
                "Ollama'nın açık olduğundan emin olun veya OCR sekmesinden modeli indirin."
            )

        results: list[OcrPageResult] = []
        for p in image_paths:
            if cancel_event is not None and cancel_event.is_set():
                raise ConversionError("OCR işlemi iptal edildi.")

            blocks: list[Image.Image] = []
            if not self._active_region_crop:
                blocks = split_two_column_page_pil(load_rgb_with_exif(p))

            if len(blocks) > 1:
                block_texts: list[str] = []
                with safe_temp_dir(prefix="altconvert_vlm_blk_") as blk_root:
                    for idx, blk_img in enumerate(blocks):
                        if cancel_event is not None and cancel_event.is_set():
                            raise ConversionError("OCR işlemi iptal edildi.")
                        blk_ready = upscale_vlm_block_pil(blk_img, target_max_dim=1750)
                        blk_path = blk_root / f"block_{idx}.png"
                        blk_ready.save(blk_path, format="PNG")
                        part_raw = run_ollama_vision_ocr(
                            blk_path,
                            model=chosen_model,
                            language=self.language,
                            base_url=self.ollama_base_url,
                            cancel_event=cancel_event,
                        )
                        part_clean = clean_ocr_text(part_raw, language=self.language)
                        if part_clean.strip():
                            block_texts.append(part_clean.strip())
                cleaned = clean_ocr_text("\n\n".join(block_texts), language=self.language)
            else:
                raw_txt = run_ollama_vision_ocr(
                    p,
                    model=chosen_model,
                    language=self.language,
                    base_url=self.ollama_base_url,
                    cancel_event=cancel_event,
                )
                cleaned = clean_ocr_text(raw_txt, language=self.language)

            lines = [OcrLine(text=ln) for ln in cleaned.splitlines() if ln.strip()]
            results.append(OcrPageResult(text=cleaned, lines=lines))
        return results

    def _get_ocr_results(
        self,
        image_paths: list[Path],
        *,
        cancel_event: threading.Event | None = None,
        provider_override: str | None = None,
    ) -> list[OcrPageResult]:
        """Try mock hooks, then configured offline OCR provider chain."""
        # 1. Check if mock hook is provided
        mock_results: list[OcrPageResult] = []
        for p in image_paths:
            words = self._recognize_words(p)
            if words is not None:
                text = " ".join(w.text for w in words)
                mock_results.append(
                    OcrPageResult(text=text, lines=[OcrLine(text=text, words=words)])
                )
            else:
                pix_words = self._recognize_words_from_image(p)
                if pix_words is not None:
                    text = " ".join(w.text for w in pix_words)
                    mock_results.append(
                        OcrPageResult(text=text, lines=[OcrLine(text=text, words=pix_words)])
                    )
        if len(mock_results) == len(image_paths) and mock_results:
            return mock_results

        provider = provider_override or self.provider
        if provider == "auto" and (
            self._active_region_crop
            or self.preprocess_mode in ("handwriting_vlm", "handwriting_classic")
        ):
            if self._available_ollama_vision_model() is not None:
                provider = "ollama_vision"

        if provider == "ollama_vision":
            return self._run_ollama_ocr_batch(image_paths, cancel_event=cancel_event)

        # 2. Windows Media OCR (+ Tesseract fallback)
        try:
            results = run_windows_ocr_batch(
                image_paths, language=self.language, cancel_event=cancel_event
            )
            return [
                OcrPageResult(
                    text=clean_ocr_text(res.text, language=self.language),
                    lines=res.lines,
                    image_width=res.image_width,
                    image_height=res.image_height,
                )
                for res in results
            ]
        except ConversionError:
            raise
        except Exception as exc:
            if provider == "winrt":
                _log.warning("Windows Media OCR failed in explicit winrt mode: %s", exc)
                raise
            if self._check_tesseract():
                _log.warning("Windows Media OCR failed (%s); falling back to Tesseract", exc)
                return [
                    run_tesseract_ocr_single(
                        p, language=self.language, cancel_event=cancel_event
                    )
                    for p in image_paths
                ]
            raise

    def _maybe_escalate_page_to_vlm(
        self,
        raw_src: Path,
        current_res: OcrPageResult,
        *,
        src_ext: str,
        orig_w: int,
        orig_h: int,
        tmp_path: Path,
        cancel_event: threading.Event | None,
        tag: str = "page",
        ollama_probe_cache: list[str | None] | None = None,
    ) -> OcrPageResult:
        """Escalate garbled/handwritten WinRT page output to local Ollama Vision."""
        if (
            self.provider != "auto"
            or self.preprocess_mode != "auto"
            or not self._should_escalate_to_vlm(
                current_res.text, src_ext=src_ext, orig_w=orig_w, orig_h=orig_h
            )
        ):
            return current_res

        if ollama_probe_cache is not None:
            if not ollama_probe_cache:
                ollama_probe_cache.append(self._available_ollama_vision_model())
            if ollama_probe_cache[0] is None:
                return current_res
        elif self._available_ollama_vision_model() is None:
            return current_res

        vlm_pre = preprocess_image_file(
            raw_src,
            tmp_path / f"normalized_vlm_{tag}.png",
            mode="handwriting_vlm",
            provider="ollama_vision",
            enhance_contrast=self.enhance_contrast,
            max_dim=VLM_DEFAULT_MAX_DIM,
            region_crop=self._active_region_crop,
        )
        try:
            vlm_res = self._run_ollama_ocr_batch(
                [vlm_pre.output_path], cancel_event=cancel_event
            )
            if vlm_res and vlm_res[0].text.strip():
                return vlm_res[0]
        except ConversionError as exc:
            if cancel_event is not None and cancel_event.is_set():
                raise
            _log.warning("Ollama VLM escalation skipped (%s): %s", tag, exc)
        except Exception as exc:
            _log.warning("Ollama VLM escalation failed (%s): %s", tag, exc)
        return current_res

    def _render_and_preprocess_pdf_pages(
        self,
        doc: pymupdf.Document,
        tmp_path: Path,
        *,
        cancel_event: threading.Event | None,
        allow_deskew: bool = True,
    ) -> tuple[list[Path], list[Path], list[tuple[int, int]]]:
        """Render PDF pages cleanly and apply provider-appropriate OpenCV preprocessing."""
        provider_hint = self._effective_provider_for_preprocessing()
        max_dim = VLM_DEFAULT_MAX_DIM if provider_hint == "ollama_vision" else MAX_OCR_DIM
        raw_paths: list[Path] = []
        proc_paths: list[Path] = []
        proc_sizes: list[tuple[int, int]] = []

        for i in range(len(doc)):
            if cancel_event is not None and cancel_event.is_set():
                raise ConversionError("OCR işlemi iptal edildi.")
            pix = doc[i].get_pixmap(dpi=200)
            raw_file = tmp_path / f"raw_page_{i}.png"
            pix.save(str(raw_file))
            raw_paths.append(raw_file)

            proc_file = tmp_path / f"proc_page_{i}.png"
            out = preprocess_image_file(
                raw_file,
                proc_file,
                mode=self.preprocess_mode,
                provider=provider_hint,
                enhance_contrast=self.enhance_contrast,
                max_dim=max_dim,
                allow_deskew=allow_deskew,
            )
            proc_paths.append(out.output_path)
            with Image.open(out.output_path) as proc_img:
                proc_sizes.append(proc_img.size)

        return raw_paths, proc_paths, proc_sizes

    def _convert_image_to_txt(
        self, src: Path, dst: Path, cancel_event: threading.Event | None
    ) -> None:
        with safe_temp_dir(prefix="altconvert_ocr_") as tmp_path:
            norm_path, orig_w, orig_h, _ = self._normalize_image(src, tmp_path)
            if cancel_event is not None and cancel_event.is_set():
                dst.unlink(missing_ok=True)
                raise ConversionError("OCR işlemi iptal edildi.")

            results = self._get_ocr_results([norm_path], cancel_event=cancel_event)
            if cancel_event is not None and cancel_event.is_set():
                dst.unlink(missing_ok=True)
                raise ConversionError("OCR işlemi iptal edildi.")

            res = results[0] if results else OcrPageResult(text="")
            src_ext = src.suffix.lower().lstrip(".")
            res = self._maybe_escalate_page_to_vlm(
                src,
                res,
                src_ext=src_ext,
                orig_w=orig_w,
                orig_h=orig_h,
                tmp_path=tmp_path,
                cancel_event=cancel_event,
                tag="img",
            )

            if cancel_event is not None and cancel_event.is_set():
                dst.unlink(missing_ok=True)
                raise ConversionError("OCR işlemi iptal edildi.")

            dst.write_text(clean_ocr_text(res.text, language=self.language), encoding="utf-8")

    @staticmethod
    def _should_escalate_to_vlm(
        text: str, *, src_ext: str, orig_w: int, orig_h: int
    ) -> bool:
        """Detect camera photos or garbled/weak WinRT output suitable for offline VLM retry."""
        if min(orig_w, orig_h) < 32:
            return False
        if src_ext in {"jpg", "jpeg", "heic", "jfif"} and max(orig_w, orig_h) >= 900:
            return True
        alnum_count = sum(1 for ch in text if ch.isalnum())
        if alnum_count < 6 and (orig_w * orig_h) >= 20000:
            return True
        tokens = text.split()
        if not tokens:
            return (orig_w * orig_h) >= 20000
        # Detect WinRT misreads like lowercase followed by 2+ uppercase inside a word ("ÇağUU"),
        # without false-triggering on normal CamelCase names ("AltConvert", "Page1Text").
        for tok in tokens:
            if re.search(r"[a-zçğıöşü][A-ZÇĞIİÖŞÜ]{2,}", tok):
                return True
        if len(tokens) >= 4:
            single_char = sum(1 for t in tokens if len(t) == 1)
            if single_char / len(tokens) > 0.4:
                return True
        return False

    def _convert_image_to_searchable_pdf(
        self, src: Path, dst: Path, cancel_event: threading.Event | None
    ) -> None:
        with safe_temp_dir(prefix="altconvert_ocr_") as tmp_path:
            # Keep original upright color image for visual PDF quality and disable deskew so
            # OCR word coordinates align 1:1 with the embedded image.
            orig_rgb = load_rgb_with_exif(src)
            embed_path = tmp_path / "original_embed.png"
            orig_rgb.save(embed_path, format="PNG")

            self._last_normalize_pad = (0, 0)
            norm_path, orig_w, orig_h, scale_factor = self._normalize_image(
                src, tmp_path, allow_deskew=False
            )
            pad_x, pad_y = self._last_normalize_pad
            if cancel_event is not None and cancel_event.is_set():
                dst.unlink(missing_ok=True)
                raise ConversionError("OCR işlemi iptal edildi.")

            results = self._get_ocr_results([norm_path], cancel_event=cancel_event)
            if cancel_event is not None and cancel_event.is_set():
                dst.unlink(missing_ok=True)
                raise ConversionError("OCR işlemi iptal edildi.")

            ocr_res = results[0] if results else OcrPageResult(text="", lines=[])
            src_ext = src.suffix.lower().lstrip(".")
            ocr_res = self._maybe_escalate_page_to_vlm(
                src,
                ocr_res,
                src_ext=src_ext,
                orig_w=orig_w,
                orig_h=orig_h,
                tmp_path=tmp_path,
                cancel_event=cancel_event,
                tag="spdf",
            )

            # Cap huge camera resolutions to standard A4 long-edge (842 pt) while scaling bboxes
            max_side = max(orig_w, orig_h, 1)
            pdf_scale = min(1.0, 842.0 / max_side) if max_side > 842 else 1.0
            page_w = orig_w * pdf_scale
            page_h = orig_h * pdf_scale

            doc = pymupdf.open()
            try:
                page = doc.new_page(width=page_w, height=page_h)
                page.insert_image(page.rect, filename=str(embed_path))

                font_path = self._resolve_unicode_font()
                fontname = "ocr_font"
                if font_path:
                    page.insert_font(fontname=fontname, fontfile=font_path)
                else:
                    fontname = "helv"

                if ocr_res.all_words:
                    for word in ocr_res.all_words:
                        if cancel_event is not None and cancel_event.is_set():
                            raise ConversionError("OCR işlemi iptal edildi.")
                        wx = max(0.0, (word.x / scale_factor) - pad_x) * pdf_scale
                        wy = max(0.0, (word.y / scale_factor) - pad_y) * pdf_scale
                        wh = (word.height / scale_factor) * pdf_scale
                        fontsize = max(wh * 0.82, 6.0)
                        point = pymupdf.Point(wx, wy + wh * 0.82)
                        page.insert_text(
                            point,
                            word.text,
                            fontname=fontname,
                            fontsize=fontsize,
                            render_mode=3,
                        )
                elif ocr_res.text.strip():
                    self._insert_fallback_page_lines(
                        page,
                        clean_ocr_text(ocr_res.text, language=self.language),
                        fontname,
                        cancel_event=cancel_event,
                    )

                if cancel_event is not None and cancel_event.is_set():
                    raise ConversionError("OCR işlemi iptal edildi.")

                doc.save(str(dst), deflate=True, clean=True)
            finally:
                doc.close()

            if cancel_event is not None and cancel_event.is_set():
                dst.unlink(missing_ok=True)
                raise ConversionError("OCR işlemi iptal edildi.")

    def _convert_pdf_to_txt(
        self,
        src: Path,
        dst: Path,
        cancel_event: threading.Event | None,
        progress_callback: Callable[[int], None] | None,
    ) -> None:
        doc = pymupdf.open(src)
        try:
            if getattr(doc, "needs_pass", False):
                raise ConversionError(f"Şifreli PDF dosyasında OCR yapılamıyor: {src.name}")
            total_pages = len(doc)
            if total_pages == 0:
                raise ConversionError("PDF içinde sayfa bulunamadı.")

            pages_text: list[str] = []
            ollama_probe_cache: list[str | None] = []
            with safe_temp_dir(prefix="altconvert_ocr_") as tmp_path:
                raw_paths, proc_paths, proc_sizes = self._render_and_preprocess_pdf_pages(
                    doc, tmp_path, cancel_event=cancel_event
                )

                results = self._get_ocr_results(proc_paths, cancel_event=cancel_event)
                if cancel_event is not None and cancel_event.is_set():
                    raise ConversionError("OCR işlemi iptal edildi.")

                for idx, res in enumerate(results):
                    if cancel_event is not None and cancel_event.is_set():
                        raise ConversionError("OCR işlemi iptal edildi.")
                    pw, ph = proc_sizes[idx]
                    escalated = self._maybe_escalate_page_to_vlm(
                        raw_paths[idx],
                        res,
                        src_ext="pdf",
                        orig_w=pw,
                        orig_h=ph,
                        tmp_path=tmp_path,
                        cancel_event=cancel_event,
                        tag=f"p{idx}",
                        ollama_probe_cache=ollama_probe_cache,
                    )
                    pages_text.append(clean_ocr_text(escalated.text, language=self.language))
                    if progress_callback:
                        progress_callback(int(((idx + 1) / total_pages) * 100))
                    if cancel_event is not None and cancel_event.is_set():
                        raise ConversionError("OCR işlemi iptal edildi.")

            if cancel_event is not None and cancel_event.is_set():
                raise ConversionError("OCR işlemi iptal edildi.")

            if not any(page.strip() for page in pages_text):
                raise ConversionError("OCR, PDF içinde okunabilir metin bulamadı.")
            dst.write_text("\n\n".join(pages_text), encoding="utf-8")
        finally:
            doc.close()

        if cancel_event is not None and cancel_event.is_set():
            dst.unlink(missing_ok=True)
            raise ConversionError("OCR işlemi iptal edildi.")

    def _convert_pdf_to_searchable_pdf(
        self,
        src: Path,
        dst: Path,
        cancel_event: threading.Event | None,
        progress_callback: Callable[[int], None] | None,
    ) -> None:
        doc = pymupdf.open(src)
        try:
            if getattr(doc, "needs_pass", False):
                raise ConversionError(f"Şifreli PDF dosyasında OCR yapılamıyor: {src.name}")
            total_pages = len(doc)
            if total_pages == 0:
                if src.resolve() != dst.resolve():
                    shutil.copyfile(src, dst)
                return

            font_path = self._resolve_unicode_font()
            ollama_probe_cache: list[str | None] = []

            with safe_temp_dir(prefix="altconvert_ocr_") as tmp_path:
                raw_paths, proc_paths, proc_sizes = self._render_and_preprocess_pdf_pages(
                    doc, tmp_path, cancel_event=cancel_event, allow_deskew=False
                )

                results = self._get_ocr_results(proc_paths, cancel_event=cancel_event)
                if cancel_event is not None and cancel_event.is_set():
                    raise ConversionError("OCR işlemi iptal edildi.")

                for i in range(total_pages):
                    if cancel_event is not None and cancel_event.is_set():
                        raise ConversionError("OCR işlemi iptal edildi.")
                    page = doc[i]
                    pw, ph = proc_sizes[i]
                    res = self._maybe_escalate_page_to_vlm(
                        raw_paths[i],
                        results[i],
                        src_ext="pdf",
                        orig_w=pw,
                        orig_h=ph,
                        tmp_path=tmp_path,
                        cancel_event=cancel_event,
                        tag=f"sp{i}",
                        ollama_probe_cache=ollama_probe_cache,
                    )
                    scale_x = pw / page.rect.width
                    scale_y = ph / page.rect.height

                    fontname = "ocr_font"
                    if font_path:
                        page.insert_font(fontname=fontname, fontfile=font_path)
                    else:
                        fontname = "helv"

                    if res.all_words:
                        for word in res.all_words:
                            if cancel_event is not None and cancel_event.is_set():
                                raise ConversionError("OCR işlemi iptal edildi.")
                            x_pt = word.x / scale_x
                            y_pt = (word.y + word.height * 0.82) / scale_y
                            fontsize = max((word.height * 0.82) / scale_y, 6.0)
                            page.insert_text(
                                pymupdf.Point(x_pt, y_pt),
                                word.text,
                                fontname=fontname,
                                fontsize=fontsize,
                                render_mode=3,
                            )
                    elif res.text.strip():
                        self._insert_fallback_page_lines(
                            page,
                            clean_ocr_text(res.text, language=self.language),
                            fontname,
                            cancel_event=cancel_event,
                        )

                    if progress_callback:
                        progress_callback(int(((i + 1) / total_pages) * 100))
                    if cancel_event is not None and cancel_event.is_set():
                        raise ConversionError("OCR işlemi iptal edildi.")

            if cancel_event is not None and cancel_event.is_set():
                raise ConversionError("OCR işlemi iptal edildi.")

            doc.save(str(dst), deflate=True, clean=True)
        finally:
            doc.close()

        if cancel_event is not None and cancel_event.is_set():
            dst.unlink(missing_ok=True)
            raise ConversionError("OCR işlemi iptal edildi.")

    def _insert_fallback_page_lines(
        self,
        page: pymupdf.Page,
        text: str,
        fontname: str,
        *,
        cancel_event: threading.Event | None,
    ) -> None:
        """Overlay line-level invisible text for VLM providers that omit word coordinates."""
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        if not lines:
            return
        usable_h = max(40.0, page.rect.height * 0.88)
        step = usable_h / max(1, len(lines))
        fontsize = max(8.0, min(14.0, step * 0.72))
        top_y = page.rect.height * 0.06 + fontsize
        left_x = page.rect.width * 0.05
        for idx, line in enumerate(lines):
            if cancel_event is not None and cancel_event.is_set():
                raise ConversionError("OCR işlemi iptal edildi.")
            y_pos = min(page.rect.height - 8.0, top_y + idx * step)
            page.insert_text(
                pymupdf.Point(left_x, y_pos),
                line,
                fontname=fontname,
                fontsize=fontsize,
                render_mode=3,
            )

    def _normalize_image(
        self, src: Path, temp_dir: Path, *, allow_deskew: bool = True
    ) -> tuple[Path, int, int, float]:
        """Preprocess image using OpenCV profile tailored to current OCR provider."""
        provider_hint = self._effective_provider_for_preprocessing()
        norm_path = temp_dir / "normalized_ocr_input.png"
        out = preprocess_image_file(
            src,
            norm_path,
            mode=self.preprocess_mode,
            provider=provider_hint,
            enhance_contrast=self.enhance_contrast,
            region_crop=self._active_region_crop,
            allow_deskew=allow_deskew,
        )
        self._last_normalize_pad = (out.pad_x, out.pad_y)
        return out.output_path, out.orig_width, out.orig_height, out.scale_factor

    def _resolve_unicode_font(self) -> str | None:
        """Return system font path for full Turkish/Unicode character coverage."""
        windir = Path(os.environ.get("WINDIR", r"C:\Windows"))
        for font_name in ("arial.ttf", "segoeui.ttf", "calibri.ttf"):
            cand = windir / "Fonts" / font_name
            if cand.is_file():
                return str(cand)
        return None
