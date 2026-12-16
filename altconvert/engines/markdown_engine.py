"""Markdown conversion engine (MD -> HTML, PDF, TXT)."""

from __future__ import annotations

import html
import tempfile
from html.parser import HTMLParser
from pathlib import Path

from altconvert.engines import BaseEngine, ConversionError

_MAX_MD_PDF_PAGES = 2000


class _HtmlToTextParser(HTMLParser):
    _BLOCK_TAGS = frozenset(
        {"p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "pre", "br"}
    )

    def __init__(self) -> None:
        super().__init__()
        self._parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self._parts.append(data)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("br", "li"):
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._BLOCK_TAGS:
            self._parts.append("\n")

    def get_text(self) -> str:
        lines = [line.rstrip() for line in "".join(self._parts).splitlines()]
        out: list[str] = []
        blank = 0
        for line in lines:
            if line:
                blank = 0
                out.append(line)
            else:
                blank += 1
                if blank <= 1:
                    out.append("")
        return "\n".join(out).strip()

_HTML_SHELL = """<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="utf-8">
<title>{title}</title>
<style>
  body {{
    font-family: "Segoe UI", Arial, sans-serif;
    line-height: 1.6;
    color: #1e293b;
    max-width: 820px;
    margin: 32px auto;
    padding: 0 20px;
  }}
  pre, code {{
    font-family: Consolas, monospace;
    background: #f1f5f9;
    border-radius: 4px;
  }}
  code {{ padding: 2px 5px; }}
  pre {{ padding: 12px; overflow-x: auto; }}
  table {{ border-collapse: collapse; width: 100%; margin: 16px 0; }}
  th, td {{ border: 1px solid #cbd5e1; padding: 8px 10px; text-align: left; }}
  th {{ background: #f8fafc; }}
</style>
</head>
<body>
{body}
</body>
</html>
"""


class MarkdownEngine(BaseEngine):
    id = "markdown"
    display_name = "Markdown"
    installable = False

    def is_available(self) -> bool:
        try:
            import markdown  # noqa: F401

            return True
        except ImportError:
            return False

    def supported_conversions(self) -> set[tuple[str, str]]:
        return {
            ("md", "html"),
            ("md", "pdf"),
            ("md", "txt"),
        }

    def convert(self, src: Path, dst: Path) -> None:
        with tempfile.TemporaryDirectory(prefix=".altconvert_markdown_", dir=dst.parent) as tmp:
            staged = Path(tmp) / f"output{dst.suffix}"
            self._convert_to_path(src, staged)
            staged.replace(dst)

    def _convert_to_path(self, src: Path, dst: Path) -> None:
        try:
            import markdown
        except ImportError as exc:
            raise ConversionError("Markdown kütüphanesi yüklü değil.") from exc

        dst_ext = dst.suffix.lower().lstrip(".")
        try:
            raw_md = src.read_text(encoding="utf-8", errors="replace")
            body_html = markdown.markdown(
                raw_md,
                extensions=["tables", "fenced_code"],
            )
            if dst_ext == "txt":
                parser = _HtmlToTextParser()
                parser.feed(body_html)
                plain = parser.get_text() or raw_md
                dst.write_text(plain, encoding="utf-8")
                return

            full_html = _HTML_SHELL.format(
                title=html.escape(src.stem),
                body=body_html,
            )

            if dst_ext == "html":
                dst.write_text(full_html, encoding="utf-8")
                return

            if dst_ext == "pdf":
                try:
                    import pymupdf
                except ImportError as exc:
                    raise ConversionError("MD -> PDF için PyMuPDF gereklidir.") from exc

                archive = pymupdf.Archive(str(src.parent))
                story = pymupdf.Story(html=full_html, archive=archive)
                writer = pymupdf.DocumentWriter(str(dst))
                try:
                    mediabox = pymupdf.paper_rect("a4")
                    where = pymupdf.Rect(
                        mediabox.x0 + 36,
                        mediabox.y0 + 36,
                        mediabox.x1 - 36,
                        mediabox.y1 - 36,
                    )
                    more = True
                    pages = 0
                    while more and pages < _MAX_MD_PDF_PAGES:
                        device = writer.begin_page(mediabox)
                        more, _ = story.place(where)
                        story.draw(device, None)
                        writer.end_page()
                        pages += 1
                finally:
                    writer.close()
                    del writer
                if more:
                    raise ConversionError(f"Markdown PDF {_MAX_MD_PDF_PAGES} sayfa sınırını aştı.")
                return

            raise ConversionError(f"Desteklenmeyen hedef format: {dst_ext}")
        except ConversionError:
            raise
        except Exception as exc:
            raise ConversionError(f"Markdown dönüştürülemedi ({src.name}): {exc}") from exc
