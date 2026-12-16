"""Headless scriptable CLI for AltConvert conversions, engines, and context menu."""

from __future__ import annotations

import ctypes
import json
import msvcrt
import os
import sys
import tempfile
from ctypes import wintypes
from pathlib import Path

from altconvert import __app_name__, __author__, __license__, __version__
from altconvert.config import AppConfig
from altconvert.crash_report import collect_diagnostics, format_diagnostics_text
from altconvert.engines import ConversionError
from altconvert.engines.ffmpeg_engine import FFmpegEngine
from altconvert.engines.ocr_engine import OcrEngine
from altconvert.engines.pillow_engine import PillowEngine
from altconvert.engines.pymupdf_engine import merge_files_to_pdf, publish_pdf_page_images
from altconvert.engines.web_audio_engine import WebAudioEngine
from altconvert.engines.web_pdf_engine import (
    WebPdfEngine,
    is_web_url,
    normalize_web_url,
    suggest_filename_for_url,
)
from altconvert.i18n import set_language
from altconvert.registry import CONVERSION_RULES, create_default_registry
from altconvert.shell_integration import (
    install_context_menu,
    is_context_menu_installed,
    uninstall_context_menu,
)
from altconvert.worker import _release_reserved_path, unique_output_path

_STD_OUTPUT_HANDLE = -11 & 0xFFFFFFFF
_STD_ERROR_HANDLE = -12 & 0xFFFFFFFF
_FILE_TYPE_DISK = 0x0001
_FILE_TYPE_PIPE = 0x0003
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


def _ensure_utf8_streams() -> None:
    """Reconfigure existing stdout/stderr to UTF-8 so cp1252 Windows never crashes on Unicode."""
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _bind_redirected_std_handle(std_handle_id: int) -> object | None:
    """Bind a redirected pipe/file Win32 standard handle to a UTF-8 Python text stream."""
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetStdHandle.argtypes = [wintypes.DWORD]
        kernel32.GetStdHandle.restype = wintypes.HANDLE
        kernel32.GetFileType.argtypes = [wintypes.HANDLE]
        kernel32.GetFileType.restype = wintypes.DWORD
        handle = kernel32.GetStdHandle(std_handle_id)
        if not handle or handle == _INVALID_HANDLE_VALUE:
            return None
        ftype = kernel32.GetFileType(handle)
        if ftype in (_FILE_TYPE_PIPE, _FILE_TYPE_DISK):
            fd = msvcrt.open_osfhandle(int(handle), os.O_WRONLY)
            return open(fd, "w", encoding="utf-8", errors="replace", closefd=False)
    except Exception:
        return None
    return None


def _attach_console() -> bool:
    """Attach to parent console or redirected pipe/file for --windowed CLI builds."""
    attached = False
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.AttachConsole.argtypes = [wintypes.DWORD]
        kernel32.AttachConsole.restype = wintypes.BOOL

        if sys.stdout is None:
            redirected_out = _bind_redirected_std_handle(_STD_OUTPUT_HANDLE)
            if redirected_out is not None:
                sys.stdout = redirected_out
        if sys.stderr is None:
            redirected_err = _bind_redirected_std_handle(_STD_ERROR_HANDLE)
            if redirected_err is not None:
                sys.stderr = redirected_err

        attached = bool(kernel32.AttachConsole(0xFFFFFFFF))
        if attached:
            try:
                kernel32.SetConsoleOutputCP(65001)
                kernel32.SetConsoleCP(65001)
            except Exception:
                pass
            if sys.stdout is None:
                sys.stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace")
            if sys.stderr is None:
                sys.stderr = open("CONOUT$", "w", encoding="utf-8", errors="replace")
    except Exception:
        attached = False
    _ensure_utf8_streams()
    return attached


def _create_cli_registry(cfg: AppConfig):
    """Create EngineRegistry with saved OCR config pre-applied (single availability probe)."""
    return create_default_registry(
        ocr_kwargs={
            "language": cfg.ocr_language,
            "enhance_contrast": cfg.ocr_enhance_contrast,
            "provider": cfg.ocr_provider,
            "preprocess_mode": cfg.ocr_preprocess_mode,
            "ollama_base_url": cfg.ollama_base_url,
            "ollama_vision_model": cfg.ollama_vision_model,
        }
    )


