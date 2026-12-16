"""WPS Office COM conversion engine (KWPS / KET / KWPP ProgID detection)."""

from __future__ import annotations

import gc
from pathlib import Path

from altconvert.engines import BaseEngine, ConversionError
from altconvert.engines.office_com import (
    EXCEL_FORMAT_CODES,
    EXCEL_INPUTS,
    PPT_FORMAT_CODES,
    PPT_INPUTS,
    WORD_FORMAT_CODES,
    WORD_INPUTS,
    is_progid_registered,
    safe_close_com,
    safe_set_com_attr,
)

WPS_WRITER_PROGIDS = ("KWPS.Application", "wps.Application")
WPS_SPREADSHEET_PROGIDS = ("KET.Application", "et.Application")
WPS_PRES_PROGIDS = ("KWPP.Application", "wpp.Application")


def _first_registered(progids: tuple[str, ...]) -> str | None:
    for pid in progids:
        if is_progid_registered(pid):
            return pid
    return None


class WpsComEngine(BaseEngine):
    id = "wps_com"
    display_name = "WPS Office"
    installable = False

    def __init__(self) -> None:
        self._writer_progid: str | None = None
        self._et_progid: str | None = None
        self._wpp_progid: str | None = None

    def is_available(self) -> bool:
        self._writer_progid = _first_registered(WPS_WRITER_PROGIDS)
        self._et_progid = _first_registered(WPS_SPREADSHEET_PROGIDS)
        self._wpp_progid = _first_registered(WPS_PRES_PROGIDS)
        return any((self._writer_progid, self._et_progid, self._wpp_progid))

    def supported_conversions(self) -> set[tuple[str, str]]:
        pairs: set[tuple[str, str]] = set()
        if self._writer_progid:
            for s in WORD_INPUTS:
                for d in ("pdf", "docx", "odt", "rtf", "txt", "html"):
                    if s != d:
                        pairs.add((s, d))
        if self._et_progid:
            for s in EXCEL_INPUTS:
                for d in ("pdf", "xlsx", "csv"):
                    if s != d:
                        pairs.add((s, d))
        if self._wpp_progid:
            for s in PPT_INPUTS:
                for d in ("pdf", "pptx"):
                    if s != d:
                        pairs.add((s, d))
        return pairs

    def convert(self, src: Path, dst: Path) -> None:
        import pythoncom
        import pywintypes
        import win32com.client

        src_ext = src.suffix.lower().lstrip(".")
        dst_ext = dst.suffix.lower().lstrip(".")
        if not any((self._writer_progid, self._et_progid, self._wpp_progid)):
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
            if src_ext in WORD_INPUTS and self._writer_progid and dst_ext in WORD_FORMAT_CODES:
                app = win32com.client.DispatchEx(self._writer_progid)
                try:
                    safe_set_com_attr(app, "Visible", False)
                    safe_set_com_attr(app, "DisplayAlerts", 0)
                    safe_set_com_attr(app, "AutomationSecurity", 3)
                    try:
                        doc = app.Documents.Open(
                            src_str,
                            ConfirmConversions=False,
                            ReadOnly=True,
                            AddToRecentFiles=False,
                            PasswordDocument="___altconvert_no_pw___",
                            NoEncodingDialog=True,
                        )
                    except TypeError:
                        doc = app.Documents.Open(src_str, ReadOnly=True)
                    if dst_ext == "pdf" and hasattr(doc, "ExportAsFixedFormat"):
                        doc.ExportAsFixedFormat(dst_str, 17)
                    elif hasattr(doc, "SaveAs2"):
                        try:
                            doc.SaveAs2(dst_str, FileFormat=WORD_FORMAT_CODES[dst_ext])
                        except Exception:
                            doc.SaveAs(dst_str, FileFormat=WORD_FORMAT_CODES[dst_ext])
                    else:
                        doc.SaveAs(dst_str, FileFormat=WORD_FORMAT_CODES[dst_ext])
                finally:
                    safe_close_com(doc, app, save_changes=False)
                    doc = None
                    app = None
                return

            if src_ext in EXCEL_INPUTS and self._et_progid and dst_ext in EXCEL_FORMAT_CODES:
                app = win32com.client.DispatchEx(self._et_progid)
                try:
                    safe_set_com_attr(app, "Visible", False)
                    safe_set_com_attr(app, "DisplayAlerts", False)
                    safe_set_com_attr(app, "AutomationSecurity", 3)
                    try:
                        doc = app.Workbooks.Open(
                            src_str,
                            UpdateLinks=0,
                            ReadOnly=True,
                            Password="___altconvert_no_pw___",
                            IgnoreReadOnlyRecommended=True,
                        )
                    except TypeError:
                        doc = app.Workbooks.Open(src_str, ReadOnly=True)
                    if dst_ext == "pdf":
                        doc.ExportAsFixedFormat(0, dst_str)
                    else:
                        doc.SaveAs(dst_str, FileFormat=EXCEL_FORMAT_CODES[dst_ext])
                finally:
                    safe_close_com(doc, app, save_changes=False)
                    doc = None
                    app = None
                return

            if src_ext in PPT_INPUTS and self._wpp_progid and dst_ext in PPT_FORMAT_CODES:
                app = win32com.client.DispatchEx(self._wpp_progid)
                try:
                    safe_set_com_attr(app, "DisplayAlerts", 1)
                    safe_set_com_attr(app, "AutomationSecurity", 3)
                    try:
                        doc = app.Presentations.Open(
                            src_str,
                            ReadOnly=True,
                            Untitled=False,
                            WithWindow=False,
                        )
                    except TypeError:
                        doc = app.Presentations.Open(src_str, WithWindow=False)
                    doc.SaveAs(dst_str, PPT_FORMAT_CODES[dst_ext])
                finally:
                    safe_close_com(doc, app, save_changes=None)
                    doc = None
                    app = None
                return

            raise ConversionError(
                f"WPS Office bu dönüşümü desteklemiyor: {src_ext} -> {dst_ext}"
            )
        except ConversionError:
            dst.unlink(missing_ok=True)
            raise
        except Exception as exc:
            dst.unlink(missing_ok=True)
            raise ConversionError(
                f"WPS Office dönüşüm hatası ({src.name}): {exc}"
            ) from exc
        finally:
            del doc
            del app
            gc.collect()
            if need_uninit:
                pythoncom.CoUninitialize()
