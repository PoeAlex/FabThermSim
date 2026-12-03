"""Bridge to the unmodified ``upstream/KiCad_Thermal_Sim`` git submodule.

This module safely initializes ``pcbnew`` compatibility (installing the shim
when KiCad's native ``pcbnew`` is absent, and wrapping ``LoadBoard`` to accept
IPC-2581 ``.xml`` / ``.cvg`` / ``.zip`` files in all modes), patches
``stackup_parser.parse_stackup_from_board_file`` in memory for
``IPC2581Board`` instances, and exposes upstream solver, API, report, and GUI
modules without modifying anything inside ``upstream/KiCad_Thermal_Sim``.
"""

from __future__ import annotations

import importlib
import os
from pathlib import Path
import subprocess
import sys
from types import ModuleType
from typing import Any, Dict, Optional, Sequence, Tuple, Union

from . import pcbnew_shim
from .board_adapter import IPC2581Board, adapt_document_to_board
from .ipc2581 import IPC2581Document, parse_ipc2581


IPC2581_EXTENSIONS = frozenset({".xml", ".cvg", ".zip", ".ipc2581", ".ipc"})

_PKG_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _PKG_DIR.parent.parent
_UPSTREAM_PKG = "KiCad_Thermal_Sim"


def _resolve_upstream_parent() -> Path:
    """Locate the parent directory containing the ``KiCad_Thermal_Sim`` engine.

    Supports both the flat runtime release layout
    (``<root>/fabthermsim/`` + ``<root>/engine/KiCad_Thermal_Sim/``) and the
    development repository layout
    (``<repo>/src/fabthermsim/`` + ``<repo>/upstream/KiCad_Thermal_Sim/``).
    """
    candidates = (
        _PKG_DIR.parent / "engine",
        _PKG_DIR.parent / "upstream",
        _REPO_ROOT / "upstream",
        _REPO_ROOT / "engine",
    )
    for parent in candidates:
        pkg_dir = parent / _UPSTREAM_PKG
        if pkg_dir.is_dir() and (pkg_dir / "__init__.py").is_file():
            return parent
    return _REPO_ROOT / "upstream"


_UPSTREAM_PARENT = _resolve_upstream_parent()
_UPSTREAM_DIR = _UPSTREAM_PARENT / _UPSTREAM_PKG

_INITIALIZED = False
_STACKUP_PATCHED = False
_LOADER_REGISTERED = False


def get_upstream_dir() -> Path:
    """Return the resolved path to the bundled ``KiCad_Thermal_Sim`` package."""
    return _UPSTREAM_DIR


def is_ipc2581_path(path: Union[str, Path]) -> bool:
    """Return ``True`` if ``path`` has an IPC-2581 file extension.

    Parameters
    ----------
    path : str or pathlib.Path
        Candidate board file path.

    Returns
    -------
    bool
        ``True`` for ``.xml``, ``.cvg``, ``.zip``, ``.ipc2581``, or ``.ipc``.
    """
    return Path(str(path)).suffix.lower() in IPC2581_EXTENSIONS


def _load_ipc2581_board(path_str: str) -> IPC2581Board:
    """Internal ``pcbnew.LoadBoard`` handler for IPC-2581 paths."""
    doc = parse_ipc2581(path_str)
    return adapt_document_to_board(doc)


def ensure_pcbnew_shim(force: bool = False) -> ModuleType:
    """Ensure ``pcbnew`` is importable and dispatches IPC-2581 files.

    Parameters
    ----------
    force : bool, optional
        If ``True``, install the pure-Python ``pcbnew`` compatibility shim even
        when KiCad's native ``pcbnew`` is installed.

    Returns
    -------
    types.ModuleType
        The active ``pcbnew`` module.
    """
    global _LOADER_REGISTERED
    if not _LOADER_REGISTERED:
        pcbnew_shim.register_board_loader(is_ipc2581_path, _load_ipc2581_board)
        _LOADER_REGISTERED = True
    return pcbnew_shim.ensure_pcbnew_shim(force=force)