def _sync_cli_ocr_registry(registry, cfg: AppConfig) -> None:
    """Apply saved OCR provider/language settings to registry before availability checks."""
    ocr_eng = registry.get_engine("ocr")
    if isinstance(ocr_eng, OcrEngine):
        ocr_eng.language = cfg.ocr_language
        ocr_eng.enhance_contrast = cfg.ocr_enhance_contrast
        ocr_eng.provider = cfg.ocr_provider
        ocr_eng.preprocess_mode = cfg.ocr_preprocess_mode
        ocr_eng.ollama_base_url = cfg.ollama_base_url
        ocr_eng.ollama_vision_model = cfg.ollama_vision_model
        registry.refresh_engine("ocr")


def _is_explicit_cli_url(arg: str) -> bool:
    """Require explicit web scheme or www. prefix so missing files aren't misread as URLs."""
    low = (arg or "").strip().lower()
    if not low.startswith(("http://", "https://", "www.")):
        return False
    return is_web_url(arg)


def _configure_ocr(eng: OcrEngine, cfg: AppConfig) -> OcrEngine:
    """Return an isolated OcrEngine configured with user OCR settings."""
    return eng.with_config(
        language=cfg.ocr_language,
        enhance_contrast=cfg.ocr_enhance_contrast,
        provider=cfg.ocr_provider,
        preprocess_mode=cfg.ocr_preprocess_mode,
        ollama_base_url=cfg.ollama_base_url,
        ollama_vision_model=cfg.ollama_vision_model,
    )


def _print_help() -> None:
    print(
        f"{__app_name__} v{__version__} CLI\n"
        "Usage / Kullanım:\n"
        "  altconvert convert <file_or_url...> --target <ext> [--output-dir <dir>]\n"
        "                     [--overwrite] [--merge] [--quality <60-100>]\n"
        "                     [--bitrate <128k|192k|256k|320k>] [--json]\n"
        "  altconvert pdf-tools <split|reorder|encrypt|decrypt|watermark> <pdf> ...\n"
        "  altconvert image-tools <file...> [--strip-metadata] [--max-width N]\n"
        "                         [--max-height N] [--scale PCT] [--target EXT]\n"
        "  altconvert pipeline <list|run> [profile_id] [files...]\n"
        "  altconvert engines | formats [--json] | doctor [--json]\n"
        "  altconvert context-menu <install|uninstall|status>\n"
        "  altconvert --version"
    )


