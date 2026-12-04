"""Standalone Python API for FabThermSim IPC-2581 thermal and DC-current simulation.

This module wraps ``upstream/KiCad_Thermal_Sim/headless_api.py`` via
:mod:`fabthermsim.upstream_bridge`, adding native IPC-2581 loading (``.xml``,
``.cvg``, ``.zip``), programmatic heatsink region injection, and optional
stackup overrides while keeping the upstream submodule completely unmodified.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from . import upstream_bridge
from .ipc2581 import IPC2581Document


HeatsinkRegionInput = Union[
    Dict[str, Any],
    Tuple[float, float, float, float],
    List[float],
    Sequence[Sequence[float]],
]


def _collapse_polygon_points(
    raw_points: Sequence[Any],
    region_idx: int,
) -> List[List[float]]:
    """Validate and normalize polygon vertices ``[[x0, y0], ...]`` in mm."""
    if isinstance(raw_points, (str, bytes)) or not isinstance(raw_points, Sequence):
        raise ValueError(
            f"Heatsink polygon #{region_idx} points_mm must be a sequence of (x, y) pairs."
        )

    pts: List[Tuple[float, float]] = []
    for v_idx, pt in enumerate(raw_points):
        if isinstance(pt, (str, bytes)) or not isinstance(pt, Sequence) or len(pt) != 2:
            raise ValueError(
                f"Heatsink polygon #{region_idx} vertex #{v_idx} must be a 2-element (x_mm, y_mm) pair."
            )
        try:
            vx = float(pt[0])
            vy = float(pt[1])
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"Heatsink polygon #{region_idx} vertex #{v_idx} contains non-numeric coordinates."
            ) from exc
        if not (math.isfinite(vx) and math.isfinite(vy)):
            raise ValueError(
                f"Heatsink polygon #{region_idx} vertex #{v_idx} coordinates must be finite numbers."
            )
        if not pts or (abs(vx - pts[-1][0]) > 1e-12 or abs(vy - pts[-1][1]) > 1e-12):
            pts.append((vx, vy))

    if len(pts) >= 2 and abs(pts[-1][0] - pts[0][0]) <= 1e-12 and abs(pts[-1][1] - pts[0][1]) <= 1e-12:
        pts.pop()

    if len(pts) < 3:
        raise ValueError(
            f"Heatsink polygon #{region_idx} must have at least 3 distinct vertices (got {len(pts)})."
        )

    area2 = 0.0
    n = len(pts)
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        area2 += x0 * y1 - x1 * y0
    if 0.5 * abs(area2) <= 1e-12:
        raise ValueError(
            f"Heatsink polygon #{region_idx} has zero area (collinear or degenerate vertices)."
        )

    return [[x, y] for x, y in pts]


def _is_point_pair_sequence(item: Any) -> bool:
    """Return True if ``item`` looks like a sequence of 2D point pairs."""
    if isinstance(item, (str, bytes)) or not isinstance(item, Sequence):
        return False
    if len(item) == 0:
        return False
    first = item[0]
    return isinstance(first, Sequence) and not isinstance(first, (str, bytes))


def heatsink_region_bbox_mm(region: HeatsinkRegionInput) -> Tuple[float, float, float, float]:
    """Compute ``(x_min_mm, y_min_mm, x_max_mm, y_max_mm)`` for a rect or polygon heatsink."""
    norm = normalize_heatsink_regions([region])[0]
    if norm.get("kind") == "polygon":
        pts = norm["points_mm"]
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        return (min(xs), min(ys), max(xs), max(ys))
    x0 = float(norm["x_mm"])
    y0 = float(norm["y_mm"])
    return (x0, y0, x0 + float(norm["width_mm"]), y0 + float(norm["height_mm"]))


def heatsink_region_area_mm2(region: HeatsinkRegionInput) -> float:
    """Compute area in mm^2 for a rectangle or polygon heatsink region."""
    norm = normalize_heatsink_regions([region])[0]
    if norm.get("kind") == "polygon":
        pts = norm["points_mm"]
        area2 = 0.0
        n = len(pts)
        for i in range(n):
            x0, y0 = pts[i]
            x1, y1 = pts[(i + 1) % n]
            area2 += x0 * y1 - x1 * y0
        return 0.5 * abs(area2)
    return float(norm["width_mm"]) * float(norm["height_mm"])


def normalize_heatsink_regions(
    regions: Optional[Sequence[HeatsinkRegionInput]],
) -> List[Dict[str, Any]]:
    """Validate and normalize heatsink rectangles and polygons.

    Rectangles normalize to ``{"x_mm", "y_mm", "width_mm", "height_mm"}``
    (preserving full backwards compatibility). Polygons normalize to
    ``{"kind": "polygon", "points_mm": [[x0, y0], [x1, y1], ...]}``.

    Parameters
    ----------
    regions : sequence of dict, 4-tuple/list, or point-pair sequence, optional
        Heatsink regions in KiCad Y-down board millimeters. Rectangle dicts must
        provide ``x_mm``, ``y_mm``, ``width_mm``, and ``height_mm``. Polygon
        dicts must provide ``kind="polygon"`` (or ``points_mm`` / ``points``)
        with at least 3 finite vertices and non-zero shoelace area.

    Returns
    -------
    list of dict
        Normalized heatsink region dictionaries.

    Raises
    ------
    ValueError
        If any region has invalid structure, non-finite values, non-positive
        width/height, fewer than 3 vertices, or zero polygon area.
    """
    if not regions:
        return []

    normalized: List[Dict[str, Any]] = []
    for idx, item in enumerate(regions):
        if isinstance(item, dict):
            raw_kind = item.get("kind")
            kind_norm = str(raw_kind).strip().lower() if raw_kind is not None else ""
            is_poly = kind_norm in ("polygon", "poly") or (
                not kind_norm and ("points_mm" in item or "points" in item)
            )
            if is_poly:
                raw_pts = item.get("points_mm") if "points_mm" in item else item.get("points")
                if raw_pts is None:
                    raise ValueError(
                        f"Heatsink polygon #{idx} missing required 'points_mm' (or 'points') list."
                    )
                pts_norm = _collapse_polygon_points(raw_pts, idx)
                normalized.append({"kind": "polygon", "points_mm": pts_norm})
                continue

            if kind_norm and kind_norm not in ("rect", "rectangle"):
                raise ValueError(
                    f"Heatsink region #{idx} has unsupported kind {raw_kind!r}."
                )
            missing = [k for k in ("x_mm", "y_mm", "width_mm", "height_mm") if k not in item]
            if missing:
                raise ValueError(
                    f"Heatsink region #{idx} missing required keys: {', '.join(missing)}."
                )
            raw_vals = (item["x_mm"], item["y_mm"], item["width_mm"], item["height_mm"])
        elif _is_point_pair_sequence(item):
            pts_norm = _collapse_polygon_points(item, idx)
            normalized.append({"kind": "polygon", "points_mm": pts_norm})
            continue
        elif isinstance(item, (tuple, list)) and len(item) == 4:
            raw_vals = tuple(item)
        else:
            raise ValueError(
                f"Heatsink region #{idx} must be a rect/polygon dict, 4-element (x_mm, y_mm, width_mm, height_mm) sequence, or sequence of (x, y) points."
            )

        try:
            x_mm, y_mm, width_mm, height_mm = (float(v) for v in raw_vals)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Heatsink region #{idx} contains non-numeric coordinates.") from exc

        if not all(math.isfinite(v) for v in (x_mm, y_mm, width_mm, height_mm)):
            raise ValueError(f"Heatsink region #{idx} coordinates must be finite numbers.")
        if width_mm <= 0.0 or height_mm <= 0.0:
            raise ValueError(
                f"Heatsink region #{idx} width_mm and height_mm must be > 0 (got {width_mm}x{height_mm})."
            )

        normalized.append(
            {
                "x_mm": x_mm,
                "y_mm": y_mm,
                "width_mm": width_mm,
                "height_mm": height_mm,
            }
        )
    return normalized


def normalize_heatsink_side(value: Any = None) -> str:
    """Validate and normalize heatsink mounting side (``"bottom"`` or ``"top"``).

    Parameters
    ----------
    value : str or None, optional
        Target heatsink side. ``None`` or empty string defaults to ``"bottom"``.

    Returns
    -------
    str
        Canonical ``"bottom"`` or ``"top"``.

    Raises
    ------
    ValueError
        If ``value`` is not ``"bottom"`` or ``"top"``.
    """
    return upstream_bridge.normalize_heatsink_side(value)


def default_heatsink_sidecar_path(board_path: Union[str, Path]) -> Path:
    """Return the per-board TIM heatsink sidecar path (``<board_stem>.fabthermsim.json``)."""
    path_obj = Path(str(board_path))
    return path_obj.parent / f"{path_obj.stem}.fabthermsim.json"


def save_heatsink_geometry(
    path: Union[str, Path],
    heatsink_regions: Optional[Sequence[HeatsinkRegionInput]],
    heatsink_side: str = "bottom",
    board_name: str = "",
) -> Path:
    """Validate and save TIM heatsink geometry and side to a JSON file."""
    out_path = Path(str(path))
    norm_regions = normalize_heatsink_regions(heatsink_regions)
    norm_side = normalize_heatsink_side(heatsink_side)
    payload: Dict[str, Any] = {
        "schema_version": 1,
        "board_name": str(board_name or ""),
        "heatsink_side": norm_side,
        "heatsink_regions": norm_regions,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return out_path


def load_heatsink_geometry(path: Union[str, Path]) -> Dict[str, Any]:
    """Load and validate a TIM heatsink geometry JSON sidecar file."""
    in_path = Path(str(path))
    if not in_path.is_file():
        raise FileNotFoundError(f"Heatsink geometry file not found: {in_path}")
    try:
        raw_text = in_path.read_text(encoding="utf-8")
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in heatsink geometry file '{in_path}': {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"Heatsink geometry file '{in_path}' must contain a JSON object.")

    schema_ver = data.get("schema_version", 1)
    if schema_ver != 1:
        raise ValueError(
            f"Unsupported heatsink geometry schema_version {schema_ver!r} in '{in_path}'; expected 1."
        )

    raw_regions = data.get("heatsink_regions", [])
    if raw_regions is None:
        raw_regions = []
    if not isinstance(raw_regions, list):
        raise ValueError(f"Field 'heatsink_regions' in '{in_path}' must be a JSON array.")

    norm_regions = normalize_heatsink_regions(raw_regions)
    norm_side = normalize_heatsink_side(data.get("heatsink_side"))
    return {
        "schema_version": 1,
        "board_name": str(data.get("board_name") or ""),
        "heatsink_side": norm_side,
        "heatsink_regions": norm_regions,
    }


def _prepare_board_and_config(
    board_or_path: Union[str, Path, IPC2581Document, Any],
    job_config: Optional[Dict[str, Any]] = None,
    heatsink_regions: Optional[Sequence[HeatsinkRegionInput]] = None,
    stackup_override: Optional[Dict[str, Any]] = None,
    heatsink_side: Optional[str] = None,
) -> Tuple[Any, Dict[str, Any]]:
    """Load board with optional heatsink/stackup overrides and prepare job config."""
    effective_cfg: Dict[str, Any] = dict(job_config or {})

    raw_regions = (
        heatsink_regions
        if heatsink_regions is not None
        else effective_cfg.pop("heatsink_regions", None)
    )
    effective_cfg.pop("heatsink_regions", None)
    norm_regions = normalize_heatsink_regions(raw_regions)

    eff_stackup = (
        stackup_override
        if stackup_override is not None
        else effective_cfg.pop("stackup_override", None)
    )
    effective_cfg.pop("stackup_override", None)

    if heatsink_side is not None:
        eff_side = normalize_heatsink_side(heatsink_side)
    elif effective_cfg.get("heatsink_side") is not None:
        eff_side = normalize_heatsink_side(effective_cfg.get("heatsink_side"))
    elif hasattr(board_or_path, "heatsink_side"):
        eff_side = normalize_heatsink_side(getattr(board_or_path, "heatsink_side"))
    else:
        eff_side = "bottom"
    effective_cfg["heatsink_side"] = eff_side

    if norm_regions and effective_cfg.get("use_heatsink") is None:
        effective_cfg["use_heatsink"] = True

    board = upstream_bridge.load_board(
        board_or_path,
        heatsink_regions=norm_regions or None,
        stackup_override=eff_stackup,
        heatsink_side=eff_side,
    )
    return board, effective_cfg


def load_board(
    board_or_path: Union[str, Path, IPC2581Document, Any],
    heatsink_regions: Optional[Sequence[HeatsinkRegionInput]] = None,
    stackup_override: Optional[Dict[str, Any]] = None,
    force_shim: bool = False,
    heatsink_side: Optional[str] = None,
) -> Any:
    """Load an IPC-2581 (``.xml``, ``.cvg``, ``.zip``) or KiCad board object.

    Parameters
    ----------
    board_or_path : str or pathlib.Path or IPC2581Document or board object
        Path to an IPC-2581 file (or ``.kicad_pcb`` when KiCad ``pcbnew`` is
        installed), an already-parsed :class:`IPC2581Document`, or an existing
        board instance.
    heatsink_regions : sequence of dict or 4-tuple, optional
        Programmatic ``User.Eco1`` heatsink rectangles
        ``{"x_mm", "y_mm", "width_mm", "height_mm"}`` in KiCad Y-down mm.
    stackup_override : dict, optional
        Optional stackup overrides (``board_thickness_mm``,
        ``copper_thickness_mm``, ``dielectric_gaps_mm``).
    force_shim : bool, optional
        Force the pure-Python ``pcbnew`` compatibility shim even when native
        KiCad ``pcbnew`` is present.
    heatsink_side : str, optional
        Heatsink mounting side: ``"bottom"`` (default, ``B.Cu``) or ``"top"``
        (``F.Cu``). When omitted and ``board_or_path`` already carries
        ``heatsink_side``, that attribute is preserved.

    Returns
    -------
    IPC2581Board or pcbnew.BOARD
        Loaded board object compatible with all ThermalSim solvers.
    """
    norm_regions = normalize_heatsink_regions(heatsink_regions)
    eff_side = normalize_heatsink_side(heatsink_side) if heatsink_side is not None else None
    return upstream_bridge.load_board(
        board_or_path,
        heatsink_regions=norm_regions or None,
        stackup_override=stackup_override,
        force_shim=force_shim,
        heatsink_side=eff_side,
    )


def inspect_board(
    board_or_path: Union[str, Path, IPC2581Document, Any],
    *,
    heatsink_regions: Optional[Sequence[HeatsinkRegionInput]] = None,
    stackup_override: Optional[Dict[str, Any]] = None,
    heatsink_side: Optional[str] = None,
) -> Dict[str, Any]:
    """Inspect an IPC-2581 or KiCad board and return a semantic JSON summary.

    Parameters
    ----------
    board_or_path : str or pathlib.Path or IPC2581Document or board object
        Target PCB file or loaded board object.
    heatsink_regions : sequence of dict or 4-tuple, optional
        Optional programmatic heatsink rectangles to include on ``User.Eco1``.
    stackup_override : dict, optional
        Optional stackup thickness overrides.
    heatsink_side : str, optional
        Heatsink mounting side (``"bottom"`` or ``"top"``).

    Returns
    -------
    dict
        JSON-serializable board metadata, stackup, footprints, pads,
        thermal candidates, nets, zones, Eco1 shapes, and runtime capabilities.
    """
    board = load_board(
        board_or_path,
        heatsink_regions=heatsink_regions,
        stackup_override=stackup_override,
        heatsink_side=heatsink_side,
    )
    hapi = upstream_bridge.get_headless_api()
    return hapi.inspect_board(board)


def validate_job(
    board_or_path: Union[str, Path, IPC2581Document, Any],
    job_config: Optional[Dict[str, Any]] = None,
    *,
    heatsink_regions: Optional[Sequence[HeatsinkRegionInput]] = None,
    stackup_override: Optional[Dict[str, Any]] = None,
    heatsink_side: Optional[str] = None,
) -> Dict[str, Any]:
    """Validate a thermal/DC-current job configuration without solving.

    Parameters
    ----------
    board_or_path : str or pathlib.Path or IPC2581Document or board object
        Target PCB file or loaded board object.
    job_config : dict or None, optional
        Simulation job configuration dictionary.
    heatsink_regions : sequence of dict or 4-tuple, optional
        Optional programmatic heatsink rectangles on ``User.Eco1``.
    stackup_override : dict, optional
        Optional stackup thickness overrides.
    heatsink_side : str, optional
        Heatsink mounting side (``"bottom"`` default or ``"top"``).

    Returns
    -------
    dict
        Structured validation payload with ``valid``, ``errors``, ``warnings``,
        ``grid``, resolved pads/terminals, and ``normalized_config``.
    """
    board, effective_cfg = _prepare_board_and_config(
        board_or_path,
        job_config=job_config,
        heatsink_regions=heatsink_regions,
        stackup_override=stackup_override,
        heatsink_side=heatsink_side,
    )
    hapi = upstream_bridge.get_headless_api()
    return hapi.validate_job(board, effective_cfg)


def run_simulation(
    board_or_path: Union[str, Path, IPC2581Document, Any],
    job_config: Optional[Dict[str, Any]] = None,
    out_dir: Optional[Union[str, Path]] = None,
    generate_plots: bool = True,
    generate_html: bool = True,
    refill_zones: bool = False,
    *,
    heatsink_regions: Optional[Sequence[HeatsinkRegionInput]] = None,
    stackup_override: Optional[Dict[str, Any]] = None,
    heatsink_side: Optional[str] = None,
    cached_context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Run a steady-state or transient PCB thermal / DC Joule simulation.

    Parameters
    ----------
    board_or_path : str or pathlib.Path or IPC2581Document or board object
        Target PCB file or loaded board object.
    job_config : dict or None, optional
        Simulation job configuration dictionary.
    out_dir : str or pathlib.Path, optional
        Output directory for ``summary.json``, plots, and ``thermal_report.html``.
    generate_plots : bool, optional
        Generate heatmap, preview, Joule-loss, and current-density PNG plots.
    generate_html : bool, optional
        Generate self-contained interactive ``thermal_report.html``.
    refill_zones : bool, optional
        Attempt zone refill before solving (relevant for KiCad boards).
    heatsink_regions : sequence of dict or 4-tuple, optional
        Optional programmatic heatsink rectangles on ``User.Eco1``.
    stackup_override : dict, optional
        Optional stackup thickness overrides.
    heatsink_side : str, optional
        Heatsink mounting side (``"bottom"`` default or ``"top"``).
    cached_context : dict, optional
        Internal preloaded board/geometry context reused across sweeps.

    Returns
    -------
    dict
        Strictly JSON-serializable simulation summary or validation error payload.
    """
    board, effective_cfg = _prepare_board_and_config(
        board_or_path,
        job_config=job_config,
        heatsink_regions=heatsink_regions,
        stackup_override=stackup_override,
        heatsink_side=heatsink_side,
    )
    hapi = upstream_bridge.get_headless_api()
    result = hapi.run_headless_simulation(
        board,
        effective_cfg,
        out_dir=out_dir,
        generate_plots=generate_plots,
        generate_html=generate_html,
        refill_zones=refill_zones,
        cached_context=cached_context,
    )
    if out_dir is not None and result.get("status") != "validation_error":
        eff_regions = list(getattr(board, "_fabthermsim_heatsink_regions", []) or [])
        eff_side = str(effective_cfg.get("heatsink_side", "bottom"))
        if eff_regions or eff_side != "bottom":
            board_name = ""
            if isinstance(board_or_path, (str, Path)):
                board_name = Path(str(board_or_path)).name
            elif hasattr(board, "GetFileName"):
                fname = str(board.GetFileName() or "")
                board_name = Path(fname).name if fname else ""
            try:
                save_heatsink_geometry(
                    Path(out_dir) / "heatsink_geometry.json",
                    eff_regions,
                    heatsink_side=eff_side,
                    board_name=board_name,
                )
            except OSError:
                pass
    return result


