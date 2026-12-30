"""Bridge to the unmodified ``upstream/KiCad_Thermal_Sim`` git submodule.

This module safely initializes ``pcbnew`` compatibility (installing the shim
when KiCad's native ``pcbnew`` is absent, and wrapping ``LoadBoard`` to accept
IPC-2581 ``.xml`` / ``.cvg`` / ``.zip`` files in all modes), patches
``stackup_parser.parse_stackup_from_board_file`` in memory for
``IPC2581Board`` instances, and exposes upstream solver, API, report, and GUI
modules without modifying anything inside ``upstream/KiCad_Thermal_Sim``.
"""

from __future__ import annotations

import functools
import html
import importlib
import inspect
import os
from pathlib import Path
import subprocess
import sys
import threading
from types import ModuleType
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union
import weakref

import numpy as np

from . import pcbnew_shim
from .board_adapter import IPC2581Board, _normalize_heatsink_side, adapt_document_to_board
from .ipc2581 import IPC2581Document, parse_ipc2581


IPC2581_EXTENSIONS = frozenset({".xml", ".cvg", ".zip", ".ipc2581", ".ipc"})

_PKG_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _PKG_DIR.parent.parent
_UPSTREAM_PKG = "KiCad_Thermal_Sim"


def _resolve_upstream_parent() -> Path:
    """Locate the parent directory containing the ``KiCad_Thermal_Sim`` engine.

    Supports PyInstaller frozen bundles, the flat runtime release layout
    (``<root>/fabthermsim/`` + ``<root>/engine/KiCad_Thermal_Sim/``), and the
    development repository layout
    (``<repo>/src/fabthermsim/`` + ``<repo>/upstream/KiCad_Thermal_Sim/``).
    """
    candidates_list: List[Path] = []
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates_list.append(Path(meipass) / "engine")
        exe_dir = Path(sys.executable).resolve().parent
        candidates_list.append(exe_dir / "_internal" / "engine")
        candidates_list.append(exe_dir / "engine")

    candidates_list.extend(
        (
            _PKG_DIR.parent / "engine",
            _PKG_DIR.parent / "upstream",
            _REPO_ROOT / "upstream",
            _REPO_ROOT / "engine",
        )
    )
    for parent in candidates_list:
        pkg_dir = parent / _UPSTREAM_PKG
        if pkg_dir.is_dir() and (pkg_dir / "__init__.py").is_file():
            return parent
    return _REPO_ROOT / "upstream"


_UPSTREAM_PARENT = _resolve_upstream_parent()
_UPSTREAM_DIR = _UPSTREAM_PARENT / _UPSTREAM_PKG

_INITIALIZED = False
_STACKUP_PATCHED = False
_GEOMETRY_PATCHED = False
_HEATSINK_SIDE_PATCHED = False
_LOADER_REGISTERED = False

# Weak-ref registry of Z-flipped thermal operators/matrices:
# id(op) -> (weakref.ref(op), (layer_count, rows, cols, H_map_or_None, pad_cap_cell, cap_already_flipped))
_FLIPPED_OPERATORS: Dict[
    int, Tuple[weakref.ref, Tuple[int, int, int, Optional[np.ndarray], float, bool]]
] = {}
_FLIPPED_OPERATORS_LOCK = threading.Lock()
_HEATSINK_SIDE_TLS = threading.local()


def normalize_heatsink_side(value: Any = None) -> str:
    """Validate and normalize heatsink mounting side (``'bottom'`` or ``'top'``).

    Parameters
    ----------
    value : str or None, optional
        Desired heatsink side. ``None`` or empty string defaults to ``"bottom"``.

    Returns
    -------
    str
        Canonical ``"bottom"`` or ``"top"``.
    """
    return _normalize_heatsink_side(value)


def _mark_flipped_operator(
    op: Any,
    meta: Tuple[int, int, int, Optional[np.ndarray], float, bool],
) -> None:
    """Register ``op`` as Z-flipped (layer index 0 <-> L-1) for thermal solves."""
    if op is None:
        return
    oid = id(op)

    def _cleanup(_ref: Any, _oid: int = oid) -> None:
        with _FLIPPED_OPERATORS_LOCK:
            entry = _FLIPPED_OPERATORS.get(_oid)
            if entry is not None and entry[0] is _ref:
                _FLIPPED_OPERATORS.pop(_oid, None)

    with _FLIPPED_OPERATORS_LOCK:
        _FLIPPED_OPERATORS[oid] = (weakref.ref(op, _cleanup), meta)


def _get_flipped_operator_meta(
    op: Any,
) -> Optional[Tuple[int, int, int, Optional[np.ndarray], float, bool]]:
    """Return Z-flip metadata for ``op`` if built with ``heatsink_side='top'``."""
    if op is None:
        return None
    with _FLIPPED_OPERATORS_LOCK:
        entry = _FLIPPED_OPERATORS.get(id(op))
        if entry is None:
            return None
        ref, meta = entry
        if ref() is not op:
            return None
        return meta


def _push_active_heatsink_side(side: str) -> None:
    stack = getattr(_HEATSINK_SIDE_TLS, "side_stack", None)
    if stack is None:
        stack = []
        _HEATSINK_SIDE_TLS.side_stack = stack
    stack.append(side)


def _pop_active_heatsink_side() -> None:
    stack = getattr(_HEATSINK_SIDE_TLS, "side_stack", None)
    if stack:
        stack.pop()


def _get_active_heatsink_side() -> str:
    stack = getattr(_HEATSINK_SIDE_TLS, "side_stack", None)
    if stack:
        return str(stack[-1])
    return "bottom"


def _get_solve_depth() -> int:
    return int(getattr(_HEATSINK_SIDE_TLS, "solve_depth", 0))


def _set_solve_depth(depth: int) -> None:
    _HEATSINK_SIDE_TLS.solve_depth = depth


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


def _extract_eco1_drawing_polygons_mm(
    drawing: Any,
) -> List[Tuple[np.ndarray, List[np.ndarray]]]:
    """Extract polygon outlines (and optional holes) in Y-down mm from an Eco1 drawing."""
    poly_pts = getattr(drawing, "heatsink_polygon_mm", None)
    if poly_pts is not None and len(poly_pts) >= 3:
        arr = np.asarray(poly_pts, dtype=np.float64)
        if arr.ndim == 2 and arr.shape[0] >= 3 and arr.shape[1] >= 2:
            return [(arr[:, :2], [])]

    get_poly = getattr(drawing, "GetPolyShape", None)
    if callable(get_poly):
        try:
            poly_set = get_poly()
            outline_count = int(poly_set.OutlineCount()) if poly_set is not None else 0
        except Exception:
            poly_set = None
            outline_count = 0
        if outline_count > 0:
            extracted: List[Tuple[np.ndarray, List[np.ndarray]]] = []
            for o_idx in range(outline_count):
                try:
                    chain = poly_set.Outline(o_idx)
                    p_count = int(chain.PointCount())
                    if p_count < 3:
                        continue
                    outer = np.asarray(
                        [
                            (float(chain.CPoint(i).x) * 1e-6, float(chain.CPoint(i).y) * 1e-6)
                            for i in range(p_count)
                        ],
                        dtype=np.float64,
                    )
                    holes: List[np.ndarray] = []
                    try:
                        hole_count = int(poly_set.HoleCount(o_idx))
                    except Exception:
                        hole_count = 0
                    for h_idx in range(hole_count):
                        h_chain = poly_set.Hole(o_idx, h_idx)
                        h_count = int(h_chain.PointCount())
                        if h_count >= 3:
                            holes.append(
                                np.asarray(
                                    [
                                        (
                                            float(h_chain.CPoint(i).x) * 1e-6,
                                            float(h_chain.CPoint(i).y) * 1e-6,
                                        )
                                        for i in range(h_count)
                                    ],
                                    dtype=np.float64,
                                )
                            )
                    extracted.append((outer, holes))
                except Exception:
                    continue
            if extracted:
                return extracted
    return []


