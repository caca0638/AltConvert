"""Web URL, .url Internet Shortcut, and HTML to PDF conversion engine via Edge/Chrome headless."""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import threading
from configparser import ConfigParser
from pathlib import Path
from urllib.parse import unquote, urlparse

from altconvert.engines import BaseEngine, ConversionError
from altconvert.engines._proc import run_cancellable_process, safe_temp_dir

_FORBIDDEN_SCHEMES = ("javascript:", "vbscript:", "data:", "file:", "about:", "chrome:", "edge:")
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9ÇĞIİÖŞÜçğıöşü._-]+")


def _lookup_windows_app_path(exe_name: str) -> str | None:
    try:
        import winreg

        subkey = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}"
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(hive, subkey) as key:
                    val, _ = winreg.QueryValueEx(key, "")
                    if val and os.path.isfile(str(val)):
                        return str(val)
            except OSError:
                continue
    except Exception:
        return None
    return None


def find_headless_browser() -> str | None:
    """Locate Microsoft Edge, Google Chrome, or Brave executable for headless PDF printing."""
    for cmd in ("msedge", "chrome", "brave"):
        found = shutil.which(cmd)
        if found:
            return found

    env = os.environ
    pf = env.get("ProgramFiles", r"C:\Program Files")
    pf86 = env.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    local = env.get("LocalAppData", "")

    candidates = [
        Path(pf86) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(pf) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(pf) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(pf86) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(pf) / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe",
    ]
    if local:
        candidates.append(Path(local) / "Google" / "Chrome" / "Application" / "chrome.exe")
        candidates.append(Path(local) / "Microsoft" / "Edge" / "Application" / "msedge.exe")

    for path in candidates:
        if path.is_file():
            return str(path)

    for exe in ("msedge.exe", "chrome.exe", "brave.exe"):
        reg_hit = _lookup_windows_app_path(exe)
        if reg_hit:
            return reg_hit

    return None


def is_web_url(raw: str) -> bool:
    """Return True if raw string represents a valid http/https URL or domain-like web link."""
    text = (raw or "").strip()
    if not text or _WINDOWS_DRIVE_RE.match(text):
        return False
    low = text.lower()
    if low.startswith(_FORBIDDEN_SCHEMES):
        return False
    if "://" in text and not low.startswith(("http://", "https://")):
        return False
    try:
        normalize_web_url(text)
        return True
    except ConversionError:
        return False


def normalize_web_url(raw: str) -> str:
    """Validate and normalize a web URL, prepending https:// if only domain/path was given."""
    text = (raw or "").strip()
    if not text:
        raise ConversionError("Geçerli bir internet adresi (URL) girilmedi.")
    low = text.lower()
    if low.startswith(_FORBIDDEN_SCHEMES) or _WINDOWS_DRIVE_RE.match(text):
        raise ConversionError(f"Desteklenmeyen veya güvensiz URL: {text}")
    if "://" in text and not low.startswith(("http://", "https://")):
        raise ConversionError(f"Yalnızca http:// ve https:// linkleri desteklenir: {text}")

    candidate = text if low.startswith(("http://", "https://")) else f"https://{text}"
    parsed = urlparse(candidate)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ConversionError(f"Geçersiz internet adresi: {text}")
    host = parsed.hostname or ""
    if not host or ("." not in host and host.lower() != "localhost"):
        raise ConversionError(f"Geçersiz alan adı: {text}")
    return candidate


def parse_url_inputs(raw_text: str) -> list[str]:
    """Extract ordered unique valid http/https URLs without splitting commas inside URLs."""
    tokens = re.split(r"(?:\s+|;\s*|,\s+|,(?=https?://))", (raw_text or "").strip())
    urls: list[str] = []
    seen: set[str] = set()
    for raw_tok in tokens:
        tok = raw_tok.strip().rstrip(",;")
        if not tok:
            continue
        norm = normalize_web_url(tok)
        if norm not in seen:
            seen.add(norm)
            urls.append(norm)
    return urls


def extract_url_from_shortcut(url_file: Path) -> str:
    """Read target URL from a Windows .url Internet Shortcut file."""
    try:
        content = url_file.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise ConversionError(f".url kısayolu okunamadı: {exc}") from exc

    parser = ConfigParser(interpolation=None)
    try:
        parser.read_string(content)
        if parser.has_option("InternetShortcut", "URL"):
            return normalize_web_url(parser.get("InternetShortcut", "URL"))
    except Exception:
        pass

    for line in content.splitlines():
        if line.strip().upper().startswith("URL="):
            return normalize_web_url(line.split("=", 1)[1])

    raise ConversionError(f".url dosyasında geçerli bir URL bulunamadı: {url_file.name}")


def suggest_filename_for_url(url: str, *, ext: str = "pdf") -> str:
    """Build a safe readable target filename from a web URL."""
    clean_ext = ext.lower().lstrip(".") or "pdf"
    parsed = urlparse(url)
    host = (parsed.hostname or "web_sayfasi").removeprefix("www.").replace(".", "_")
    raw_path = unquote(parsed.path or "").strip("/")
    tail = raw_path.split("/")[-1] if raw_path else ""
    if "." in tail:
        tail = tail.rsplit(".", 1)[0]
    raw_stem = f"{host}_{tail}" if tail else host
    clean_stem = _SAFE_FILENAME_RE.sub("_", raw_stem).strip("._-")[:80]
    if not clean_stem:
        clean_stem = "web_sayfasi"
    return f"{clean_stem}.{clean_ext}"


