# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_submodules

hiddenimports = ['win32com.client', 'win32gui', 'pythoncom', 'pywintypes', 'pynput.keyboard._win32', 'pynput.mouse._win32', 'pillow_heif', 'markdown', 'pdf2docx', 'docx', 'lxml', 'cv2', 'PySide6.QtSvg', 'PySide6.QtNetwork', 'altconvert.cli', 'altconvert.i18n', 'altconvert.crash_report', 'altconvert.shell_integration', 'altconvert.ipc', 'altconvert.engines.ocr_engine', 'altconvert.engines.ocr_preprocess', 'altconvert.engines.ocr_providers', 'altconvert.engines.ocr_postprocess', 'altconvert.engines._proc', 'altconvert.engines.web_pdf_engine', 'altconvert.engines.web_audio_engine', 'altconvert.engines.pdf_tools', 'altconvert.engines.image_tools', 'altconvert.pipelines', 'altconvert.watch_folder', 'altconvert.ui.queue_table', 'altconvert.ui.preview', 'altconvert.ui.ocr_tab', 'altconvert.ui.ocr_canvas', 'altconvert.ui.screen_ocr', 'altconvert.ui.onboarding', 'altconvert.ui.toast', 'altconvert.ui.tools_tab']
hiddenimports += collect_submodules('send2trash')
hiddenimports += collect_submodules('pdf2docx')
hiddenimports += collect_submodules('docx')


a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    datas=[('altconvert/locales', 'altconvert/locales')],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets', 'PySide6.QtWebEngineQuick', 'PySide6.QtPdf', 'PySide6.QtPdfWidgets', 'PySide6.QtQml', 'PySide6.QtQuick', 'PySide6.QtQuickWidgets', 'PySide6.Qt3DCore', 'PySide6.Qt3DRender', 'PySide6.Qt3DInput', 'PySide6.QtMultimedia', 'PySide6.QtMultimediaWidgets', 'PySide6.QtCharts', 'PySide6.QtDesigner', 'PySide6.QtHelp', 'PySide6.QtLocation', 'PySide6.QtPositioning', 'PySide6.QtSensors', 'PySide6.QtSerialPort', 'PySide6.QtSql', 'PySide6.QtTest', 'PySide6.QtWebSockets', 'PySide6.QtXml', 'tkinter', 'unittest', 'pydoc', 'doctest', 'pytest', 'matplotlib', 'scipy'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='AltConvert',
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
    version='assets/version_info.txt',
    icon=['assets/altconvert.ico'],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='AltConvert',
)