def run_cli(args: list[str]) -> int:
    """Execute AltConvert CLI command and return process exit code."""
    if not args or "--help" in args or "-h" in args:
        _print_help()
        return 0

    cmd = args[0].lower()

    if cmd in ("--version", "-v", "version"):
        print(f"{__app_name__} {__version__} ({__license__}) — {__author__}")
        return 0

    if cmd == "formats":
        as_json = "--json" in args[1:]
        if as_json:
            payload = {
                "source_count": len(CONVERSION_RULES),
                "pair_count": sum(len(v) for v in CONVERSION_RULES.values()),
                "formats": {k: sorted(v.keys()) for k, v in sorted(CONVERSION_RULES.items())},
            }
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            total_pairs = sum(len(v) for v in CONVERSION_RULES.values())
            print(
                f"{__app_name__} v{__version__}: "
                f"{len(CONVERSION_RULES)} source formats, {total_pairs} pairs"
            )
            for src_fmt, targets in sorted(CONVERSION_RULES.items()):
                print(f"  {src_fmt:6s} -> {', '.join(sorted(targets.keys()))}")
        return 0

    if cmd == "doctor":
        as_json = "--json" in args[1:]
        cfg = AppConfig.load()
        registry = _create_cli_registry(cfg)
        if as_json:
            print(json.dumps(collect_diagnostics(cfg, registry), indent=2, ensure_ascii=False))
        else:
            print(format_diagnostics_text(cfg, registry))
        return 0

    if cmd == "engines":
        cfg = AppConfig.load()
        registry = _create_cli_registry(cfg)
        for eng in registry.all_engines():
            state = "Hazır" if registry.is_available(eng.id) else "Kurulu değil"
            print(f"{eng.id:12s} | {eng.display_name:24s} | {state}")
        return 0

    if cmd == "context-menu":
        if len(args) < 2:
            print("Kullanım: altconvert context-menu <install|uninstall|status>", file=sys.stderr)
            return 2
        cfg = AppConfig.load()
        set_language(cfg.ui_language)
        sub = args[1].lower()
        if sub == "install":
            ok, msg = install_context_menu()
            print(msg)
            return 0 if ok else 1
        if sub == "uninstall":
            ok, msg = uninstall_context_menu()
            print(msg)
            return 0 if ok else 1
        if sub == "status":
            installed = is_context_menu_installed()
            print("Kurulu" if installed else "Kurulu değil")
            return 0
        print(f"Bilinmeyen alt komut: {sub}", file=sys.stderr)
        return 2

    if cmd == "convert":
        target: str | None = None
        output_dir: Path | None = None
        overwrite = False
        merge_pdf = False
        as_json = False
        quality_override: int | None = None
        bitrate_override: str | None = None
        input_files: list[Path] = []
        input_urls: list[str] = []

        idx = 1
        while idx < len(args):
            arg = args[idx]
            if arg in ("--target", "-t"):
                if idx + 1 >= len(args):
                    print("Hata: --target değeri eksik.", file=sys.stderr)
                    return 2
                target = args[idx + 1].lower().lstrip(".")
                idx += 2
            elif arg in ("--output-dir", "-o"):
                if idx + 1 >= len(args):
                    print("Hata: --output-dir değeri eksik.", file=sys.stderr)
                    return 2
                output_dir = Path(args[idx + 1])
                idx += 2
            elif arg == "--overwrite":
                overwrite = True
                idx += 1
            elif arg == "--merge":
                merge_pdf = True
                idx += 1
            elif arg == "--json":
                as_json = True
                idx += 1
            elif arg == "--quality":
                if idx + 1 >= len(args):
                    print("Hata: --quality değeri eksik.", file=sys.stderr)
                    return 2
                try:
                    quality_override = max(60, min(100, int(args[idx + 1])))
                except ValueError:
                    print("Hata: --quality 60-100 arası tam sayı olmalı.", file=sys.stderr)
                    return 2
                idx += 2
            elif arg == "--bitrate":
                if idx + 1 >= len(args):
                    print("Hata: --bitrate değeri eksik.", file=sys.stderr)
                    return 2
                br_raw = args[idx + 1].strip().lower()
                if not br_raw.endswith("k"):
                    br_raw += "k"
                if br_raw not in {"128k", "192k", "256k", "320k"}:
                    print("Hata: --bitrate 128k, 192k, 256k veya 320k olmalı.", file=sys.stderr)
                    return 2
                bitrate_override = br_raw
                idx += 2
            elif arg.startswith("-"):
                print(f"Bilinmeyen bayrak: {arg}", file=sys.stderr)
                return 2
            elif _is_explicit_cli_url(arg) and not Path(arg).exists():
                input_urls.append(normalize_web_url(arg))
                idx += 1
            else:
                input_files.append(Path(arg))
                idx += 1

        if merge_pdf and not target:
            target = "pdf"

        if not target or (not input_files and not input_urls):
            print(
                "Kullanım: altconvert convert <dosya_veya_url...> --target <uzantı>",
                file=sys.stderr,
            )
            return 2

        if input_urls and target not in ("pdf", "mp3"):
            print(
                f"Hata: İnternet linkleri yalnızca --target pdf veya mp3 destekler "
                f"(istenen: {target}).",
                file=sys.stderr,
            )
            return 1

        for src in input_files:
            if not src.is_file():
                print(f"Hata: Dosya bulunamadı: {src}", file=sys.stderr)
                return 2

        cfg = AppConfig.load()
        eff_quality = quality_override if quality_override is not None else cfg.image_quality
        eff_bitrate = bitrate_override if bitrate_override is not None else cfg.audio_bitrate
        registry = _create_cli_registry(cfg)
        had_failure = False
        results_log: list[dict[str, object]] = []

        if merge_pdf and input_files:
            dst_dir = output_dir if output_dir is not None else input_files[0].parent
            dst_dir.mkdir(parents=True, exist_ok=True)
            anchor = dst_dir / "birlestirilmis.pdf"
            reserved_merge = not overwrite
            dst = anchor if overwrite else unique_output_path(anchor, "pdf", output_dir=dst_dir)
            input_resolved = {p.resolve() for p in input_files}
            stage_merge = dst.resolve() in input_resolved or (overwrite and dst.exists())
            work_dst = dst
            if stage_merge:
                fd, tmp_name = tempfile.mkstemp(
                    prefix=".birlestirilmis_", suffix=".pdf", dir=str(dst_dir)
                )
                os.close(fd)
                work_dst = Path(tmp_name)
                work_dst.unlink(missing_ok=True)
            try:
                merge_files_to_pdf(input_files, work_dst)
                if stage_merge:
                    os.replace(work_dst, dst)
                results_log.append(
                    {
                        "ok": True,
                        "action": "merge",
                        "inputs": [str(p) for p in input_files],
                        "output": str(dst),
                    }
                )
                if not as_json:
                    print(f"OK: {len(input_files)} files -> {dst}")
            except Exception as exc:
                if stage_merge:
                    work_dst.unlink(missing_ok=True)
                results_log.append({"ok": False, "action": "merge", "error": str(exc)})
                if not as_json:
                    print(f"Hata (merge): {exc}", file=sys.stderr)
                had_failure = True
            finally:
                if reserved_merge:
                    _release_reserved_path(dst)
            input_files = []
            if not input_urls:
                if as_json:
                    print(
                        json.dumps(
                            {"ok": not had_failure, "results": results_log},
                            indent=2,
                            ensure_ascii=False,
                        )
                    )
                return 1 if had_failure else 0

        for url in input_urls:
            dst_dir = output_dir if output_dir is not None else Path.cwd()
            dst_dir.mkdir(parents=True, exist_ok=True)
            suggested = suggest_filename_for_url(url, ext=target)
            anchor = dst_dir / suggested
            dst = (
                anchor
                if overwrite
                else unique_output_path(anchor, target, output_dir=dst_dir)
            )
            try:
                if target == "mp3":
                    existing_audio = registry.get_engine("web_audio")
                    audio_eng = (
                        existing_audio
                        if isinstance(existing_audio, WebAudioEngine)
                        else WebAudioEngine()
                    )
                    audio_eng.convert_url_to_mp3(url, dst, audio_bitrate=eff_bitrate)
                else:
                    existing_web = registry.get_engine("web_pdf")
                    web_eng = (
                        existing_web
                        if isinstance(existing_web, WebPdfEngine)
                        else WebPdfEngine()
                    )
                    web_eng.convert_url_to_pdf(url, dst)
                results_log.append({"ok": True, "source": url, "output": str(dst)})
                if not as_json:
                    print(f"OK: {url} -> {dst}")
            except ConversionError as exc:
                results_log.append({"ok": False, "source": url, "error": str(exc)})
                if not as_json:
                    print(f"Hata ({url}): {exc}", file=sys.stderr)
                had_failure = True
            except Exception as exc:
                results_log.append({"ok": False, "source": url, "error": str(exc)})
                if not as_json:
                    print(f"Beklenmeyen hata ({url}): {exc}", file=sys.stderr)
                had_failure = True
            finally:
                if not overwrite:
                    _release_reserved_path(dst)

        for src in input_files:
            src_ext = src.suffix.lower().lstrip(".")
            candidates = CONVERSION_RULES.get(src_ext, {}).get(target, ())
            engine = registry.resolve_engine(
                src_ext,
                target,
                candidate_ids=candidates,
                preferred_doc_engine=cfg.preferred_doc_engine,
            )
            if engine is None:
                msg = f"Desteklenmeyen veya motoru eksik dönüşüm: {src_ext} -> {target}"
                results_log.append({"ok": False, "source": str(src), "error": msg})
                if not as_json:
                    print(f"Hata: {msg}", file=sys.stderr)
                had_failure = True
                continue
            if isinstance(engine, OcrEngine):
                engine = _configure_ocr(engine, cfg)

            dst_dir = output_dir if output_dir is not None else src.parent
            dst_dir.mkdir(parents=True, exist_ok=True)
            dst = (
                dst_dir / f"{src.stem}.{target}"
                if overwrite
                else unique_output_path(src, target, output_dir=dst_dir)
            )
            stage = None
            work_dst = dst
            try:
                if overwrite or src.resolve() == dst.resolve():
                    stage = tempfile.TemporaryDirectory(
                        prefix=".altconvert_cli_", dir=dst_dir
                    )
                    work_dst = Path(stage.name) / f"output.{target}"
                if isinstance(engine, PillowEngine):
                    engine.convert(src, work_dst, quality=eff_quality)
                elif isinstance(engine, FFmpegEngine):
                    engine.convert_cancellable(
                        src,
                        work_dst,
                        audio_bitrate=eff_bitrate,
                        video_quality_preset=cfg.video_quality_preset,
                    )
                elif isinstance(engine, WebAudioEngine):
                    engine.convert_cancellable(src, work_dst, audio_bitrate=eff_bitrate)
                else:
                    engine.convert(src, work_dst)
                if (
                    src_ext == "pdf"
                    and target == "txt"
                    and engine.id == "pymupdf"
                    and work_dst.is_file()
                    and not work_dst.read_text(encoding="utf-8", errors="ignore").strip()
                ):
                    ocr_eng = registry.get_engine("ocr")
                    fb_ready = False
                    if isinstance(ocr_eng, OcrEngine):
                        configured_ocr = _configure_ocr(ocr_eng, cfg)
                        fb_ready = configured_ocr.is_available()
                        if fb_ready:
                            configured_ocr.convert(src, work_dst)
                    if not fb_ready:
                        work_dst.unlink(missing_ok=True)
                        raise ConversionError(
                            "PDF taranmış (metin katmanı yok) ve OCR motoru kurulu değil."
                        )
                reported_dst = dst
                if stage is not None:
                    if work_dst.is_file():
                        os.replace(work_dst, dst)
                    else:
                        pg_files = sorted(
                            work_dst.parent.glob(f"output_s[0-9]*.{target}"),
                            key=lambda page: int(page.stem.removeprefix("output_s")),
                        )
                        reported_dst = publish_pdf_page_images(pg_files, dst)
                elif not dst.is_file():
                    first_page = dst.with_name(f"{dst.stem}_s1{dst.suffix}")
                    if first_page.is_file():
                        reported_dst = first_page
                    else:
                        raise ConversionError(f"Çıktı dosyası üretilemedi: {dst.name}")
                results_log.append({"ok": True, "source": str(src), "output": str(reported_dst)})
                if not as_json:
                    print(f"OK: {src.name} -> {reported_dst}")
            except ConversionError as exc:
                results_log.append({"ok": False, "source": str(src), "error": str(exc)})
                if not as_json:
                    print(f"Hata ({src.name}): {exc}", file=sys.stderr)
                had_failure = True
            except Exception as exc:
                results_log.append({"ok": False, "source": str(src), "error": str(exc)})
                if not as_json:
                    print(f"Beklenmeyen hata ({src.name}): {exc}", file=sys.stderr)
                had_failure = True
            finally:
                if stage is not None:
                    stage.cleanup()
                if not overwrite:
                    _release_reserved_path(dst)
        if as_json:
            print(
                json.dumps(
                    {"ok": not had_failure, "results": results_log},
                    indent=2,
                    ensure_ascii=False,
                )
            )
        return 1 if had_failure else 0

    if cmd == "pdf-tools":
        return _run_pdf_tools_cli(args[1:])

    if cmd == "image-tools":
        return _run_image_tools_cli(args[1:])

    if cmd == "pipeline":
        return _run_pipeline_cli(args[1:])

    print(f"Bilinmeyen komut: {cmd}", file=sys.stderr)
    return 2