def suggest_pdf_filename_for_url(url: str) -> str:
    """Build a safe readable .pdf filename from a web URL."""
    return suggest_filename_for_url(url, ext="pdf")


class WebPdfEngine(BaseEngine):
    """Converts live web URLs, Windows .url shortcuts, and HTML files to PDF."""

    id = "web_pdf"
    display_name = "Web / URL (Tarayıcı PDF)"
    installable = False

    def is_available(self) -> bool:
        return find_headless_browser() is not None

    def supported_conversions(self) -> set[tuple[str, str]]:
        return {
            ("url", "pdf"),
            ("html", "pdf"),
            ("htm", "pdf"),
        }

    def convert(self, src: Path, dst: Path) -> None:
        self.convert_cancellable(src, dst, cancel_event=None)

    def convert_cancellable(
        self,
        src: Path,
        dst: Path,
        cancel_event: threading.Event | None = None,
    ) -> None:
        if not src.is_file():
            raise ConversionError(f"Kaynak dosya bulunamadı: {src}")
        ext = src.suffix.lower().lstrip(".")
        if ext == "url":
            target_url = extract_url_from_shortcut(src)
            self.convert_url_to_pdf(target_url, dst, cancel_event=cancel_event)
            return
        if ext in ("html", "htm"):
            uri = src.resolve().as_uri()
            self._print_uri_to_pdf(uri, dst, cancel_event=cancel_event)
            return
        raise ConversionError(f"Desteklenmeyen web kaynağı: {src.name}")

    def convert_url_to_pdf(
        self,
        url: str,
        dst: Path,
        *,
        cancel_event: threading.Event | None = None,
        no_header_footer: bool = True,
        timeout: float = 60.0,
    ) -> None:
        """Render a web URL via headless Edge/Chrome and save it as a PDF."""
        clean_url = normalize_web_url(url)
        self._print_uri_to_pdf(
            clean_url,
            dst,
            cancel_event=cancel_event,
            no_header_footer=no_header_footer,
            timeout=timeout,
        )

    def _print_uri_to_pdf(
        self,
        uri: str,
        dst: Path,
        *,
        cancel_event: threading.Event | None = None,
        no_header_footer: bool = True,
        timeout: float = 60.0,
    ) -> None:
        if cancel_event is not None and cancel_event.is_set():
            raise ConversionError("Web PDF işlemi iptal edildi.")

        browser = find_headless_browser()
        if not browser:
            raise ConversionError(
                "Web linkini PDF'e çevirmek için Microsoft Edge veya Google Chrome gereklidir."
            )

        dst.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".altconvert_webpdf_", dir=dst.parent) as tmp:
            tmp_pdf = Path(tmp) / "output.pdf"
            with safe_temp_dir(prefix="altconvert_webpdf_") as profile_dir:
                cmd = [
                    browser,
                    "--headless",
                    "--disable-gpu",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--disable-extensions",
                    "--run-all-compositor-stages-before-draw",
                    "--virtual-time-budget=8000",
                    f"--user-data-dir={profile_dir}",
                    f"--print-to-pdf={tmp_pdf.resolve()}",
                ]
                if no_header_footer:
                    cmd.append("--no-pdf-header-footer")
                cmd.append(uri)

                try:
                    res = run_cancellable_process(
                        cmd,
                        timeout=max(5.0, timeout),
                        cancel_event=cancel_event,
                    )
                except OSError as exc:
                    raise ConversionError(f"Tarayıcı başlatılamadı: {exc}") from exc

                if res.cancelled:
                    raise ConversionError("Web PDF işlemi iptal edildi.")
                if res.timed_out:
                    raise ConversionError(
                        f"Web sayfası zaman aşımına uğradı ({int(timeout)} sn): {uri}"
                    )
                if res.returncode != 0:
                    err_txt = res.stderr.strip()
                    raise ConversionError(
                        f"Sayfa PDF'e çevrilemedi (kod {res.returncode}): {err_txt or uri}"
                    )

            if not tmp_pdf.is_file() or tmp_pdf.stat().st_size < 100:
                raise ConversionError(f"Sayfa için geçerli bir PDF oluşturulamadı: {uri}")

            import pymupdf

            try:
                with pymupdf.open(stream=tmp_pdf.read_bytes(), filetype="pdf") as pdf:
                    if not pdf.is_pdf or pdf.is_repaired or pdf.page_count == 0:
                        raise ConversionError(f"Çıktı geçerli PDF biçiminde değil: {uri}")
            except (OSError, pymupdf.FileDataError) as exc:
                raise ConversionError(f"Oluşturulan PDF okunamadı: {exc}") from exc

            if cancel_event is not None and cancel_event.is_set():
                raise ConversionError("Web PDF işlemi iptal edildi.")

            try:
                tmp_pdf.replace(dst)
            except OSError as exc:
                raise ConversionError(f"PDF çıktısı kaydedilemedi: {exc}") from exc
