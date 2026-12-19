# -*- mode: python ; coding: utf-8 -*-
"""Trimmed PyInstaller --onedir spec for FabThermSim standalone desktop builds."""

from __future__ import annotations

import os
from pathlib import Path
import re
import sys

# PyInstaller executes spec files with SPECPATH pointing to packaging/
SPEC_DIR = Path(SPECPATH).resolve()  # type: ignore[name-defined]
REPO_ROOT = SPEC_DIR.parent
SRC_DIR = REPO_ROOT / "src"
UPSTREAM_DIR = REPO_ROOT / "upstream" / "KiCad_Thermal_Sim"

sys.path.insert(0, str(REPO_ROOT / "scripts"))
import build_release_zip  # noqa: E402

VERSION = os.environ.get("FABTHERMSIM_VERSION", "").strip() or build_release_zip.read_project_version(
    REPO_ROOT / "pyproject.toml"
)
NATIVE_BIN_DIR = Path(
    os.environ.get("FABTHERMSIM_NATIVE_BIN", str(UPSTREAM_DIR / "native" / "bin"))
).resolve()

# Platform-specific native binary & application icon
if sys.platform.startswith("win"):
    NATIVE_BIN_NAME = "thermalsim_core.dll"
    ICON_PATH = REPO_ROOT / "assets" / "fabthermsim.ico"
elif sys.platform == "darwin":
    NATIVE_BIN_NAME = "libthermalsim_core.dylib"
    icns_candidate = SPEC_DIR / "fabthermsim.icns"
    ICON_PATH = icns_candidate if icns_candidate.is_file() else (REPO_ROOT / "assets" / "fabthermsim.png")
else:
    NATIVE_BIN_NAME = "libthermalsim_core.so"
    ICON_PATH = REPO_ROOT / "assets" / "fabthermsim.png"

# Runtime data files bundled into _internal/
datas = [
    (str(REPO_ROOT / "LICENSE"), "."),
    (str(REPO_ROOT / "assets" / "fabthermsim.png"), "assets"),
]
if sys.platform.startswith("win") and (REPO_ROOT / "assets" / "fabthermsim.ico").is_file():
    datas.append((str(REPO_ROOT / "assets" / "fabthermsim.ico"), "assets"))

demo_board = REPO_ROOT / "examples" / "demo_board.xml"
if demo_board.is_file():
    datas.append((str(demo_board), "examples"))

# Bundle exact runtime upstream Python modules (Strategy C unmodified submodule)
engine_dest = "engine/KiCad_Thermal_Sim"
for mod_name in build_release_zip._ENGINE_RUNTIME_PY_MODULES:
    mod_path = UPSTREAM_DIR / mod_name
    if mod_path.is_file():
        datas.append((str(mod_path), engine_dest))

for extra_name in ("LICENSE.txt", "ThermalSim_icon.png"):
    extra_path = UPSTREAM_DIR / extra_name
    if extra_path.is_file():
        datas.append((str(extra_path), engine_dest))

# Bundle native C++/OpenMP binary as a data file so ctypes loads it from native/bin/
# without PyInstaller relocating it out of upstream's expected relative path.
native_bin_path = NATIVE_BIN_DIR / NATIVE_BIN_NAME
if native_bin_path.is_file():
    datas.append((str(native_bin_path), f"{engine_dest}/native/bin"))
else:
    print(f"WARNING: Native binary not found at {native_bin_path}", file=sys.stderr)

hiddenimports = [
    # FabThermSim package
    "fabthermsim",
    "fabthermsim.__main__",
    "fabthermsim.api",
    "fabthermsim.board_adapter",
    "fabthermsim.board_canvas",
    "fabthermsim.board_view_model",
    "fabthermsim.cli",
    "fabthermsim.gui",
    "fabthermsim.pcbnew_shim",
    "fabthermsim.upstream_bridge",
    "fabthermsim.ipc2581",
    "fabthermsim.ipc2581.models",
    "fabthermsim.ipc2581.parser",
    "fabthermsim.ipc2581.primitives",
    "fabthermsim.ipc2581.stackup",
    # GUI & plotting runtime
    "wx",
    "wx.adv",
    "numpy",
    "numpy.ma",
    "matplotlib",
    "matplotlib.pyplot",
    "matplotlib.colors",
    "matplotlib.patches",
    "matplotlib.backends.backend_agg",
    "PIL",
    "PIL.Image",
    "PIL.PngImagePlugin",
    # Minimal fontTools subset required by matplotlib.dviread (imported by textpath)
    "fontTools",
    "fontTools.agl",
    "fontTools.misc",
    "fontTools.misc.loggingTools",
    "fontTools.misc.textTools",
    # Stdlib modules dynamically imported by upstream engine (.py files in datas)
    "base64",
    "concurrent.futures",
    "csv",
    "glob",
    "gzip",
    "html",
    "http.server",
    "mimetypes",
    "secrets",
    "webbrowser",
    "xml.etree.ElementTree",
    "zipfile",
]