def _run_pdf_tools_cli(args: list[str]) -> int:
    from altconvert.engines.pdf_tools import (
        decrypt_pdf,
        encrypt_pdf,
        reorder_or_delete_pages,
        split_pdf,
        watermark_pdf,
    )

    if len(args) < 2:
        print(
            "Kullanım: altconvert pdf-tools <split|reorder|encrypt|decrypt|watermark> <pdf> ...",
            file=sys.stderr,
        )
        return 2
    sub = args[0].lower()
    allowed_flags: dict[str, set[str]] = {
        "split": {"--output-dir", "--mode", "--pages", "--chunk", "--password"},
        "reorder": {"--output", "--keep", "--delete", "--password"},
        "encrypt": {"--output", "--password"},
        "decrypt": {"--output", "--password"},
        "watermark": {"--output", "--text", "--opacity", "--angle", "--password"},
    }
    if sub not in allowed_flags:
        print(f"Bilinmeyen pdf-tools alt komutu: {sub}", file=sys.stderr)
        return 2
    src = Path(args[1])
    opts: dict[str, str] = {}
    i = 2
    while i < len(args):
        flag, separator, value = args[i].partition("=")
        if flag not in allowed_flags[sub]:
            print(f"Bilinmeyen pdf-tools bayrağı: {flag}", file=sys.stderr)
            return 2
        if separator:
            opts[flag] = value
            i += 1
            continue
        if i + 1 >= len(args) or args[i + 1].startswith("--"):
            print(f"Hata: {flag} değeri eksik.", file=sys.stderr)
            return 2
        opts[flag] = args[i + 1]
        i += 2
    try:
        if sub == "split":
            out_dir = Path(opts.get("--output-dir") or (src.parent / f"{src.stem}_split"))
            outs = split_pdf(
                src,
                out_dir,
                mode=opts.get("--mode", "each"),
                page_spec=opts.get("--pages", ""),
                chunk_size=int(opts.get("--chunk", "1")),
                password=opts.get("--password") or None,
            )
            print(f"OK: {len(outs)} files -> {out_dir}")
            return 0
        if sub == "reorder":
            dst = Path(
                opts.get("--output") or unique_output_path(src, "pdf", suffix_tag="_edited")
            )
            cnt = reorder_or_delete_pages(
                src,
                dst,
                keep_spec=opts.get("--keep", ""),
                delete_spec=opts.get("--delete", ""),
                password=opts.get("--password") or None,
            )
            print(f"OK: {dst} ({cnt} pages)")
            return 0
        if sub == "encrypt":
            dst = Path(
                opts.get("--output") or unique_output_path(src, "pdf", suffix_tag="_locked")
            )
            encrypt_pdf(src, dst, user_password=opts.get("--password", ""))
            print(f"OK: {dst}")
            return 0
        if sub == "decrypt":
            dst = Path(
                opts.get("--output") or unique_output_path(src, "pdf", suffix_tag="_unlocked")
            )
            decrypt_pdf(src, dst, password=opts.get("--password", ""))
            print(f"OK: {dst}")
            return 0
        if sub == "watermark":
            dst = Path(
                opts.get("--output") or unique_output_path(src, "pdf", suffix_tag="_watermark")
            )
            pages = watermark_pdf(
                src,
                dst,
                text=opts.get("--text", ""),
                opacity=float(opts.get("--opacity", "0.22")),
                angle=int(opts.get("--angle", "45")),
                password=opts.get("--password") or None,
            )
            print(f"OK: {dst} ({pages} pages)")
            return 0
        print(f"Bilinmeyen pdf-tools alt komutu: {sub}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"Hata (pdf-tools {sub}): {exc}", file=sys.stderr)
        return 1


def _run_image_tools_cli(args: list[str]) -> int:
    from altconvert.engines.image_tools import process_image

    cfg = AppConfig.load()
    files: list[Path] = []
    strip_meta = False
    max_w = 0
    max_h = 0
    scale_pct = 100
    target_ext = ""
    quality = cfg.image_quality
    out_dir: Path | None = None
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--strip-metadata":
            strip_meta = True
            i += 1
        elif a == "--max-width":
            if i + 1 >= len(args):
                print("Hata: --max-width değeri eksik.", file=sys.stderr)
                return 2
            try:
                max_w = max(0, int(args[i + 1]))
            except ValueError:
                print("Hata: --max-width geçerli bir tam sayı olmalı.", file=sys.stderr)
                return 2
            i += 2
        elif a == "--max-height":
            if i + 1 >= len(args):
                print("Hata: --max-height değeri eksik.", file=sys.stderr)
                return 2
            try:
                max_h = max(0, int(args[i + 1]))
            except ValueError:
                print("Hata: --max-height geçerli bir tam sayı olmalı.", file=sys.stderr)
                return 2
            i += 2
        elif a == "--scale":
            if i + 1 >= len(args):
                print("Hata: --scale değeri eksik.", file=sys.stderr)
                return 2
            try:
                scale_pct = max(5, min(400, int(args[i + 1])))
            except ValueError:
                print("Hata: --scale 5-400 arası tam sayı olmalı.", file=sys.stderr)
                return 2
            i += 2
        elif a in ("--target", "-t"):
            if i + 1 >= len(args):
                print("Hata: --target değeri eksik.", file=sys.stderr)
                return 2
            target_ext = args[i + 1].lower().lstrip(".")
            i += 2
        elif a == "--quality":
            if i + 1 >= len(args):
                print("Hata: --quality değeri eksik.", file=sys.stderr)
                return 2
            try:
                quality = max(40, min(100, int(args[i + 1])))
            except ValueError:
                print("Hata: --quality 40-100 arası tam sayı olmalı.", file=sys.stderr)
                return 2
            i += 2
        elif a in ("--output-dir", "-o"):
            if i + 1 >= len(args):
                print("Hata: --output-dir değeri eksik.", file=sys.stderr)
                return 2
            out_dir = Path(args[i + 1])
            i += 2
        elif a.startswith("-"):
            print(f"Bilinmeyen bayrak: {a}", file=sys.stderr)
            return 2
        else:
            files.append(Path(a))
            i += 1
    if not files:
        print("Kullanım: altconvert image-tools <file...> [--strip-metadata] ...", file=sys.stderr)
        return 2
    failed = False
    for src in files:
        dst: Path | None = None
        try:
            ext = target_ext or src.suffix.lower().lstrip(".")
            dst = unique_output_path(
                src, ext, output_dir=out_dir, suffix_tag="_clean" if not target_ext else ""
            )
            w, h = process_image(
                src,
                dst,
                strip_metadata=strip_meta,
                max_width=max_w,
                max_height=max_h,
                scale_percent=scale_pct,
                quality=quality,
            )
            print(f"OK: {src.name} -> {dst} ({w}x{h})")
        except Exception as exc:
            print(f"Hata ({src.name}): {exc}", file=sys.stderr)
            failed = True
        finally:
            if dst is not None:
                _release_reserved_path(dst)
    return 1 if failed else 0


def _run_pipeline_cli(args: list[str]) -> int:
    from altconvert.pipelines import PipelineProfile, default_pipelines, run_pipeline_on_file

    cfg = AppConfig.load()
    profiles = [PipelineProfile.from_dict(p) for p in cfg.pipelines]
    seen_ids = {p.id for p in profiles}
    for dp in default_pipelines():
        if dp.id not in seen_ids:
            profiles.append(dp)
            seen_ids.add(dp.id)
    if not args or args[0].lower() == "list":
        for p in profiles:
            print(f"{p.id:14s} | {p.name:36s} | {p.summary()}")
        return 0
    if args[0].lower() == "run" and len(args) >= 3:
        pid = args[1].strip().lower()
        match = next((p for p in profiles if p.id == pid), None)
        if match is None:
            print(f"Profil bulunamadı: {pid}", file=sys.stderr)
            return 2
        out_dir: Path | None = None
        files: list[Path] = []
        i = 2
        while i < len(args):
            if args[i] in ("--output-dir", "-o") and i + 1 < len(args):
                out_dir = Path(args[i + 1])
                i += 2
            else:
                files.append(Path(args[i]))
                i += 1
        reg = _create_cli_registry(cfg)
        failed = False
        for src in files:
            try:
                dst = run_pipeline_on_file(
                    src,
                    match,
                    reg,
                    output_dir=out_dir,
                    preferred_doc_engine=cfg.preferred_doc_engine,
                )
                print(f"OK: {src.name} -> {dst}")
            except Exception as exc:
                print(f"Hata ({src.name}): {exc}", file=sys.stderr)
                failed = True
        return 1 if failed else 0
    print("Kullanım: altconvert pipeline <list|run <profile_id> <files...>>", file=sys.stderr)
    return 2