def _resolve_board_eco1_id(board: Any, geom_mod: ModuleType) -> int:
    """Resolve the active ``Eco1_User`` layer ID for ``board``."""
    pcb = getattr(geom_mod, "pcbnew", None) or sys.modules.get("pcbnew") or pcbnew_shim
    default_id = int(getattr(pcb, "Eco1_User", pcbnew_shim.Eco1_User))
    return int(getattr(board, "_eco1_id", default_id))


def _board_has_polygon_heatsinks(board: Any, eco1_id: int) -> bool:
    """Return True if ``board`` has any polygon drawings on ``User.Eco1``."""
    if board is None or not hasattr(board, "GetDrawings"):
        return False
    try:
        drawings = list(board.GetDrawings())
    except Exception:
        return False
    for drawing in drawings:
        try:
            if int(drawing.GetLayer()) != eco1_id:
                continue
            if _extract_eco1_drawing_polygons_mm(drawing):
                return True
        except Exception:
            continue
    return False


def _rebuild_polygon_heatsink_mask(
    geom_mod: ModuleType,
    state: Any,
    board: Any,
    eco1_id: int,
) -> None:
    """Rebuild ``state.heatsink_mask`` with exact scanline rasterization for Eco1 polygons."""
    if state.rows <= 0 or state.cols <= 0 or state.res <= 0.0:
        return

    state.heatsink_mask = np.zeros((state.rows, state.cols), dtype=bool)

    # 1. Preserve Eco1 zone handling identically to upstream geometry_mapper
    try:
        zones = list(board.Zones() if hasattr(board, "Zones") else board.GetZones())
    except Exception:
        zones = []
    for zone in zones:
        try:
            if hasattr(zone, "GetLayerSet") and zone.GetLayerSet().Contains(eco1_id):
                geom_mod._state_fill_heatsink(state, zone.GetBoundingBox())
        except Exception:
            continue

    # 2. Rasterize Eco1 drawings (exact scanline fill for polygons, bbox fill for rects)
    try:
        drawings = list(board.GetDrawings() if hasattr(board, "GetDrawings") else [])
    except Exception:
        drawings = []

    x_centers_mm = state.x_min + (np.arange(state.cols, dtype=np.float64) + 0.5) * state.res
    y_centers_mm = state.y_min + (np.arange(state.rows, dtype=np.float64) + 0.5) * state.res
    x_first = float(x_centers_mm[0])
    x_last = float(x_centers_mm[-1])
    y_first = float(y_centers_mm[0])
    y_last = float(y_centers_mm[-1])

    for drawing in drawings:
        try:
            if int(drawing.GetLayer()) != eco1_id:
                continue
        except Exception:
            continue

        polys = _extract_eco1_drawing_polygons_mm(drawing)
        if not polys:
            try:
                geom_mod._state_fill_heatsink(state, drawing.GetBoundingBox())
            except Exception:
                continue
            continue

        for outer_mm, holes_mm in polys:
            ox_min = float(np.min(outer_mm[:, 0]))
            ox_max = float(np.max(outer_mm[:, 0]))
            oy_min = float(np.min(outer_mm[:, 1]))
            oy_max = float(np.max(outer_mm[:, 1]))
            if ox_max < x_first or ox_min > x_last or oy_max < y_first or oy_min > y_last:
                continue

            rs_o = int(np.searchsorted(y_centers_mm, oy_min, side="left"))
            re_o = int(np.searchsorted(y_centers_mm, oy_max, side="right"))
            cs_o = int(np.searchsorted(x_centers_mm, ox_min, side="left"))
            ce_o = int(np.searchsorted(x_centers_mm, ox_max, side="right"))
            if rs_o >= re_o or cs_o >= ce_o:
                continue
            if state.area_mask is not None and not np.any(state.area_mask[rs_o:re_o, cs_o:ce_o]):
                continue

            x_local = x_centers_mm[cs_o:ce_o]
            y_local = y_centers_mm[rs_o:re_o]
            inside = np.zeros((re_o - rs_o, ce_o - cs_o), dtype=bool)
            geom_mod._scanline_fill_polygon(inside, x_local, y_local, outer_mm, True)
            for hole_mm in holes_mm:
                if len(hole_mm) >= 3:
                    geom_mod._scanline_fill_polygon(inside, x_local, y_local, hole_mm, False)
            if state.area_mask is not None:
                inside &= state.area_mask[rs_o:re_o, cs_o:ce_o]
            state.heatsink_mask[rs_o:re_o, cs_o:ce_o] |= inside

    board_fraction = getattr(state, "board_fraction", None)
    if board_fraction is not None:
        state.heatsink_mask = np.minimum(state.heatsink_mask, board_fraction)


def _patch_geometry_mapper_in_memory() -> None:
    """Wrap ``geometry_mapper.build_geometry_state`` for exact polygon heatsink masks."""
    global _GEOMETRY_PATCHED
    geom_mod = importlib.import_module(f"{_UPSTREAM_PKG}.geometry_mapper")
    if getattr(geom_mod, "_fabthermsim_heatsink_patched", False):
        wrapper_fn = geom_mod.build_geometry_state
        orig_build = getattr(geom_mod, "_fabthermsim_orig_build_geometry_state", None)
    else:
        orig_build = geom_mod.build_geometry_state
        orig_sig = inspect.signature(orig_build)

        @functools.wraps(orig_build)
        def _bridge_build_geometry_state(*args: Any, **kwargs: Any) -> Any:
            state = orig_build(*args, **kwargs)
            try:
                bound = orig_sig.bind_partial(*args, **kwargs)
                board = bound.arguments.get("board")
                settings = bound.arguments.get("settings") or {}
            except Exception:
                board = kwargs.get("board", args[0] if len(args) > 0 else None)
                settings = kwargs.get("settings", args[7] if len(args) > 7 else {}) or {}

            if isinstance(settings, dict) and settings.get("use_heatsink"):
                eco1_id = _resolve_board_eco1_id(board, geom_mod)
                if _board_has_polygon_heatsinks(board, eco1_id):
                    _rebuild_polygon_heatsink_mask(geom_mod, state, board, eco1_id)
            return state

        _bridge_build_geometry_state._fabthermsim_heatsink_wrapper = True  # type: ignore[attr-defined]
        geom_mod.build_geometry_state = _bridge_build_geometry_state
        geom_mod._fabthermsim_orig_build_geometry_state = orig_build  # type: ignore[attr-defined]
        geom_mod._fabthermsim_heatsink_patched = True  # type: ignore[attr-defined]
        wrapper_fn = _bridge_build_geometry_state

    _GEOMETRY_PATCHED = True

    # Propagate wrapper to any already-loaded upstream modules that imported it by name
    for mod_suffix in ("headless_api", "thermal_plugin", "visualization"):
        full_name = f"{_UPSTREAM_PKG}.{mod_suffix}"
        loaded = sys.modules.get(full_name)
        if loaded is not None and hasattr(loaded, "build_geometry_state"):
            current = getattr(loaded, "build_geometry_state")
            if current is orig_build or not getattr(current, "_fabthermsim_heatsink_wrapper", False):
                setattr(loaded, "build_geometry_state", wrapper_fn)


