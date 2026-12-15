"""Microsoft Office COM conversion engine (Word, Excel, PowerPoint)."""

from __future__ import annotations

import gc
import winreg
from pathlib import Path

from altconvert.engines import BaseEngine, ConversionError

WORD_INPUTS = ("docx", "doc", "odt", "rtf", "txt", "html", "htm")
WORD_FORMAT_CODES = {
    "pdf": 17,   # wdFormatPDF
    "docx": 16,  # wdFormatDocumentDefault
    "odt": 23,   # wdFormatOpenDocumentText
    "rtf": 6,    # wdFormatRTF
    "txt": 7,    # wdFormatUnicodeText
    "html": 8,   # wdFormatHTML
}

EXCEL_INPUTS = ("xlsx", "xls", "ods")
EXCEL_FORMAT_CODES = {
    "xlsx": 51,  # xlOpenXMLWorkbook
    "csv": 6,    # xlCSV
    "pdf": -1,   # ExportAsFixedFormat(0, ...)
}

PPT_INPUTS = ("pptx", "ppt", "odp")
PPT_FORMAT_CODES = {
    "pdf": 32,   # ppSaveAsPDF
    "pptx": 24,  # ppSaveAsOpenXMLPresentation
}


def is_progid_registered(prog_id: str) -> bool:
    """Check Windows Registry HKCR for a registered COM ProgID."""
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, f"{prog_id}\\CLSID"):
            return True
    except OSError:
        return False


def safe_close_com(
    doc: object | None,
    app: object | None,
    save_changes: bool | None = False,
) -> None:
    """Best-effort close and quit for Office/WPS COM objects."""
    if doc is not None:
        try:
            if save_changes is None:
                doc.Close()  # type: ignore[attr-defined]
            else:
                doc.Close(save_changes)  # type: ignore[attr-defined]
        except Exception:
            pass
    if app is not None:
        try:
            app.Quit()  # type: ignore[attr-defined]
        except Exception:
            pass


def safe_set_com_attr(obj: object, attr: str, value: object) -> None:
    """Set a COM property ignoring version-specific missing attributes."""
    try:
        setattr(obj, attr, value)
    except Exception:
        pass


class OfficeComEngine(BaseEngine):
    id = "office_com"
    display_name = "Microsoft Office"
    installable = False

    def __init__(self) -> None:
        self._has_word = False
        self._has_excel = False
        self._has_ppt = False

    def is_available(self) -> bool:
        self._has_word = is_progid_registered("Word.Application")
        self._has_excel = is_progid_registered("Excel.Application")
        self._has_ppt = is_progid_registered("PowerPoint.Application")
        return self._has_word or self._has_excel or self._has_ppt

    def supported_conversions(self) -> set[tuple[str, str]]:
        pairs: set[tuple[str, str]] = set()
        if self._has_word:
            for s in WORD_INPUTS:
                for d in WORD_FORMAT_CODES:
                    if s != d:
                        pairs.add((s, d))
        if self._has_excel:
            for s in EXCEL_INPUTS:
                for d in EXCEL_FORMAT_CODES:
                    if s != d:
                        pairs.add((s, d))
        if self._has_ppt:
            for s in PPT_INPUTS:
                for d in PPT_FORMAT_CODES:
                    if s != d:
                        pairs.add((s, d))
        return pairs

    def convert(self, src: Path, dst: Path) -> None:
        import pythoncom
        import pywintypes
        import win32com.client

        src_ext = src.suffix.lower().lstrip(".")
        dst_ext = dst.suffix.lower().lstrip(".")
        if not (self._has_word or self._has_excel or self._has_ppt):
            self.is_available()
        src_str = str(src.resolve())
        dst_str = str(dst.resolve())

        need_uninit = False
        try:
            pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
            need_uninit = True
        except pywintypes.com_error:
            need_uninit = False

        app = None
        doc = None
        try:
            if src_ext in WORD_INPUTS and dst_ext in WORD_FORMAT_CODES and self._has_word:
                app = win32com.client.DispatchEx("Word.Application")
                try:
                    safe_set_com_attr(app, "Visible", False)
                    safe_set_com_attr(app, "DisplayAlerts", 0)
                    safe_set_com_attr(app, "AutomationSecurity", 3)
                    doc = app.Documents.Open(
                        src_str,
                        ConfirmConversions=False,
                        ReadOnly=True,
                        AddToRecentFiles=False,
                        PasswordDocument="___altconvert_no_pw___",
                        NoEncodingDialog=True,
                    )
                    doc.SaveAs2(dst_str, FileFormat=WORD_FORMAT_CODES[dst_ext])
                finally:
                    safe_close_com(doc, app, save_changes=False)
                    doc = None
                    app = None
                return

            if src_ext in EXCEL_INPUTS and dst_ext in EXCEL_FORMAT_CODES and self._has_excel:
                app = win32com.client.DispatchEx("Excel.Application")
                try:
                    safe_set_com_attr(app, "Visible", False)
                    safe_set_com_attr(app, "DisplayAlerts", False)
                    safe_set_com_attr(app, "AutomationSecurity", 3)
                    doc = app.Workbooks.Open(
                        src_str,
                        UpdateLinks=0,
                        ReadOnly=True,
                        Password="___altconvert_no_pw___",
                        IgnoreReadOnlyRecommended=True,
                    )
                    if dst_ext == "pdf":
                        doc.ExportAsFixedFormat(0, dst_str)
                    else:
                        doc.SaveAs(dst_str, FileFormat=EXCEL_FORMAT_CODES[dst_ext])
                finally:
                    safe_close_com(doc, app, save_changes=False)
                    doc = None
                    app = None
                return

            if src_ext in PPT_INPUTS and dst_ext in PPT_FORMAT_CODES and self._has_ppt:
                app = win32com.client.DispatchEx("PowerPoint.Application")
                try:
                    safe_set_com_attr(app, "DisplayAlerts", 1)
                    safe_set_com_attr(app, "AutomationSecurity", 3)
                    doc = app.Presentations.Open(
                        src_str,
                        ReadOnly=True,
                        Untitled=False,
                        WithWindow=False,
                    )
                    doc.SaveAs(dst_str, PPT_FORMAT_CODES[dst_ext])
                finally:
                    safe_close_com(doc, app, save_changes=None)
                    doc = None
                    app = None
                return

            raise ConversionError(
                f"Microsoft Office bu dönüşümü desteklemiyor: {src_ext} -> {dst_ext}"
            )
        except ConversionError:
            dst.unlink(missing_ok=True)
            raise
        except Exception as exc:
            dst.unlink(missing_ok=True)
            raise ConversionError(
                f"Microsoft Office dönüşüm hatası ({src.name}): {exc}"
            ) from exc
        finally:
            del doc
            del app
            gc.collect()
            if need_uninit:
                pythoncom.CoUninitialize()