def run_parameter_sweep(
    board_or_path: Union[str, Path, IPC2581Document, Any],
    base_config: Optional[Dict[str, Any]],
    param: str,
    values: List[Any],
    out_dir: Optional[Union[str, Path]] = None,
    generate_plots: bool = False,
    refill_zones: bool = False,
    *,
    heatsink_regions: Optional[Sequence[HeatsinkRegionInput]] = None,
    stackup_override: Optional[Dict[str, Any]] = None,
    heatsink_side: Optional[str] = None,
) -> Dict[str, Any]:
    """Sweep one simulation parameter across ``values``, reusing geometry state.

    Parameters
    ----------
    board_or_path : str or pathlib.Path or IPC2581Document or board object
        Target PCB file or loaded board object.
    base_config : dict or None
        Baseline job configuration dictionary.
    param : str
        Parameter name from upstream ``SUPPORTED_SWEEP_PARAMS``.
    values : list
        Numeric parameter values to evaluate.
    out_dir : str or pathlib.Path, optional
        Output directory for per-run subdirectories and ``sweep_summary.json``.
    generate_plots : bool, optional
        Generate PNG plots for each sweep point (default ``False``).
    refill_zones : bool, optional
        Refill unfilled copper zones once before sweeping.
    heatsink_regions : sequence of dict or 4-tuple, optional
        Optional programmatic heatsink rectangles on ``User.Eco1``.
    stackup_override : dict, optional
        Optional stackup thickness overrides.
    heatsink_side : str, optional
        Heatsink mounting side (``"bottom"`` default or ``"top"``).

    Returns
    -------
    dict
        Strictly JSON-serializable sweep summary.
    """
    board, effective_cfg = _prepare_board_and_config(
        board_or_path,
        job_config=base_config,
        heatsink_regions=heatsink_regions,
        stackup_override=stackup_override,
        heatsink_side=heatsink_side,
    )
    hapi = upstream_bridge.get_headless_api()
    return hapi.run_parameter_sweep(
        board,
        effective_cfg,
        param,
        values,
        out_dir=out_dir,
        generate_plots=generate_plots,
        refill_zones=refill_zones,
    )


