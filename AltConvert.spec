# -*- mode: python ; coding: utf-8 -*-
import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

BUILD_MODE = os.environ.get("ALTCONVERT_BUILD_MODE", "onedir").strip().lower()

hiddenimports = [
    "win32com.client",
    "win32gui",
    "pythoncom",
    "pywintypes",
    "pynput.keyboard._win32",
    "pynput.mouse._win32",
    "pillow_heif",
    "markdown",
    "pdf2docx",
    "docx",
    "lxml",
    "cv2",
    "PySide6.QtSvg",
    "PySide6.QtNetwork",
    "altconvert.cli",
    "altconvert.i18n",
    "altconvert.crash_report",
    "altconvert.shell_integration",
    "altconvert.ipc",
    "altconvert.engines.ocr_engine",
    "altconvert.engines.ocr_preprocess",
    "altconvert.engines.ocr_providers",
    "altconvert.engines.ocr_postprocess",
    "altconvert.engines._proc",
    "altconvert.engines.web_pdf_engine",
    "altconvert.engines.web_audio_engine",
    "altconvert.engines.pdf_tools",
    "altconvert.engines.image_tools",
    "altconvert.pipelines",
    "altconvert.watch_folder",
    "altconvert.ui.queue_table",
    "altconvert.ui.preview",
    "altconvert.ui.ocr_tab",
    "altconvert.ui.ocr_canvas",
    "altconvert.ui.screen_ocr",
    "altconvert.ui.onboarding",
    "altconvert.ui.toast",
    "altconvert.ui.tools_tab",
]
hiddenimports += collect_submodules("send2trash")
hiddenimports += collect_submodules("pdf2docx")
hiddenimports += collect_submodules("docx")

excludes = [
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.Qt3DInput",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtCharts",
    "PySide6.QtDesigner",
    "PySide6.QtHelp",
    "PySide6.QtLocation",
    "PySide6.QtPositioning",
    "PySide6.QtSensors",
    "PySide6.QtSerialPort",
    "PySide6.QtSql",
    "PySide6.QtTest",
    "PySide6.QtWebSockets",
    "PySide6.QtXml",
    "tkinter",
    "unittest",
    "pydoc",
    "doctest",
    "pytest",
    "matplotlib",
    "scipy",
]

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=[],
    datas=[("altconvert/locales", "altconvert/locales")],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

# Strip unused heavyweight resources to keep Windows installers lean:
# - pymupdf/layout (~51 MB unused ONNX models) & pymupdf/mupdf-devel (~7 MB C headers)
# - Unused Qt6 QML/Quick/Pdf/Multimedia/VirtualKeyboard DLLs & Qt translations
_DROP_PATH_PARTS = (
    "pymupdf/layout/",
    "pymupdf/mupdf-devel/",
    "pyside6/translations/",
    "pyside6/qml/",
)
_DROP_QT_PREFIXES = (
    "qt6quick",
    "qt6qml",
    "qt6pdf",
    "qt6designer",
    "qt6multimedia",
    "qt6virtualkeyboard",
    "qt6webengine",
    "qt6shadertools",
    "qt6charts",
    "qt63d",
    "qt6location",
    "qt6positioning",
    "qt6sensors",
    "qt6serialport",
    "qt6sql",
    "qt6test",
    "qt6websockets",
)


def _keep_toc_entry(entry) -> bool:
    dest = str(entry[0]).replace("\\", "/").lower()
    if any(part in dest for part in _DROP_PATH_PARTS):
        return False
    base = dest.rsplit("/", 1)[-1]
    if base.startswith(_DROP_QT_PREFIXES):
        return False
    return True


a.binaries = [e for e in a.binaries if _keep_toc_entry(e)]
a.datas = [e for e in a.datas if _keep_toc_entry(e)]

pyz = PYZ(a.pure)

icon_arg = ["assets/altconvert.ico"] if Path("assets/altconvert.ico").is_file() else None
version_arg = "assets/version_info.txt" if Path("assets/version_info.txt").is_file() else None

if BUILD_MODE == "onefile":
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name="AltConvert",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=True,
        upx_exclude=[],
        runtime_tmpdir=None,
        console=False,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
        version=version_arg,
        icon=icon_arg,
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name="AltConvert",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=True,
        console=False,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
        version=version_arg,
        icon=icon_arg,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=True,
        upx_exclude=[],
        name="AltConvert",
    )