def _swap_convection_settings(
    settings: Optional[Dict[str, Any]],
    layer_count: int = 1,
) -> Dict[str, Any]:
    """Return a shallow copy of ``settings`` with ``h_conv``/``h_conv_bottom`` swapped and ``_barrels`` Z-flipped."""
    out = dict(settings or {})
    raw_top = out.get("h_conv", 10.0)
    h_top = max(0.0, float(10.0 if raw_top is None else raw_top))
    raw_bot = out.get("h_conv_bottom")
    h_bot = h_top if raw_bot is None else max(0.0, float(raw_bot))
    out["h_conv"] = h_bot
    out["h_conv_bottom"] = h_top
    # Prevent nested builder calls (e.g. inside build_indexed_operator / build_compressed_system)
    # from Z-flipping a second time.
    out["heatsink_side"] = "bottom"
    if layer_count > 1 and out.get("_barrels") is not None:
        out["_barrels"] = _flip_z_barrels(out["_barrels"], layer_count)
    return out


def _flip_z_indices(
    indices: Any,
    layer_count: int,
    rows: int,
    cols: int,
) -> np.ndarray:
    """Mirror flat 3D node indices ``layer * (rows * cols) + pos_2d`` across Z."""
    idx_arr = np.asarray(indices, dtype=np.int64)
    if layer_count <= 1 or rows <= 0 or cols <= 0 or idx_arr.size == 0:
        return np.array(idx_arr, dtype=np.int64, copy=True)
    rc = rows * cols
    layer_idx = idx_arr // rc
    pos_2d = idx_arr % rc
    return np.ascontiguousarray((layer_count - 1 - layer_idx) * rc + pos_2d, dtype=np.int64)


def _flip_z_barrels(barrels: Any, layer_count: int) -> Any:
    """Mirror ``_barrels`` ``[pixel, z0, z1, cu_area, hole_area]`` layer spans across Z."""
    if barrels is None or layer_count <= 1:
        return barrels
    arr = np.array(barrels, dtype=np.float64, copy=True)
    if arr.ndim == 2 and arr.shape[0] > 0 and arr.shape[1] >= 3:
        z0 = arr[:, 1].copy()
        z1 = arr[:, 2].copy()
        arr[:, 1] = (layer_count - 1) - z1
        arr[:, 2] = (layer_count - 1) - z0
    return arr


def _flip_z_1d(vec: Any, layer_count: int, rows: int, cols: int) -> np.ndarray:
    """Reverse layer order (Z-axis mirror) of a flattened ``(L, rows, cols)`` vector."""
    arr = np.asarray(vec, dtype=np.float64)
    if layer_count <= 1:
        return np.ascontiguousarray(arr.reshape(-1), dtype=np.float64)
    return np.ascontiguousarray(
        arr.reshape((layer_count, rows, cols))[::-1], dtype=np.float64
    ).reshape(-1)


def _flip_z_power(power: Any, layer_count: int, rows: int, cols: int) -> Any:
    """Reverse layer indices of a dense array or ``SparsePowerVector``."""
    if power is None or layer_count <= 1:
        return power
    if isinstance(power, np.ndarray):
        return _flip_z_1d(power, layer_count, rows, cols)
    if hasattr(power, "indices") and hasattr(power, "values") and hasattr(power, "size"):
        flipped_indices = _flip_z_indices(power.indices, layer_count, rows, cols)
        return type(power)(
            indices=flipped_indices,
            values=np.array(power.values, dtype=np.float64, copy=True),
            size=int(power.size),
        )
    return _flip_z_1d(np.asarray(power, dtype=np.float64), layer_count, rows, cols)


def _flip_z_q_func(
    q_func: Optional[Callable[[float], np.ndarray]],
    layer_count: int,
    rows: int,
    cols: int,
) -> Optional[Callable[[float], np.ndarray]]:
    """Wrap a time-dependent ``Q_func(t)`` (plus ``breakpoints``/``step_average``) in Z-reversed order."""
    if q_func is None or layer_count <= 1:
        return q_func

    def _flipped_q_func(t: float) -> np.ndarray:
        return _flip_z_1d(q_func(t), layer_count, rows, cols)

    if hasattr(q_func, "breakpoints"):
        _flipped_q_func.breakpoints = getattr(q_func, "breakpoints")  # type: ignore[attr-defined]
    orig_step_avg = getattr(q_func, "step_average", None)
    if callable(orig_step_avg):
        def _flipped_step_average(t0: float, t1: float) -> np.ndarray:
            return _flip_z_1d(orig_step_avg(t0, t1), layer_count, rows, cols)

        _flipped_q_func.step_average = _flipped_step_average  # type: ignore[attr-defined]
    return _flipped_q_func


def _flip_z_capacity(
    C: Any,
    layer_count: int,
    rows: int,
    cols: int,
    H_map: Optional[np.ndarray],
    pad_cap_cell: float,
) -> Any:
    """Reverse layer order of dense heat capacity ``C``, relocating thermal-pad capacity."""
    if C is None or layer_count <= 1:
        return C
    arr = np.array(C, dtype=np.float64, copy=True).reshape((layer_count, rows, cols))
    if pad_cap_cell > 0.0 and H_map is not None:
        h_arr = np.asarray(H_map, dtype=np.float64)
        delta = pad_cap_cell * h_arr
        arr[-1] -= delta
        arr[0] += delta
    return np.ascontiguousarray(arr[::-1], dtype=np.float64).reshape(-1)


def _flip_z_pad_contributions(
    pad_contributions: Sequence[Any],
    layer_count: int,
    rows: int,
    cols: int,
) -> List[Any]:
    """Return Z-mirrored copies of ``SparsePadContribution`` entries."""
    if layer_count <= 1:
        return list(pad_contributions)
    flipped: List[Any] = []
    for contrib in pad_contributions:
        flipped_indices = _flip_z_indices(contrib.indices, layer_count, rows, cols)
        flipped.append(type(contrib)(indices=flipped_indices, weights=contrib.weights))
    return flipped


def _flip_z_junction_couplings(
    junction_couplings: Sequence[Any],
    layer_count: int,
    rows: int,
    cols: int,
) -> List[Any]:
    """Return Z-mirrored copies of ``JunctionCoupling`` entries."""
    if layer_count <= 1:
        return list(junction_couplings)
    flipped: List[Any] = []
    for jc in junction_couplings:
        flipped_indices = _flip_z_indices(jc.indices, layer_count, rows, cols)
        flipped.append(
            type(jc)(
                indices=flipped_indices,
                weights=jc.weights,
                rth_jc_k_w=jc.rth_jc_k_w,
                name=getattr(jc, "name", ""),
            )
        )
    return flipped


def _flip_z_pad_probes(
    pad_probes: Sequence[Any],
    layer_count: int,
    rows: int,
    cols: int,
) -> List[Any]:
    """Return Z-mirrored copies of ``pad_probes`` entries."""
    if layer_count <= 1:
        return list(pad_probes)
    flipped: List[Any] = []
    for probe in pad_probes:
        if not isinstance(probe, (list, tuple)) or len(probe) < 2:
            flipped.append(probe)
            continue
        p_obj = probe[1]
        if hasattr(p_obj, "indices"):
            new_obj = _flip_z_pad_contributions([p_obj], layer_count, rows, cols)[0]
        else:
            new_obj = _flip_z_indices(p_obj, layer_count, rows, cols)
        new_probe = (probe[0], new_obj, *probe[2:])
        flipped.append(list(new_probe) if isinstance(probe, list) else new_probe)
    return flipped


