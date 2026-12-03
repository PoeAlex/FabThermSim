"""Standalone Python API for FabThermSim IPC-2581 thermal and DC-current simulation.

This module wraps ``upstream/KiCad_Thermal_Sim/headless_api.py`` via
:mod:`fabthermsim.upstream_bridge`, adding native IPC-2581 loading (``.xml``,
``.cvg``, ``.zip``), programmatic heatsink region injection, and optional
stackup overrides while keeping the upstream submodule completely unmodified.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from . import upstream_bridge
from .ipc2581 import IPC2581Document


HeatsinkRegionInput = Union[Dict[str, Any], Tuple[float, float, float, float], List[float]]


def normalize_heatsink_regions(
    regions: Optional[Sequence[HeatsinkRegionInput]],
) -> List[Dict[str, float]]:
    """Validate and normalize heatsink rectangles into ``{x_mm, y_mm, width_mm, height_mm}`` dicts.

    Parameters
    ----------
    regions : sequence of dict or 4-tuple/list, optional
        Heatsink rectangles in KiCad Y-down board millimeters. Dicts must
        provide ``x_mm``, ``y_mm``, ``width_mm``, and ``height_mm``.

    Returns
    -------
    list of dict
        Normalized heatsink region dictionaries.

    Raises
    ------
    ValueError
        If any region has invalid structure, non-finite values, or non-positive
        width/height.
    """
    if not regions:
        return []

    normalized: List[Dict[str, float]] = []
    for idx, item in enumerate(regions):
        if isinstance(item, dict):
            missing = [k for k in ("x_mm", "y_mm", "width_mm", "height_mm") if k not in item]
            if missing:
                raise ValueError(
                    f"Heatsink region #{idx} missing required keys: {', '.join(missing)}."
                )
            raw_vals = (item["x_mm"], item["y_mm"], item["width_mm"], item["height_mm"])
        elif isinstance(item, (tuple, list)) and len(item) == 4:
            raw_vals = tuple(item)
        else:
            raise ValueError(
                f"Heatsink region #{idx} must be a dict or 4-element (x_mm, y_mm, width_mm, height_mm) sequence."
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


def _prepare_board_and_config(
    board_or_path: Union[str, Path, IPC2581Document, Any],
    job_config: Optional[Dict[str, Any]] = None,
    heatsink_regions: Optional[Sequence[HeatsinkRegionInput]] = None,
    stackup_override: Optional[Dict[str, Any]] = None,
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

    if norm_regions and effective_cfg.get("use_heatsink") is None:
        effective_cfg["use_heatsink"] = True

    board = upstream_bridge.load_board(
        board_or_path,
        heatsink_regions=norm_regions or None,
        stackup_override=eff_stackup,
    )
    return board, effective_cfg


def load_board(
    board_or_path: Union[str, Path, IPC2581Document, Any],
    heatsink_regions: Optional[Sequence[HeatsinkRegionInput]] = None,
    stackup_override: Optional[Dict[str, Any]] = None,
    force_shim: bool = False,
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

    Returns
    -------
    IPC2581Board or pcbnew.BOARD
        Loaded board object compatible with all ThermalSim solvers.
    """
    norm_regions = normalize_heatsink_regions(heatsink_regions)
    return upstream_bridge.load_board(
        board_or_path,
        heatsink_regions=norm_regions or None,
        stackup_override=stackup_override,
        force_shim=force_shim,
    )


def inspect_board(
    board_or_path: Union[str, Path, IPC2581Document, Any],
    *,
    heatsink_regions: Optional[Sequence[HeatsinkRegionInput]] = None,
    stackup_override: Optional[Dict[str, Any]] = None,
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
    )
    hapi = upstream_bridge.get_headless_api()
    return hapi.inspect_board(board)


def validate_job(
    board_or_path: Union[str, Path, IPC2581Document, Any],
    job_config: Optional[Dict[str, Any]] = None,
    *,
    heatsink_regions: Optional[Sequence[HeatsinkRegionInput]] = None,
    stackup_override: Optional[Dict[str, Any]] = None,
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
    )
    hapi = upstream_bridge.get_headless_api()
    return hapi.run_headless_simulation(
        board,
        effective_cfg,
        out_dir=out_dir,
        generate_plots=generate_plots,
        generate_html=generate_html,
        refill_zones=refill_zones,
        cached_context=cached_context,
    )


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
    "normalize_heatsink_regions",
    "load_board",
    "inspect_board",
    "validate_job",
    "run_simulation",
    "run_parameter_sweep",
    "compare_runs",
    "get_upstream_info",
]