excludes = [
    # Unused wxPython subpackages
    "wx.html",
    "wx.html2",
    "wx.media",
    "wx.richtext",
    "wx.stc",
    "wx.glcanvas",
    "wx.dataview",
    "wx.grid",
    "wx.xrc",
    "wx.ribbon",
    "wx.propgrid",
    "wx.aui",
    "wx.xml",
    "wx.py",
    "wx.lib.plot",
    "wx.lib.agw",
    # Unused GUI toolkits & Matplotlib backends
    "tkinter",
    "_tkinter",
    "PyQt5",
    "PyQt6",
    "PySide2",
    "PySide6",
    "gi",
    "cairo",
    "mpl_toolkits",
    "matplotlib.tests",
    "matplotlib.backends.backend_qt",
    "matplotlib.backends.backend_qtagg",
    "matplotlib.backends.backend_qt5agg",
    "matplotlib.backends.backend_qtcairo",
    "matplotlib.backends.backend_tkagg",
    "matplotlib.backends.backend_tkcairo",
    "matplotlib.backends.backend_gtk3agg",
    "matplotlib.backends.backend_gtk3cairo",
    "matplotlib.backends.backend_gtk4agg",
    "matplotlib.backends.backend_gtk4cairo",
    "matplotlib.backends.backend_wx",
    "matplotlib.backends.backend_wxagg",
    "matplotlib.backends.backend_wxcairo",
    "matplotlib.backends.backend_pdf",
    "matplotlib.backends.backend_ps",
    "matplotlib.backends.backend_svg",
    "matplotlib.backends.backend_webagg",
    "matplotlib.backends.backend_nbagg",
    "matplotlib.backends.backend_macosx",
    # Heavy unused fontTools subpackages (keep fontTools.agl & fontTools.misc)
    "fontTools.ttLib",
    "fontTools.subset",
    "fontTools.varLib",
    "fontTools.ufoLib",
    "fontTools.feaLib",
    "fontTools.cffLib",
    "fontTools.otlLib",
    "fontTools.pens",
    "fontTools.cu2qu",
    "fontTools.designspaceLib",
    "fontTools.mtiLib",
    "fontTools.svgLib",
    "fontTools.t1Lib",
    "fontTools.unicodedata",
    "fontTools.voltLib",
    "fontTools.colorLib",
    "fontTools.merge",
    "fontTools.qu2cu",
    "fontTools.encodings",
    "fontTools.afmLib",
    "fontTools.ttx",
    # Unused scientific / dev / test bloat
    "scipy",
    "numba",
    "pytest",
    "pygments",
    "coverage",
    "IPython",
    "jupyter",
    "pydoc",
    "doctest",
    "lib2to3",
    "numpy.tests",
    "numpy.testing",
    "numpy.f2py",
]

a = Analysis(
    [str(SPEC_DIR / "app_entry.py")],
    pathex=[str(SRC_DIR)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

# ---------------------------------------------------------------------------
# Post-Analysis trimming: remove unused locales, fonts, sample data & wx libs
# ---------------------------------------------------------------------------
_KEEP_LOCALES = {"en", "de"}
_DROP_WX_BIN_RE = re.compile(
    r"(wxmsw\d+u?_|libwx_(?:gtk3u|osx_cocoau)_)"
    r"(html|webview|media|richtext|stc|gl|xrc|ribbon|propgrid|aui)\b",
    re.IGNORECASE,
)
_DROP_EXTRA_BIN_RE = re.compile(
    r"(libwebkit2gtk|libjavascriptcoregtk|libgstreamer)",
    re.IGNORECASE,
)


def _should_keep_data(dest: str) -> bool:
    norm = dest.replace("\\", "/")
    # Keep only English & German wx locales
    if norm.startswith("wx/locale/"):
        parts = norm.split("/")
        if len(parts) >= 3:
            lang = parts[2].split("_")[0].lower()
            if lang not in _KEEP_LOCALES:
                return False
    # Trim Matplotlib sample data, unused toolbar images, and non-DejaVuSans fonts
    if norm.startswith("matplotlib/mpl-data/sample_data/"):
        return False
    if norm.startswith("matplotlib/mpl-data/images/"):
        return False
    if norm.startswith("matplotlib/mpl-data/fonts/"):
        base = norm.rsplit("/", 1)[-1]
        if base.startswith(("DejaVuSans", "LastResortHE-Regular")) and base.endswith(".ttf"):
            return True
        if base.endswith((".ttf", ".otf", ".afm")):
            return False
    return True


def _should_keep_binary(dest: str) -> bool:
    base = dest.replace("\\", "/").rsplit("/", 1)[-1]
    if _DROP_WX_BIN_RE.search(base):
        return False
    if _DROP_EXTRA_BIN_RE.search(base):
        return False
    return True


a.datas = [entry for entry in a.datas if _should_keep_data(entry[0])]
a.binaries = [entry for entry in a.binaries if _should_keep_binary(entry[0])]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="FabThermSim",
    debug=False,
    bootloader_ignore_signals=False,
    strip=(sys.platform != "win32"),
    upx=False,
    console=False,
    disable_windowed_traceback=True,
    icon=str(ICON_PATH) if ICON_PATH.is_file() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=(sys.platform != "win32"),
    upx=False,
    name="FabThermSim",
)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="FabThermSim.app",
        icon=str(ICON_PATH) if ICON_PATH.is_file() else None,
        bundle_identifier="io.github.poealex.fabthermsim",
        info_plist={
            "CFBundleDisplayName": "FabThermSim",
            "CFBundleName": "FabThermSim",
            "CFBundleShortVersionString": VERSION,
            "CFBundleVersion": VERSION,
            "NSHighResolutionCapable": True,
            "CFBundleDocumentTypes": [
                {
                    "CFBundleTypeName": "IPC-2581 Board File",
                    "CFBundleTypeRole": "Viewer",
                    "CFBundleTypeExtensions": ["xml", "cvg", "zip", "ipc2581", "ipc"],
                }
            ],
        },
    )