class _FlippedThermalFeedback:
    """Proxy for ``ThermalFeedback`` that un-flips temperature before DC re-solve."""

    def __init__(self, orig_feedback: Any, layer_count: int, rows: int, cols: int) -> None:
        object.__setattr__(self, "_orig", orig_feedback)
        object.__setattr__(self, "_layer_count", int(layer_count))
        object.__setattr__(self, "_rows", int(rows))
        object.__setattr__(self, "_cols", int(cols))

    def update(self, temperature: np.ndarray) -> np.ndarray:
        orig = object.__getattribute__(self, "_orig")
        lc = object.__getattribute__(self, "_layer_count")
        rows = object.__getattribute__(self, "_rows")
        cols = object.__getattribute__(self, "_cols")
        t_arr = np.asarray(temperature, dtype=np.float64)
        t_unflipped = _flip_z_1d(t_arr, lc, rows, cols)
        if t_arr.ndim == 3:
            t_unflipped = t_unflipped.reshape((lc, rows, cols))
        delta_q = orig.update(t_unflipped)
        return _flip_z_1d(delta_q, lc, rows, cols)

    def __getattr__(self, name: str) -> Any:
        return getattr(object.__getattribute__(self, "_orig"), name)

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(object.__getattribute__(self, "_orig"), name, value)


def _unflip_solver_result(res: Any) -> Any:
    """Restore ``SolverResult.T``, ``T_peak``, and ``snapshot_stats`` back to normal Top->Bottom order."""
    if res is None:
        return None
    T_arr = getattr(res, "T", None)
    t_shape: Optional[Tuple[int, ...]] = None
    if T_arr is not None:
        t_np = np.asarray(T_arr)
        t_shape = t_np.shape
        if t_np.ndim == 3 and t_np.shape[0] > 1:
            res.T = np.ascontiguousarray(t_np[::-1])
    T_peak = getattr(res, "T_peak", None)
    if T_peak is not None:
        tp_np = np.asarray(T_peak)
        if tp_np.ndim == 3 and tp_np.shape[0] > 1:
            res.T_peak = np.ascontiguousarray(tp_np[::-1])
        elif tp_np.ndim == 1 and t_shape is not None and len(t_shape) == 3 and t_shape[0] > 1 and tp_np.size == int(np.prod(t_shape)):
            res.T_peak = np.ascontiguousarray(tp_np.reshape(t_shape)[::-1]).reshape(-1)
    snap_stats = getattr(res, "snapshot_stats", None)
    if isinstance(snap_stats, list):
        for entry in snap_stats:
            if isinstance(entry, dict) and "max_top" in entry and "max_bottom" in entry:
                entry["max_top"], entry["max_bottom"] = entry["max_bottom"], entry["max_top"]
    return res


def _resolve_heatsink_side_from_args(
    board_or_path: Any,
    settings_or_cfg: Any,
    cached_context: Optional[Dict[str, Any]] = None,
) -> str:
    """Resolve effective heatsink side from settings/config or board attribute."""
    if isinstance(settings_or_cfg, dict) and settings_or_cfg.get("heatsink_side") is not None:
        return normalize_heatsink_side(settings_or_cfg.get("heatsink_side"))
    if hasattr(board_or_path, "heatsink_side"):
        return normalize_heatsink_side(getattr(board_or_path, "heatsink_side"))
    if isinstance(cached_context, dict) and cached_context.get("board") is not None:
        return normalize_heatsink_side(getattr(cached_context["board"], "heatsink_side", "bottom"))
    return "bottom"


def _propagate_symbol(
    mod_names: Sequence[str],
    attr_name: str,
    orig_fn: Any,
    wrapper_fn: Any,
    *,
    orig_alias_attr: Optional[str] = None,
) -> None:
    """Update imported function aliases across already-loaded upstream submodules."""
    for mod_suffix in mod_names:
        loaded = sys.modules.get(f"{_UPSTREAM_PKG}.{mod_suffix}")
        if loaded is None:
            continue
        if hasattr(loaded, attr_name):
            current = getattr(loaded, attr_name)
            if current is orig_fn or not getattr(current, "_fabthermsim_side_wrapper", False):
                setattr(loaded, attr_name, wrapper_fn)
        if orig_alias_attr and hasattr(loaded, orig_alias_attr):
            alias_val = getattr(loaded, orig_alias_attr)
            if (
                alias_val is orig_fn
                or (
                    getattr(loaded, attr_name, None) is wrapper_fn
                    and not getattr(alias_val, "_fabthermsim_side_wrapper", False)
                )
            ):
                setattr(loaded, orig_alias_attr, wrapper_fn)


def _sync_thermal_solver_exports(
    ts_mod: ModuleType,
    mod_names: Sequence[str] = ("headless_api", "thermal_plugin", "indexed_grid"),
) -> None:
    """Propagate wrapped ``thermal_solver`` symbols to unpatched loaded modules."""
    exports = getattr(ts_mod, "_fabthermsim_wrapped_exports", None)
    if not exports:
        return
    target_names = [
        name
        for name in mod_names
        if (loaded := sys.modules.get(f"{_UPSTREAM_PKG}.{name}")) is not None
        and not getattr(loaded, "_fabthermsim_side_patched", False)
    ]
    if not target_names:
        return
    for attr_name, orig_fn, wrapper_fn, orig_alias_attr in exports:
        _propagate_symbol(
            target_names,
            attr_name,
            orig_fn,
            wrapper_fn,
            orig_alias_attr=orig_alias_attr,
        )