def _patch_stackup_parser_in_memory() -> None:
    """Wrap ``stackup_parser.parse_stackup_from_board_file`` for ``IPC2581Board``."""
    global _STACKUP_PATCHED
    stackup_mod = importlib.import_module(f"{_UPSTREAM_PKG}.stackup_parser")
    if getattr(stackup_mod, "_fabthermsim_patched", False):
        _STACKUP_PATCHED = True
        return

    orig_parse = stackup_mod.parse_stackup_from_board_file

    def _bridge_parse_stackup(board: Any) -> Dict[str, Any]:
        if hasattr(board, "get_stackup_info"):
            return board.get_stackup_info()
        return orig_parse(board)

    stackup_mod.parse_stackup_from_board_file = _bridge_parse_stackup
    stackup_mod._fabthermsim_orig_parse = orig_parse  # type: ignore[attr-defined]
    stackup_mod._fabthermsim_patched = True  # type: ignore[attr-defined]
    _STACKUP_PATCHED = True

    # Propagate wrapper to any already-loaded upstream modules that imported it by name
    for mod_suffix in ("headless_api", "thermal_plugin"):
        full_name = f"{_UPSTREAM_PKG}.{mod_suffix}"
        loaded = sys.modules.get(full_name)
        if loaded is not None and hasattr(loaded, "parse_stackup_from_board_file"):
            setattr(loaded, "parse_stackup_from_board_file", _bridge_parse_stackup)


def init_upstream(headless: bool = True, force_shim: bool = False) -> ModuleType:
    """Initialize ``pcbnew`` compatibility and import the upstream package.

    Parameters
    ----------
    headless : bool, optional
        If ``True`` (default), set ``THERMALSIM_HEADLESS=1`` before importing
        ``KiCad_Thermal_Sim`` so ``wx`` is not initialized prematurely.
    force_shim : bool, optional
        If ``True``, force installation of ``pcbnew_shim`` even if real KiCad
        ``pcbnew`` is installed.

    Returns
    -------
    types.ModuleType
        The imported ``KiCad_Thermal_Sim`` package module.
    """
    global _INITIALIZED, _UPSTREAM_PARENT, _UPSTREAM_DIR
    if not _UPSTREAM_DIR.is_dir():
        _UPSTREAM_PARENT = _resolve_upstream_parent()
        _UPSTREAM_DIR = _UPSTREAM_PARENT / _UPSTREAM_PKG
    if not _UPSTREAM_DIR.is_dir():
        raise FileNotFoundError(
            f"ThermalSim engine directory not found at '{_UPSTREAM_DIR}'. "
            "In a development checkout, run: git submodule update --init --recursive"
        )

    if headless:
        os.environ.setdefault("THERMALSIM_HEADLESS", "1")

    ensure_pcbnew_shim(force=force_shim)

    upstream_parent_str = str(_UPSTREAM_PARENT)
    if upstream_parent_str not in sys.path:
        sys.path.insert(0, upstream_parent_str)

    pkg = importlib.import_module(_UPSTREAM_PKG)
    _patch_stackup_parser_in_memory()
    _INITIALIZED = True
    return pkg


def get_upstream_module(submodule_name: str, *, headless: bool = True) -> ModuleType:
    """Import and return a submodule from ``upstream/KiCad_Thermal_Sim``.

    Parameters
    ----------
    submodule_name : str
        Submodule name (e.g., ``"headless_api"``, ``"gui_dialogs"``).
    headless : bool, optional
        Passed to :func:`init_upstream`.

    Returns
    -------
    types.ModuleType
        Imported upstream submodule.
    """
    init_upstream(headless=headless)
    mod = importlib.import_module(f"{_UPSTREAM_PKG}.{submodule_name}")
    _patch_stackup_parser_in_memory()
    return mod