def compare_runs(
    run_a: Union[Dict[str, Any], str, Path],
    run_b: Union[Dict[str, Any], str, Path],
) -> Dict[str, Any]:
    """Compare two simulation run summaries (``delta = B - A``).

    Parameters
    ----------
    run_a, run_b : dict or str or pathlib.Path
        Run summary dictionary, ``summary.json`` path, or run directory.

    Returns
    -------
    dict
        Strictly JSON-serializable comparison summary with temperature, layer,
        component, and limit-violation deltas.
    """
    hapi = upstream_bridge.get_headless_api()
    return hapi.compare_runs(run_a, run_b)


def get_upstream_info() -> Dict[str, Any]:
    """Return bundled upstream submodule version, commit, and capabilities."""
    return upstream_bridge.get_upstream_info()


__all__ = [
    "HeatsinkRegionInput",
    "normalize_heatsink_side",
    "default_heatsink_sidecar_path",
    "save_heatsink_geometry",
    "load_heatsink_geometry",
    "heatsink_region_bbox_mm",
    "heatsink_region_area_mm2",
    "normalize_heatsink_regions",
    "load_board",
    "inspect_board",
    "validate_job",
    "run_simulation",
    "run_parameter_sweep",
    "compare_runs",
    "get_upstream_info",
]