def _patch_thermal_solver_in_memory() -> None:
    """Wrap ``thermal_solver`` builders and solvers for exact Z-flipped top heatsinks."""
    ts_mod = importlib.import_module(f"{_UPSTREAM_PKG}.thermal_solver")
    if getattr(ts_mod, "_fabthermsim_side_patched", False):
        _sync_thermal_solver_exports(ts_mod)
        return

    wrapped_exports: List[Tuple[str, Any, Any, Optional[str]]] = []

    # 1. Operator & stiffness builders
    def _wrap_builder(orig_fn: Any, is_compact: bool) -> Any:
        orig_sig = inspect.signature(orig_fn)

        @functools.wraps(orig_fn)
        def _wrapped_builder(*args: Any, **kwargs: Any) -> Any:
            bound = orig_sig.bind(*args, **kwargs)
            bound.apply_defaults()
            settings = bound.arguments.get("settings")
            side = normalize_heatsink_side(
                settings.get("heatsink_side") if isinstance(settings, dict) else None
            )
            if side != "top":
                return orig_fn(*args, **kwargs)

            layer_count = int(bound.arguments["layer_count"])
            rows = int(bound.arguments["rows"])
            cols = int(bound.arguments["cols"])
            copper_mask = np.asarray(bound.arguments["copper_mask"])
            t_cu = np.asarray(bound.arguments["t_cu"])
            t_fr4_eff = np.asarray(bound.arguments["t_fr4_eff"])
            v_map = np.asarray(bound.arguments["V_map"])
            gap_m = bound.arguments["gap_m"]
            h_map = bound.arguments["H_map"]

            if layer_count > 1:
                bound.arguments["copper_mask"] = np.ascontiguousarray(copper_mask[::-1])
                bound.arguments["t_cu"] = np.ascontiguousarray(t_cu[::-1])
                bound.arguments["t_fr4_eff"] = np.ascontiguousarray(t_fr4_eff[::-1])
                if v_map.ndim == 3:
                    bound.arguments["V_map"] = np.ascontiguousarray(v_map[::-1])
                if gap_m is not None:
                    bound.arguments["gap_m"] = list(gap_m)[::-1]

            bound.arguments["settings"] = _swap_convection_settings(settings, layer_count=layer_count)

            res = orig_fn(*bound.args, **bound.kwargs)
            if res is None:
                return None
            op = res if is_compact else res[0]
            if is_compact:
                _mark_flipped_operator(op, (layer_count, rows, cols, None, 0.0, True))
            else:
                dx = float(bound.arguments["dx"])
                dy = float(bound.arguments["dy"])
                use_hs = bool(settings.get("use_heatsink", True)) if isinstance(settings, dict) else True
                pad_cap_areal = (
                    float(settings.get("pad_cap_areal", 0.0) or 0.0)
                    if isinstance(settings, dict)
                    else 0.0
                )
                pad_cap_cell = (pad_cap_areal * dx * dy) if (use_hs and pad_cap_areal > 0.0) else 0.0
                h_arr = (
                    np.asarray(h_map, dtype=np.float64)
                    if (pad_cap_cell > 0.0 and h_map is not None and np.any(h_map))
                    else None
                )
                _mark_flipped_operator(op, (layer_count, rows, cols, h_arr, pad_cap_cell, False))
            return res

        _wrapped_builder._fabthermsim_side_wrapper = True  # type: ignore[attr-defined]
        return _wrapped_builder

    def _wrap_compressed_system(orig_fn: Any) -> Any:
        orig_sig = inspect.signature(orig_fn)

        @functools.wraps(orig_fn)
        def _wrapped_compressed_system(*args: Any, **kwargs: Any) -> Any:
            bound = orig_sig.bind(*args, **kwargs)
            bound.apply_defaults()
            settings = bound.arguments.get("settings")
            side = normalize_heatsink_side(
                settings.get("heatsink_side") if isinstance(settings, dict) else None
            )
            if side != "top":
                return orig_fn(*args, **kwargs)

            layer_count = int(bound.arguments["layer_count"])
            rows = int(bound.arguments["rows"])
            cols = int(bound.arguments["cols"])
            copper_mask = np.asarray(bound.arguments["copper_mask"])
            t_cu = np.asarray(bound.arguments["t_cu"])
            t_fr4_eff = np.asarray(bound.arguments["t_fr4_eff"])
            v_map = np.asarray(bound.arguments["V_map"])
            gap_m = bound.arguments["gap_m"]

            if layer_count > 1:
                bound.arguments["copper_mask"] = np.ascontiguousarray(copper_mask[::-1])
                bound.arguments["t_cu"] = np.ascontiguousarray(t_cu[::-1])
                bound.arguments["t_fr4_eff"] = np.ascontiguousarray(t_fr4_eff[::-1])
                if v_map.ndim == 3:
                    bound.arguments["V_map"] = np.ascontiguousarray(v_map[::-1])
                if gap_m is not None:
                    bound.arguments["gap_m"] = list(gap_m)[::-1]

            bound.arguments["settings"] = _swap_convection_settings(settings, layer_count=layer_count)
            cap, op, rhs, losses = orig_fn(*bound.args, **bound.kwargs)
            _mark_flipped_operator(op, (layer_count, rows, cols, None, 0.0, True))
            return cap, op, rhs, losses

        _wrapped_compressed_system._fabthermsim_side_wrapper = True  # type: ignore[attr-defined]
        return _wrapped_compressed_system

    orig_build_compact = getattr(ts_mod, "build_compact_structured_operator", None)
    if orig_build_compact is not None:
        w_compact = _wrap_builder(orig_build_compact, is_compact=True)
        ts_mod.build_compact_structured_operator = w_compact
        wrapped_exports.append(
            ("build_compact_structured_operator", orig_build_compact, w_compact, None)
        )
        _propagate_symbol(
            ("headless_api", "thermal_plugin"),
            "build_compact_structured_operator",
            orig_build_compact,
            w_compact,
        )

    orig_build_structured = ts_mod.build_structured_operator
    w_structured = _wrap_builder(orig_build_structured, is_compact=False)
    ts_mod.build_structured_operator = w_structured
    wrapped_exports.append(
        (
            "build_structured_operator",
            orig_build_structured,
            w_structured,
            "_ORIG_BUILD_STRUCTURED_OPERATOR",
        )
    )
    _propagate_symbol(
        ("headless_api", "thermal_plugin"),
        "build_structured_operator",
        orig_build_structured,
        w_structured,
        orig_alias_attr="_ORIG_BUILD_STRUCTURED_OPERATOR",
    )

    orig_build_stiffness = ts_mod.build_stiffness_matrix
    w_stiffness = _wrap_builder(orig_build_stiffness, is_compact=False)
    ts_mod.build_stiffness_matrix = w_stiffness
    wrapped_exports.append(
        ("build_stiffness_matrix", orig_build_stiffness, w_stiffness, None)
    )
    _propagate_symbol(
        ("headless_api", "thermal_plugin"),
        "build_stiffness_matrix",
        orig_build_stiffness,
        w_stiffness,
    )

    # 2. Indexed grid builders (v0.6.2+)
    try:
        ig_mod = importlib.import_module(f"{_UPSTREAM_PKG}.indexed_grid")
    except ImportError:
        ig_mod = None
    if ig_mod is not None:
        orig_build_indexed = getattr(ig_mod, "build_indexed_operator", None)
        if orig_build_indexed is not None:
            w_indexed = _wrap_builder(orig_build_indexed, is_compact=True)
            ig_mod.build_indexed_operator = w_indexed
            wrapped_exports.append(
                ("build_indexed_operator", orig_build_indexed, w_indexed, None)
            )
            _propagate_symbol(
                ("headless_api", "thermal_plugin"),
                "build_indexed_operator",
                orig_build_indexed,
                w_indexed,
            )

        orig_build_compressed = getattr(ig_mod, "build_compressed_system", None)
        if orig_build_compressed is not None:
            w_compressed = _wrap_compressed_system(orig_build_compressed)
            ig_mod.build_compressed_system = w_compressed
            wrapped_exports.append(
                ("build_compressed_system", orig_build_compressed, w_compressed, None)
            )
            _propagate_symbol(
                ("headless_api", "thermal_plugin"),
                "build_compressed_system",
                orig_build_compressed,
                w_compressed,
            )

    # 3. Thermal solvers (matrix-free and sparse)
    def _wrap_solver(orig_fn: Any, *, op_param: str, has_capacity: bool, has_q_func: bool, has_snapshot: bool) -> Any:
        orig_sig = inspect.signature(orig_fn)

        @functools.wraps(orig_fn)
        def _wrapped_solver(*args: Any, **kwargs: Any) -> Any:
            bound = orig_sig.bind(*args, **kwargs)
            op = bound.arguments.get(op_param)
            meta = _get_flipped_operator_meta(op)
            depth = _get_solve_depth()
            if meta is None or depth > 0:
                return orig_fn(*args, **kwargs)

            layer_count, rows, cols, h_map_meta, pad_cap_cell, cap_already_flipped = meta
            if (
                has_capacity
                and not cap_already_flipped
                and "C" in bound.arguments
                and bound.arguments["C"] is not None
            ):
                bound.arguments["C"] = _flip_z_capacity(
                    bound.arguments["C"], layer_count, rows, cols, h_map_meta, pad_cap_cell
                )
            if "Q" in bound.arguments and bound.arguments["Q"] is not None:
                bound.arguments["Q"] = _flip_z_power(
                    bound.arguments["Q"], layer_count, rows, cols
                )
            if has_q_func and "Q_func" in bound.arguments and bound.arguments["Q_func"] is not None:
                bound.arguments["Q_func"] = _flip_z_q_func(
                    bound.arguments["Q_func"], layer_count, rows, cols
                )
            if "junction_couplings" in bound.arguments and bound.arguments["junction_couplings"]:
                bound.arguments["junction_couplings"] = _flip_z_junction_couplings(
                    bound.arguments["junction_couplings"], layer_count, rows, cols
                )
            if "pad_probes" in bound.arguments and bound.arguments["pad_probes"]:
                bound.arguments["pad_probes"] = _flip_z_pad_probes(
                    bound.arguments["pad_probes"], layer_count, rows, cols
                )
            if has_snapshot and "snapshot_callback" in bound.arguments:
                orig_snap_cb = bound.arguments["snapshot_callback"]
                if callable(orig_snap_cb):
                    def _unflipped_snap_cb(T_view: Any, t_elapsed: float, snap_idx: int) -> Any:
                        t_arr = np.asarray(T_view)
                        if t_arr.ndim == 3 and t_arr.shape[0] > 1:
                            t_arr = np.ascontiguousarray(t_arr[::-1])
                        return orig_snap_cb(t_arr, t_elapsed, snap_idx)

                    bound.arguments["snapshot_callback"] = _unflipped_snap_cb

            config_obj = bound.arguments.get("config")
            saved_junctions: List[Tuple[Any, Any]] = []
            saved_feedback: Any = None
            has_saved_feedback = False
            if config_obj is not None and layer_count > 1:
                junctions_list = getattr(config_obj, "junctions", None)
                if junctions_list:
                    for j_item in junctions_list:
                        if hasattr(j_item, "idx"):
                            saved_junctions.append((j_item, j_item.idx))
                            j_item.idx = _flip_z_indices(j_item.idx, layer_count, rows, cols)
                fb_obj = getattr(config_obj, "feedback", None)
                if fb_obj is not None:
                    saved_feedback = fb_obj
                    has_saved_feedback = True
                    config_obj.feedback = _FlippedThermalFeedback(fb_obj, layer_count, rows, cols)

            _set_solve_depth(depth + 1)
            try:
                res = orig_fn(*bound.args, **bound.kwargs)
            finally:
                _set_solve_depth(depth)
                for j_item, orig_idx in saved_junctions:
                    j_item.idx = orig_idx
                if has_saved_feedback:
                    config_obj.feedback = saved_feedback
            return _unflip_solver_result(res)

        _wrapped_solver._fabthermsim_side_wrapper = True  # type: ignore[attr-defined]
        return _wrapped_solver

    for fn_name, op_param, has_cap, has_qf, has_snap in (
        ("run_simulation_matrix_free", "operator", True, True, True),
        ("run_steady_state_matrix_free", "operator", True, False, False),
        ("run_simulation", "K", True, True, True),
        ("run_steady_state", "K", False, False, False),
    ):
        orig_solver = getattr(ts_mod, fn_name, None)
        if orig_solver is None:
            continue
        w_solver = _wrap_solver(
            orig_solver,
            op_param=op_param,
            has_capacity=has_cap,
            has_q_func=has_qf,
            has_snapshot=has_snap,
        )
        setattr(ts_mod, fn_name, w_solver)
        wrapped_exports.append((fn_name, orig_solver, w_solver, None))
        _propagate_symbol(("headless_api", "thermal_plugin"), fn_name, orig_solver, w_solver)

    ts_mod._fabthermsim_wrapped_exports = wrapped_exports  # type: ignore[attr-defined]
    ts_mod._fabthermsim_side_patched = True  # type: ignore[attr-defined]