def get_headless_api() -> ModuleType:
    """Return upstream ``KiCad_Thermal_Sim.headless_api``."""
    return get_upstream_module("headless_api")


def get_thermal_plugin() -> ModuleType:
    """Return upstream ``KiCad_Thermal_Sim.thermal_plugin`` (requires ``wx``)."""
    return get_upstream_module("thermal_plugin", headless=False)


def get_gui_dialogs() -> ModuleType:
    """Return upstream ``KiCad_Thermal_Sim.gui_dialogs`` (requires ``wx``)."""
    return get_upstream_module("gui_dialogs", headless=False)


def get_capabilities() -> ModuleType:
    """Return upstream ``KiCad_Thermal_Sim.capabilities``."""
    return get_upstream_module("capabilities")


def get_native_core() -> ModuleType:
    """Return upstream ``KiCad_Thermal_Sim.native_core``."""
    return get_upstream_module("native_core")


def get_geometry_mapper() -> ModuleType:
    """Return upstream ``KiCad_Thermal_Sim.geometry_mapper``."""
    return get_upstream_module("geometry_mapper")


def get_electrical_solver() -> ModuleType:
    """Return upstream ``KiCad_Thermal_Sim.electrical_solver``."""
    return get_upstream_module("electrical_solver")


def get_simulation_core() -> ModuleType:
    """Return upstream ``KiCad_Thermal_Sim.simulation_core``."""
    return get_upstream_module("simulation_core")


def get_visualization() -> ModuleType:
    """Return upstream ``KiCad_Thermal_Sim.visualization``."""
    return get_upstream_module("visualization")


def get_thermal_report() -> ModuleType:
    """Return upstream ``KiCad_Thermal_Sim.thermal_report``."""
    return get_upstream_module("thermal_report")


def get_stackup_parser() -> ModuleType:
    """Return upstream ``KiCad_Thermal_Sim.stackup_parser``."""
    return get_upstream_module("stackup_parser")


def load_board(
    board_or_path: Union[str, Path, IPC2581Document, IPC2581Board],
    heatsink_regions: Optional[Sequence[Union[Dict[str, Any], Tuple[float, float, float, float]]]] = None,
    stackup_override: Optional[Dict[str, Any]] = None,
    force_shim: bool = False,
) -> Any:
    """Load an IPC-2581 (or ``.kicad_pcb`` when KiCad is present) board object.

    Parameters
    ----------
    board_or_path : str or pathlib.Path or IPC2581Document or IPC2581Board
        Board file path, parsed ``IPC2581Document``, or existing ``IPC2581Board``.
    heatsink_regions : sequence, optional
        Programmatic heatsink rectangles ``{"x_mm", "y_mm", "width_mm", "height_mm"}``
        or ``(x_mm, y_mm, width_mm, height_mm)`` in KiCad Y-down board coordinates.
    stackup_override : dict, optional
        Optional overrides for ``board_thickness_mm``, ``copper_thickness_mm``,
        or ``dielectric_gaps_mm``.
    force_shim : bool, optional
        Force ``pcbnew_shim`` even if real KiCad ``pcbnew`` is installed.

    Returns
    -------
    IPC2581Board or pcbnew.BOARD
        Board object compatible with all ThermalSim solvers and APIs.
    """
    pcb = ensure_pcbnew_shim(force=force_shim)

    if isinstance(board_or_path, IPC2581Board):
        if heatsink_regions:
            for region in heatsink_regions:
                if isinstance(region, dict):
                    board_or_path.add_heatsink_region(
                        float(region["x_mm"]),
                        float(region["y_mm"]),
                        float(region["width_mm"]),
                        float(region["height_mm"]),
                    )
                else:
                    x_mm, y_mm, w_mm, h_mm = region
                    board_or_path.add_heatsink_region(
                        float(x_mm), float(y_mm), float(w_mm), float(h_mm)
                    )
        return board_or_path

    if isinstance(board_or_path, IPC2581Document):
        return adapt_document_to_board(
            board_or_path,
            heatsink_regions=heatsink_regions,
            stackup_override=stackup_override,
        )

    path_obj = Path(str(board_or_path))
    if not path_obj.exists():
        raise FileNotFoundError(f"Board file not found: {path_obj}")

    if is_ipc2581_path(path_obj):
        doc = parse_ipc2581(path_obj)
        return adapt_document_to_board(
            doc,
            heatsink_regions=heatsink_regions,
            stackup_override=stackup_override,
        )

    return pcb.LoadBoard(str(path_obj))


