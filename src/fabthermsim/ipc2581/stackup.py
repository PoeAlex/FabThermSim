"""IPC-2581 stackup and layer-span resolution utilities."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from .models import (
    IPC2581CopperLayer,
    IPC2581DielectricLayer,
    IPC2581LayerDef,
    IPC2581Stackup,
)

CONDUCTOR_FUNCTIONS = frozenset({
    "CONDUCTOR",
    "CONDFILM",
    "CONDFOIL",
    "SIGNAL",
    "PLANE",
    "POWER_GROUND",
    "MIXED",
    "COPPER",
    "ROUTING",
    "CONDUCTIVE",
    "POWER",
    "GROUND",
})

_NON_CONDUCTOR_NAME_HINTS = (
    "MASK",
    "PASTE",
    "SILK",
    "DRILL",
    "ROUT",
    "DIELECTRIC",
    "DIEL",
    "PREPREG",
    "CORE",
    "COURTYARD",
    "ASSEMBLY",
    "FAB",
    "DOC",
    "OUTLINE",
    "EDGE",
    "ECO",
    "MARGIN",
    "KEEP",
    "ADHESIVE",
    "GLUE",
)

_CONDUCTOR_NAME_EXACT = frozenset({
    "TOP",
    "BOTTOM",
    "TOP LAYER",
    "BOTTOM LAYER",
    "TOP_LAYER",
    "BOTTOM_LAYER",
    "TOPLAYER",
    "BOTTOMLAYER",
    "COMP",
    "SOLDER",
    "GTL",
    "GBL",
    "GND",
    "PWR",
    "VCC",
})

_CONDUCTOR_NAME_RE = re.compile(
    r"^(?:L\d+|LYR_?\d+|LAYER_?\d+|SIGNAL(?:_?\d+)?|INNER(?:_?\d+)?|IN\d+|MID(?:_?\d+)?|PLANE(?:_?\d+)?|PWR(?:_?\d+)?|GND(?:_?\d+)?)$"
)

DIELECTRIC_FUNCTIONS = frozenset({
    "DIELPREG",
    "DIELCORE",
    "DIELBOND",
    "DIELADHESIVE",
    "DIELECTRIC",
    "DIELECTRIC_CORE",
    "DIELECTRIC_PREPREG",
})

MASK_FUNCTIONS = frozenset({
    "SOLDERMASK",
    "COVERLAY",
})

ECO1_LAYER_NAMES = frozenset({
    "USER.ECO1",
    "ECO1.USER",
    "ECO1",
    "DWGS.ECO1",
})

DEFAULT_COPPER_THICKNESS_MM = 0.035
DEFAULT_BOARD_THICKNESS_MM = 1.6


@dataclass
class RawStackupLayer:
    """Intermediate stackup layer entry prior to top-to-bottom resolution."""

    name: str
    thickness_mm: Optional[float]
    sequence: int
    spec_ref: str = ""


@dataclass
class RawSpec:
    """Material / thickness specification parsed from ``<CadData>/<Spec>``."""

    name: str
    material: str = ""
    epsilon_r: Optional[float] = None
    loss_tangent: Optional[float] = None
    thickness_mm: Optional[float] = None


def is_conductor_layer(layer_def: Optional[IPC2581LayerDef], name: str = "") -> bool:
    """Return True if a layer represents electrical/thermal copper."""
    if layer_def is not None:
        fn = layer_def.layer_function.strip().upper()
        if fn in CONDUCTOR_FUNCTIONS:
            return True
        if fn:
            return False
    norm = name.strip().upper()
    if not norm:
        return False
    if norm.endswith(".CU") or norm in _CONDUCTOR_NAME_EXACT:
        return True
    if any(hint in norm for hint in _NON_CONDUCTOR_NAME_HINTS):
        return False
    return bool(_CONDUCTOR_NAME_RE.match(norm))


def is_dielectric_layer(layer_def: Optional[IPC2581LayerDef], name: str = "") -> bool:
    """Return True if a layer represents an insulating dielectric (core/prepreg)."""
    if layer_def is not None:
        fn = layer_def.layer_function.strip().upper()
        if fn in DIELECTRIC_FUNCTIONS or "DIEL" in fn:
            return True
    norm = name.strip().upper()
    return norm.startswith("DIELECTRIC") or norm.startswith("CORE") or norm.startswith("PREPREG")


def is_eco1_layer(layer_def: Optional[IPC2581LayerDef], name: str = "") -> bool:
    """Return True if a layer is a thermal-pad / Eco1 heatsink documentation layer."""
    norm = (layer_def.name if layer_def is not None else name).strip().upper()
    if norm in ECO1_LAYER_NAMES:
        return True
    if "HEATSINK" in norm or "THERMAL_PAD" in norm or "THERMALPAD" in norm:
        return True
    return False


def _dielectric_type_label(layer_def: Optional[IPC2581LayerDef], name: str) -> str:
    """Classify dielectric type as ``'prepreg'``, ``'core'``, or ``'dielectric'``."""
    fn = layer_def.layer_function.strip().upper() if layer_def is not None else ""
    if "PREPREG" in fn or "PREG" in fn or "PREPREG" in name.upper():
        return "prepreg"
    if "CORE" in fn or "CORE" in name.upper():
        return "core"
    return "dielectric"


def _normalize_copper_side(layer_def: Optional[IPC2581LayerDef], idx: int, total: int) -> str:
    """Return normalized side string (``'TOP'``, ``'INTERNAL'``, ``'BOTTOM'``)."""
    if layer_def is not None:
        side = layer_def.side.strip().upper()
        if side in {"TOP", "BOTTOM", "INTERNAL"}:
            return side
    if idx == 0:
        return "TOP"
    if idx == total - 1 and total > 1:
        return "BOTTOM"
    return "INTERNAL"


def resolve_stackup(
    *,
    stackup_name: str,
    raw_layers: Sequence[RawStackupLayer],
    layer_defs: Dict[str, IPC2581LayerDef],
    specs: Dict[str, RawSpec],
    overall_thickness_mm: Optional[float] = None,
    where_measured: str = "",
) -> IPC2581Stackup:
    """Build ordered ``IPC2581Stackup`` from ``<Stackup>`` and ``<Layer>`` data.

    Handles missing thickness attributes gracefully using standard PCB defaults
    while marking ``thickness_fallback_used=True`` when any value is inferred.
    """
    fallback_used = False

    ordered_raw = sorted(
        enumerate(raw_layers),
        key=lambda item: (item[1].sequence, item[0]),
    )
    entries = [item[1] for item in ordered_raw]

    # Fallback when no <Stackup> was present in the file: synthesize from <Layer>
    if not entries:
        cond_layers = [
            ld for ld in layer_defs.values() if is_conductor_layer(ld, ld.name)
        ]
        # Order TOP -> INTERNAL -> BOTTOM preserving declaration order within each bucket
        side_rank = {"TOP": 0, "INTERNAL": 1, "NONE": 1, "ALL": 1, "BOTTOM": 2}
        cond_layers.sort(key=lambda ld: side_rank.get(ld.side.strip().upper(), 1))
        entries = [
            RawStackupLayer(name=ld.name, thickness_mm=None, sequence=idx)
            for idx, ld in enumerate(cond_layers)
        ]
        if entries:
            fallback_used = True

    copper_entries: List[Tuple[int, RawStackupLayer, Optional[IPC2581LayerDef]]] = []
    dielectric_entries: List[Tuple[int, RawStackupLayer, Optional[IPC2581LayerDef]]] = []
    mask_thickness_sum = 0.0

    layer_defs_ci = {k.upper(): v for k, v in layer_defs.items()}
    for idx, entry in enumerate(entries):
        ld = layer_defs.get(entry.name) or layer_defs_ci.get(entry.name.upper())
        spec = specs.get(entry.spec_ref)
        th = entry.thickness_mm
        if (th is None or th <= 0.0) and spec is not None and spec.thickness_mm is not None:
            th = spec.thickness_mm

        if is_conductor_layer(ld, entry.name):
            copper_entries.append((idx, RawStackupLayer(entry.name, th, entry.sequence, entry.spec_ref), ld))
        elif is_dielectric_layer(ld, entry.name):
            dielectric_entries.append((idx, RawStackupLayer(entry.name, th, entry.sequence, entry.spec_ref), ld))
        elif ld is not None and ld.layer_function.strip().upper() in MASK_FUNCTIONS:
            if th is not None and th > 0.0:
                mask_thickness_sum += float(th)

    # Resolve copper layers with thickness fallback
    num_cu = len(copper_entries)
    copper_models: List[IPC2581CopperLayer] = []
    copper_positions: List[int] = []
    for cu_idx, (pos_idx, entry, ld) in enumerate(copper_entries):
        th = entry.thickness_mm
        if th is None or th <= 0.0:
            th = DEFAULT_COPPER_THICKNESS_MM
            fallback_used = True
        side = _normalize_copper_side(ld, cu_idx, num_cu)
        polarity = (ld.polarity.strip().upper() if ld and ld.polarity else "POSITIVE")
        copper_models.append(
            IPC2581CopperLayer(
                order=cu_idx,
                name=entry.name,
                thickness_mm=float(th),
                side=side,
                polarity=polarity,
                sequence=entry.sequence,
                spec_ref=entry.spec_ref,
            )
        )
        copper_positions.append(pos_idx)

    # Estimate copper-to-copper total board thickness
    raw_overall = overall_thickness_mm if (overall_thickness_mm is not None and overall_thickness_mm > 0.0) else None
    wm = where_measured.strip().upper()
    est_board_thick = raw_overall
    if est_board_thick is not None and wm == "MASK" and mask_thickness_sum > 0.0 and est_board_thick > mask_thickness_sum:
        est_board_thick = est_board_thick - mask_thickness_sum

    # Resolve dielectric layers
    diel_models: List[IPC2581DielectricLayer] = []
    diel_positions: List[int] = []
    diel_missing_count = 0
    known_diel_sum = 0.0
    for d_idx, (pos_idx, entry, ld) in enumerate(dielectric_entries):
        spec = specs.get(entry.spec_ref)
        th = entry.thickness_mm
        if th is None or th <= 0.0:
            diel_missing_count += 1
        else:
            known_diel_sum += float(th)
        diel_models.append(
            IPC2581DielectricLayer(
                order=d_idx,
                name=entry.name,
                layer_type=_dielectric_type_label(ld, entry.name),
                thickness_mm=float(th) if (th is not None and th > 0.0) else None,
                epsilon_r=spec.epsilon_r if spec else None,
                loss_tangent=spec.loss_tangent if spec else None,
                material=spec.material if spec else "",
                sequence=entry.sequence,
            )
        )
        diel_positions.append(pos_idx)

    cu_sum = sum(c.thickness_mm or 0.0 for c in copper_models)

    # Fill missing dielectric thicknesses if possible
    if diel_missing_count > 0:
        fallback_used = True
        target_total = est_board_thick if est_board_thick is not None else DEFAULT_BOARD_THICKNESS_MM
        rem = max(0.05 * diel_missing_count, target_total - cu_sum - known_diel_sum)
        per_missing = rem / float(diel_missing_count)
        diel_models = [
            IPC2581DielectricLayer(
                order=d.order,
                name=d.name,
                layer_type=d.layer_type,
                thickness_mm=d.thickness_mm if d.thickness_mm is not None else per_missing,
                epsilon_r=d.epsilon_r,
                loss_tangent=d.loss_tangent,
                material=d.material,
                sequence=d.sequence,
            )
            for d in diel_models
        ]

    # Compute dielectric gaps between adjacent copper layers
    gaps: List[float] = []
    if num_cu >= 2:
        for i in range(num_cu - 1):
            p0 = copper_positions[i]
            p1 = copper_positions[i + 1]
            gap = 0.0
            found = False
            for d_pos, d_model in zip(diel_positions, diel_models):
                if p0 < d_pos < p1 and d_model.thickness_mm is not None and d_model.thickness_mm > 0.0:
                    gap += float(d_model.thickness_mm)
                    found = True
            gaps.append(gap if found else 0.0)

        if any(g <= 0.0 for g in gaps):
            fallback_used = True
            target_total = est_board_thick if est_board_thick is not None else DEFAULT_BOARD_THICKNESS_MM
            known_gap_sum = sum(g for g in gaps if g > 0.0)
            missing_gaps = sum(1 for g in gaps if g <= 0.0)
            rem_gap = max(0.05 * missing_gaps, target_total - cu_sum - known_gap_sum)
            fill_gap = rem_gap / float(missing_gaps) if missing_gaps > 0 else 0.0
            gaps = [g if g > 0.0 else fill_gap for g in gaps]

    if est_board_thick is None:
        total_from_layers = cu_sum + sum(gaps)
        if total_from_layers > 0.0:
            est_board_thick = total_from_layers
        elif num_cu > 0:
            est_board_thick = DEFAULT_BOARD_THICKNESS_MM
            fallback_used = True

    return IPC2581Stackup(
        name=stackup_name,
        copper_layers=tuple(copper_models),
        dielectric_layers=tuple(diel_models),
        dielectric_gaps_mm=tuple(gaps),
        board_thickness_mm=est_board_thick,
        overall_thickness_mm=raw_overall,
        where_measured=where_measured,
        thickness_fallback_used=fallback_used,
    )


def resolve_layer_span(
    span_from: Optional[str],
    span_to: Optional[str],
    copper_names: Sequence[str],
) -> Tuple[str, ...]:
    """Resolve an inclusive tuple of copper layer names from ``span_from`` to ``span_to``.

    Supports through-hole, blind, and buried spans regardless of top-to-bottom
    or bottom-to-top ordering in the source file.
    """
    if not copper_names:
        return ()
    if not span_from and not span_to:
        return tuple(copper_names)

    name_to_idx = {name: idx for idx, name in enumerate(copper_names)}
    name_to_idx_ci = {name.upper(): idx for idx, name in enumerate(copper_names)}
    name_to_idx_ci.setdefault("TOP", 0)
    name_to_idx_ci.setdefault("TOP LAYER", 0)
    name_to_idx_ci.setdefault("F.CU", 0)
    if len(copper_names) >= 2:
        name_to_idx_ci.setdefault("BOTTOM", len(copper_names) - 1)
        name_to_idx_ci.setdefault("BOTTOM LAYER", len(copper_names) - 1)
        name_to_idx_ci.setdefault("B.CU", len(copper_names) - 1)

    def _lookup(ref: Optional[str]) -> Optional[int]:
        if not ref:
            return None
        if ref in name_to_idx:
            return name_to_idx[ref]
        return name_to_idx_ci.get(ref.strip().upper())

    i0 = _lookup(span_from)
    i1 = _lookup(span_to)
    if i0 is None and i1 is None:
        return tuple(copper_names)
    if i0 is None:
        return (copper_names[i1],)  # type: ignore[index]
    if i1 is None:
        return (copper_names[i0],)
    lo, hi = min(i0, i1), max(i0, i1)
    return tuple(copper_names[lo : hi + 1])