def _patch_simulation_core_in_memory() -> None:
    """Wrap ``simulation_core.compute_pad_rth_metrics`` for top-side heatsinks."""
    sc_mod = importlib.import_module(f"{_UPSTREAM_PKG}.simulation_core")
    if getattr(sc_mod, "_fabthermsim_side_patched", False):
        return

    orig_rth = sc_mod.compute_pad_rth_metrics
    orig_sig = inspect.signature(orig_rth)

    @functools.wraps(orig_rth)
    def _wrapped_compute_pad_rth_metrics(*args: Any, **kwargs: Any) -> Any:
        if _get_active_heatsink_side() != "top":
            return orig_rth(*args, **kwargs)
        bound = orig_sig.bind(*args, **kwargs)
        hs_mask = bound.arguments.get("heatsink_mask")
        t_final = bound.arguments.get("T_final")
        if hs_mask is not None and t_final is not None:
            hs_2d = np.asarray(hs_mask, dtype=bool)
            if hs_2d.ndim == 2 and np.any(hs_2d):
                rows, cols = hs_2d.shape
                rc = rows * cols
                t_arr = np.asarray(t_final, dtype=np.float64)
                lc_arg = bound.arguments.get("layer_count")
                if lc_arg is not None:
                    n_layers = int(lc_arg)
                elif t_arr.ndim == 3:
                    n_layers = int(t_arr.shape[0])
                elif rc > 0 and t_arr.size % rc == 0:
                    n_layers = int(t_arr.size // rc)
                else:
                    n_layers = 0
                if n_layers >= 2 and rc > 0 and n_layers * rc == t_arr.size:
                    bound.arguments["T_final"] = np.ascontiguousarray(
                        t_arr.reshape((n_layers, rows, cols))[::-1]
                    )
                    bound.arguments["pad_contributions"] = _flip_z_pad_contributions(
                        bound.arguments["pad_contributions"], n_layers, rows, cols
                    )
                    return orig_rth(*bound.args, **bound.kwargs)
        return orig_rth(*args, **kwargs)

    _wrapped_compute_pad_rth_metrics._fabthermsim_side_wrapper = True  # type: ignore[attr-defined]
    sc_mod.compute_pad_rth_metrics = _wrapped_compute_pad_rth_metrics
    _propagate_symbol(
        ("headless_api", "thermal_plugin"),
        "compute_pad_rth_metrics",
        orig_rth,
        _wrapped_compute_pad_rth_metrics,
    )
    sc_mod._fabthermsim_side_patched = True  # type: ignore[attr-defined]


def _patch_headless_api_and_plugin_in_memory() -> None:
    """Wrap ``headless_api`` and (if loaded) ``thermal_plugin`` for ``heatsink_side``."""
    ts_mod = sys.modules.get(f"{_UPSTREAM_PKG}.thermal_solver")
    if ts_mod is not None and getattr(ts_mod, "_fabthermsim_side_patched", False):
        _sync_thermal_solver_exports(ts_mod)

    hapi_mod = sys.modules.get(f"{_UPSTREAM_PKG}.headless_api")
    if hapi_mod is not None and not getattr(hapi_mod, "_fabthermsim_side_patched", False):
        if getattr(getattr(hapi_mod, "build_structured_operator", None), "_fabthermsim_side_wrapper", False):
            if hasattr(hapi_mod, "_ORIG_BUILD_STRUCTURED_OPERATOR"):
                hapi_mod._ORIG_BUILD_STRUCTURED_OPERATOR = hapi_mod.build_structured_operator  # type: ignore[attr-defined]
        orig_norm = hapi_mod.normalize_job_config
        orig_norm_sig = inspect.signature(orig_norm)

        @functools.wraps(orig_norm)
        def _wrapped_normalize_job_config(*args: Any, **kwargs: Any) -> Dict[str, Any]:
            bound = orig_norm_sig.bind(*args, **kwargs)
            job_config = bound.arguments.get("job_config")
            raw_side = job_config.get("heatsink_side") if isinstance(job_config, dict) else None
            side = normalize_heatsink_side(raw_side)
            norm = orig_norm(*args, **kwargs)
            norm["heatsink_side"] = side
            return norm

        _wrapped_normalize_job_config._fabthermsim_side_wrapper = True  # type: ignore[attr-defined]
        hapi_mod.normalize_job_config = _wrapped_normalize_job_config

        orig_validate = hapi_mod.validate_job

        @functools.wraps(orig_validate)
        def _wrapped_validate_job(
            board_or_path: Any,
            job_config: Optional[Dict[str, Any]] = None,
        ) -> Dict[str, Any]:
            eff_cfg = dict(job_config or {})
            if eff_cfg.get("heatsink_side") is None and hasattr(board_or_path, "heatsink_side"):
                eff_cfg["heatsink_side"] = getattr(board_or_path, "heatsink_side")
            return orig_validate(board_or_path, eff_cfg)

        _wrapped_validate_job._fabthermsim_side_wrapper = True  # type: ignore[attr-defined]
        hapi_mod.validate_job = _wrapped_validate_job

        orig_run = hapi_mod.run_headless_simulation
        orig_run_sig = inspect.signature(orig_run)

        @functools.wraps(orig_run)
        def _wrapped_run_headless_simulation(*args: Any, **kwargs: Any) -> Dict[str, Any]:
            bound = orig_run_sig.bind(*args, **kwargs)
            bound.apply_defaults()
            board_or_path = bound.arguments.get("board_or_path")
            job_cfg = bound.arguments.get("job_config")
            cached_ctx = bound.arguments.get("cached_context")
            side = _resolve_heatsink_side_from_args(board_or_path, job_cfg, cached_ctx)
            eff_cfg = dict(job_cfg or {})
            eff_cfg["heatsink_side"] = side
            bound.arguments["job_config"] = eff_cfg
            _push_active_heatsink_side(side)
            try:
                return orig_run(*bound.args, **bound.kwargs)
            finally:
                _pop_active_heatsink_side()

        _wrapped_run_headless_simulation._fabthermsim_side_wrapper = True  # type: ignore[attr-defined]
        hapi_mod.run_headless_simulation = _wrapped_run_headless_simulation

        orig_summary = hapi_mod.build_semantic_summary
        orig_summary_sig = inspect.signature(orig_summary)

        @functools.wraps(orig_summary)
        def _wrapped_build_semantic_summary(*args: Any, **kwargs: Any) -> Dict[str, Any]:
            bound = orig_summary_sig.bind(*args, **kwargs)
            board = bound.arguments.get("board")
            settings = bound.arguments.get("settings")
            side = _resolve_heatsink_side_from_args(board, settings)
            summary = orig_summary(*args, **kwargs)
            if isinstance(summary, dict):
                summary["heatsink_side"] = side
                fts_ver = _resolve_fabthermsim_version()
                if fts_ver:
                    summary["fabthermsim_version"] = fts_ver
                hs_dict = summary.get("heatsink")
                if isinstance(hs_dict, dict):
                    hs_dict["side"] = side
            return summary

        _wrapped_build_semantic_summary._fabthermsim_side_wrapper = True  # type: ignore[attr-defined]
        hapi_mod.build_semantic_summary = _wrapped_build_semantic_summary

        orig_self_rth_sparse = getattr(hapi_mod, "compute_self_rth_by_pad_sparse", None)
        if orig_self_rth_sparse is not None:
            orig_rth_sig = inspect.signature(orig_self_rth_sparse)

            @functools.wraps(orig_self_rth_sparse)
            def _wrapped_self_rth_sparse(*args: Any, **kwargs: Any) -> Any:
                bound = orig_rth_sig.bind(*args, **kwargs)
                k_mat = bound.arguments.get("K_matrix")
                meta = _get_flipped_operator_meta(k_mat)
                if meta is not None:
                    layer_count, rows, cols, _, _ = meta
                    bound.arguments["pad_contributions"] = _flip_z_pad_contributions(
                        bound.arguments["pad_contributions"], layer_count, rows, cols
                    )
                    return orig_self_rth_sparse(*bound.args, **bound.kwargs)
                return orig_self_rth_sparse(*args, **kwargs)

            _wrapped_self_rth_sparse._fabthermsim_side_wrapper = True  # type: ignore[attr-defined]
            hapi_mod.compute_self_rth_by_pad_sparse = _wrapped_self_rth_sparse
            _propagate_symbol(
                ("thermal_plugin",),
                "compute_self_rth_by_pad_sparse",
                orig_self_rth_sparse,
                _wrapped_self_rth_sparse,
            )

        hapi_mod._fabthermsim_side_patched = True  # type: ignore[attr-defined]

    tp_mod = sys.modules.get(f"{_UPSTREAM_PKG}.thermal_plugin")
    if tp_mod is not None and not getattr(tp_mod, "_fabthermsim_side_patched", False):
        if getattr(getattr(tp_mod, "build_structured_operator", None), "_fabthermsim_side_wrapper", False):
            if hasattr(tp_mod, "_ORIG_BUILD_STRUCTURED_OPERATOR"):
                tp_mod._ORIG_BUILD_STRUCTURED_OPERATOR = tp_mod.build_structured_operator  # type: ignore[attr-defined]
        orig_cache_key = getattr(tp_mod, "_build_operator_cache_key", None)
        if orig_cache_key is not None:
            orig_ck_sig = inspect.signature(orig_cache_key)

            @functools.wraps(orig_cache_key)
            def _wrapped_build_operator_cache_key(*args: Any, **kwargs: Any) -> Any:
                orig_key = orig_cache_key(*args, **kwargs)
                try:
                    bound = orig_ck_sig.bind(*args, **kwargs)
                    settings = bound.arguments.get("settings")
                except Exception:
                    settings = kwargs.get("settings")
                side = normalize_heatsink_side(
                    settings.get("heatsink_side") if isinstance(settings, dict) else None
                )
                return f"{orig_key}:hs_{side}"

            _wrapped_build_operator_cache_key._fabthermsim_side_wrapper = True  # type: ignore[attr-defined]
            tp_mod._build_operator_cache_key = _wrapped_build_operator_cache_key

        plugin_cls = getattr(tp_mod, "ThermalPlugin", None)
        if plugin_cls is not None and hasattr(plugin_cls, "_run_simulation"):
            orig_plugin_run = plugin_cls._run_simulation
            orig_pr_sig = inspect.signature(orig_plugin_run)

            @functools.wraps(orig_plugin_run)
            def _wrapped_plugin_run_simulation(*args: Any, **kwargs: Any) -> Any:
                bound = orig_pr_sig.bind(*args, **kwargs)
                board = bound.arguments.get("board")
                settings = bound.arguments.get("settings")
                side = _resolve_heatsink_side_from_args(board, settings)
                eff_settings = dict(settings or {})
                eff_settings["heatsink_side"] = side
                bound.arguments["settings"] = eff_settings
                _push_active_heatsink_side(side)
                try:
                    return orig_plugin_run(*bound.args, **bound.kwargs)
                finally:
                    _pop_active_heatsink_side()

            _wrapped_plugin_run_simulation._fabthermsim_side_wrapper = True  # type: ignore[attr-defined]
            plugin_cls._run_simulation = _wrapped_plugin_run_simulation

        tp_mod._fabthermsim_side_patched = True  # type: ignore[attr-defined]


def _resolve_fabthermsim_version() -> str:
    """Resolve the active ``fabthermsim.__version__`` lazily without circular imports."""
    pkg = sys.modules.get("fabthermsim")
    ver = getattr(pkg, "__version__", None) if pkg is not None else None
    if ver:
        return str(ver)
    try:
        from . import __version__ as pkg_ver

        if pkg_ver:
            return str(pkg_ver)
    except Exception:
        pass
    return ""


def _resolve_upstream_plugin_version() -> str:
    """Resolve the bundled ``KiCad_Thermal_Sim`` ``PLUGIN_VERSION`` lazily."""
    hapi = sys.modules.get(f"{_UPSTREAM_PKG}.headless_api")
    if hapi is None:
        try:
            hapi = importlib.import_module(f"{_UPSTREAM_PKG}.headless_api")
        except Exception:
            hapi = None
    ver = getattr(hapi, "PLUGIN_VERSION", None) if hapi is not None else None
    return str(ver).strip() if ver else ""


def _format_tool_version_label() -> Tuple[str, str]:
    """Return ``(fts_version, display_label)`` for HTML reports."""
    fts_ver = _resolve_fabthermsim_version()
    engine_ver = _resolve_upstream_plugin_version()
    if fts_ver and engine_ver:
        return fts_ver, f"FabThermSim v{fts_ver} (ThermalSim v{engine_ver})"
    if fts_ver:
        return fts_ver, f"FabThermSim v{fts_ver}"
    if engine_ver:
        return engine_ver, f"ThermalSim v{engine_ver}"
    return "", "FabThermSim"


def _patch_thermal_report_in_memory() -> None:
    """Wrap ``thermal_report.write_html_report`` to display the FabThermSim tool version."""
    rep_mod = importlib.import_module(f"{_UPSTREAM_PKG}.thermal_report")
    if getattr(rep_mod, "_fabthermsim_report_patched", False):
        wrapper_fn = rep_mod.write_html_report
        orig_write = getattr(rep_mod, "_fabthermsim_orig_write_html_report", None)
    else:
        orig_write = rep_mod.write_html_report
        orig_sig = inspect.signature(orig_write)

        @functools.wraps(orig_write)
        def _wrapped_write_html_report(*args: Any, **kwargs: Any) -> Any:
            bound = orig_sig.bind(*args, **kwargs)
            bound.apply_defaults()
            explicit_sw_ver = bound.arguments.get("software_version")
            fts_ver, tool_label = _format_tool_version_label()
            if not explicit_sw_ver and fts_ver:
                bound.arguments["software_version"] = fts_ver
            report_path = orig_write(*bound.args, **bound.kwargs)
            if report_path and not explicit_sw_ver and tool_label:
                try:
                    html_text = Path(report_path).read_text(encoding="utf-8")
                    old_pill = (
                        f"<span class='pill pill--accent'>ThermalSim v{html.escape(fts_ver)}</span>"
                        if fts_ver
                        else "<span class='pill pill--accent'>ThermalSim</span>"
                    )
                    new_pill = f"<span class='pill pill--accent'>{html.escape(tool_label)}</span>"
                    updated = html_text.replace(old_pill, new_pill, 1)
                    if "<strong>Tool:</strong>" not in updated:
                        meta_marker = "<div class='report-meta'>"
                        tool_line = f"<div><strong>Tool:</strong> {html.escape(tool_label)}</div>"
                        updated = updated.replace(meta_marker, meta_marker + tool_line, 1)
                    if updated != html_text:
                        Path(report_path).write_text(updated, encoding="utf-8")
                except Exception:
                    pass
            return report_path

        _wrapped_write_html_report._fabthermsim_report_wrapper = True  # type: ignore[attr-defined]
        rep_mod.write_html_report = _wrapped_write_html_report
        rep_mod._fabthermsim_orig_write_html_report = orig_write  # type: ignore[attr-defined]
        rep_mod._fabthermsim_report_patched = True  # type: ignore[attr-defined]
        wrapper_fn = _wrapped_write_html_report

    # Propagate wrapper to any already-loaded upstream modules that imported it by name
    for mod_suffix in ("thermal_plugin", "headless_api"):
        full_name = f"{_UPSTREAM_PKG}.{mod_suffix}"
        loaded = sys.modules.get(full_name)
        if loaded is not None and hasattr(loaded, "write_html_report"):
            current = getattr(loaded, "write_html_report")
            if current is orig_write or not getattr(current, "_fabthermsim_report_wrapper", False):
                setattr(loaded, "write_html_report", wrapper_fn)


def _patch_heatsink_side_in_memory() -> None:
    """Install all in-memory wrappers needed for exact ``heatsink_side='top'`` solves."""
    global _HEATSINK_SIDE_PATCHED
    _patch_thermal_solver_in_memory()
    _patch_simulation_core_in_memory()
    _patch_headless_api_and_plugin_in_memory()
    _HEATSINK_SIDE_PATCHED = True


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
    _patch_geometry_mapper_in_memory()
    _patch_thermal_report_in_memory()
    _patch_heatsink_side_in_memory()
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
    _patch_geometry_mapper_in_memory()
    _patch_thermal_report_in_memory()
    _patch_heatsink_side_in_memory()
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
    heatsink_regions: Optional[
        Sequence[Union[Dict[str, Any], Tuple[float, float, float, float], Sequence[Sequence[float]]]]
    ] = None,
    stackup_override: Optional[Dict[str, Any]] = None,
    force_shim: bool = False,
    heatsink_side: Optional[str] = None,
) -> Any:
    """Load an IPC-2581 (or ``.kicad_pcb`` when KiCad is present) board object.

    Parameters
    ----------
    board_or_path : str or pathlib.Path or IPC2581Document or IPC2581Board
        Board file path, parsed ``IPC2581Document``, or existing ``IPC2581Board``.
    heatsink_regions : sequence, optional
        Programmatic heatsink rectangles ``{"x_mm", "y_mm", "width_mm", "height_mm"}``,
        ``(x_mm, y_mm, width_mm, height_mm)``, or polygons
        ``{"kind": "polygon", "points_mm": [[x0, y0], ...]}`` in KiCad Y-down
        board coordinates.
    stackup_override : dict, optional
        Optional overrides for ``board_thickness_mm``, ``copper_thickness_mm``,
        or ``dielectric_gaps_mm``.
    force_shim : bool, optional
        Force ``pcbnew_shim`` even if real KiCad ``pcbnew`` is installed.
    heatsink_side : str, optional
        Heatsink mounting side: ``"bottom"`` (default) or ``"top"``. When omitted
        and ``board_or_path`` is already an :class:`IPC2581Board`, its existing
        ``heatsink_side`` is preserved.

    Returns
    -------
    IPC2581Board or pcbnew.BOARD
        Board object compatible with all ThermalSim solvers and APIs.
    """
    pcb = ensure_pcbnew_shim(force=force_shim)

    if isinstance(board_or_path, IPC2581Board):
        if heatsink_regions:
            for region in heatsink_regions:
                board_or_path.add_heatsink_region(region)
            existing = list(getattr(board_or_path, "_fabthermsim_heatsink_regions", []) or [])
            setattr(board_or_path, "_fabthermsim_heatsink_regions", existing + list(heatsink_regions))
        if heatsink_side is not None:
            board_or_path.heatsink_side = normalize_heatsink_side(heatsink_side)
        return board_or_path

    eff_side = normalize_heatsink_side(heatsink_side)

    if isinstance(board_or_path, IPC2581Document):
        board = adapt_document_to_board(
            board_or_path,
            heatsink_regions=heatsink_regions,
            stackup_override=stackup_override,
            heatsink_side=eff_side,
        )
        if heatsink_regions:
            setattr(board, "_fabthermsim_heatsink_regions", list(heatsink_regions))
        return board

    path_obj = Path(str(board_or_path))
    if not path_obj.exists():
        raise FileNotFoundError(f"Board file not found: {path_obj}")

    if is_ipc2581_path(path_obj):
        doc = parse_ipc2581(path_obj)
        board = adapt_document_to_board(
            doc,
            heatsink_regions=heatsink_regions,
            stackup_override=stackup_override,
            heatsink_side=eff_side,
        )
        if heatsink_regions:
            setattr(board, "_fabthermsim_heatsink_regions", list(heatsink_regions))
        return board

    board = pcb.LoadBoard(str(path_obj))
    if heatsink_side is not None:
        try:
            setattr(board, "heatsink_side", eff_side)
        except Exception:
            pass
    return board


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
            "has_native_zline": bool(getattr(caps, "HAS_NATIVE_ZLINE", False)),
            "has_native_csr": bool(getattr(caps, "HAS_NATIVE_CSR", False)),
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
    "normalize_heatsink_side",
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
