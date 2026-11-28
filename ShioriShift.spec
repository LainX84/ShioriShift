# -*- mode: python ; coding: utf-8 -*-
# Build:  pyinstaller ShioriShift.spec   (oppure / or: build.ps1 · GitHub Actions: .github/workflows/release.yml)
# Windows / Linux -> dist/ShioriShift/ (cartella portabile / portable folder)
# macOS           -> dist/ShioriShift.app
import re
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

VERSION = re.search(r'__version__\s*=\s*"([^"]+)"', Path(SPECPATH, "app", "__init__.py").read_text(encoding="utf-8")).group(1)
MAC = sys.platform == "darwin"
# Su macOS PyInstaller converte il PNG in .icns (serve Pillow nell'ambiente di build).
ICON = "app/resources/icon.png" if MAC else "app/resources/icon.ico"

a = Analysis(
    ["ShioriShift.pyw"],
    pathex=["."],
    binaries=[],
    datas=[
        ("app/resources", "app/resources"),
        ("LLM/README.md", "LLM"),
        ("example", "example"),
        ("LICENSE", "."),
    ],
    hiddenimports=collect_submodules("app") + ["lxml.etree", "lxml._elementpath"],
    excludes=["tkinter", "matplotlib", "numpy", "PIL"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="ShioriShift", console=False, upx=False, icon=ICON)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="ShioriShift")

if MAC:
    app = BUNDLE(
        coll,
        name="ShioriShift.app",
        icon=ICON,
        bundle_identifier="io.github.lainx84.shiorishift",
        version=VERSION,
        info_plist={
            "CFBundleDisplayName": "ShioriShift",
            "CFBundleShortVersionString": VERSION,
            "NSHighResolutionCapable": True,
            "NSRequiresAquaSystemAppearance": False,  # segue il tema chiaro/scuro di sistema
            "LSApplicationCategoryType": "public.app-category.productivity",
            "CFBundleDocumentTypes": [{"CFBundleTypeName": "EPUB", "CFBundleTypeRole": "Viewer",
                                       "LSItemContentTypes": ["org.idpf.epub-container"]}],
        },
    )