def _read_git_head_short(repo_dir: Path) -> str:
    """Return short git SHA for ``repo_dir``, or empty string if unavailable."""
    if not (repo_dir / ".git").exists():
        return ""
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(repo_dir),
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            return proc.stdout.strip()
    except OSError:
        pass
    return ""


def get_upstream_info() -> Dict[str, Any]:
    """Return version, commit, and runtime capability summary for the upstream submodule.

    Returns
    -------
    dict
        JSON-serializable dictionary describing upstream ThermalSim version,
        submodule git SHA, shim state, and native acceleration capabilities.
    """
    init_upstream(headless=True)
    caps = get_capabilities()
    hapi = get_headless_api()
    native = get_native_core()

    native_version: Optional[int] = None
    core_obj = getattr(native, "NATIVE_CORE", None)
    if core_obj is not None:
        try:
            native_version = int(core_obj.version)
        except Exception:
            native_version = None

    return {
        "upstream_dir": str(_UPSTREAM_DIR),
        "plugin_version": str(getattr(hapi, "PLUGIN_VERSION", "unknown")),
        "schema_version": str(getattr(hapi, "SCHEMA_VERSION", "unknown")),
        "git_commit": _read_git_head_short(_UPSTREAM_DIR),
        "pcbnew_shim_active": pcbnew_shim.is_shim_active(),
        "capabilities": {
            "has_numpy": bool(getattr(caps, "HAS_NUMPY", False)),
            "has_scipy": bool(getattr(caps, "HAS_SCIPY", False)),
            "has_matplotlib": bool(getattr(caps, "HAS_MATPLOTLIB", False)),
            "has_wx": bool(getattr(caps, "HAS_WX", False)),
            "has_libs": bool(getattr(caps, "HAS_LIBS", False)),
            "has_native_core": bool(getattr(caps, "HAS_NATIVE_CORE", False)),
            "has_native_mg": bool(getattr(caps, "HAS_NATIVE_MG", False)),
            "has_native_compact": bool(getattr(caps, "HAS_NATIVE_COMPACT", False)),
            "has_native_pcg": bool(getattr(caps, "HAS_NATIVE_PCG", False)),
            "native_core_version": native_version,
        },
    }


_LAZY_MODULE_GETTERS = {
    "headless_api": get_headless_api,
    "thermal_plugin": get_thermal_plugin,
    "gui_dialogs": get_gui_dialogs,
    "capabilities": get_capabilities,
    "native_core": get_native_core,
    "geometry_mapper": get_geometry_mapper,
    "electrical_solver": get_electrical_solver,
    "simulation_core": get_simulation_core,
    "visualization": get_visualization,
    "thermal_report": get_thermal_report,
    "stackup_parser": get_stackup_parser,
}


def __getattr__(name: str) -> Any:
    getter = _LAZY_MODULE_GETTERS.get(name)
    if getter is not None:
        return getter()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "IPC2581_EXTENSIONS",
    "get_upstream_dir",
    "is_ipc2581_path",
    "ensure_pcbnew_shim",
    "init_upstream",
    "get_upstream_module",
    "get_headless_api",
    "get_thermal_plugin",
    "get_gui_dialogs",
    "get_capabilities",
    "get_native_core",
    "get_geometry_mapper",
    "get_electrical_solver",
    "get_simulation_core",
    "get_visualization",
    "get_thermal_report",
    "get_stackup_parser",
    "load_board",
    "get_upstream_info",
]
