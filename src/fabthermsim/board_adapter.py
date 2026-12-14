"""Adapter converting parsed ``IPC2581Document`` models into a KiCad-compatible board.

All IPC-2581 coordinates are stored in Y-up millimeters. This module handles the
consistent coordinate conversion to KiCad's Y-down internal units
(``1 mm = 1,000,000 nm``) across pads, rotations, traces, arcs, vias, zones,
cutouts, negative-polarity clearances, drawings, and bounding boxes.
"""

from __future__ import annotations

import math
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple, Union

from . import pcbnew_shim
from .ipc2581.models import (
    BoundingBox,
    IPC2581Arc,
    IPC2581Component,
    IPC2581CopperLayer,
    IPC2581Document,
    IPC2581DocumentShape,
    IPC2581Pad,
    IPC2581Trace,
    IPC2581ViaOrHole,
    IPC2581Zone,
    Point2D,
    Polygon2D,
    PrimitiveShape,
)


def _active_pcbnew():
    """Return the active ``pcbnew`` module (real KiCad or compatibility shim)."""
    pcb = pcbnew_shim.ensure_pcbnew_shim()
    if getattr(pcb, "EDA_RECT", None) is None:
        return pcbnew_shim
    return pcb


def _make_netinfo(pcb: Any, net_name: str, net_code: int) -> Any:
    """Construct a ``NETINFO_ITEM`` compatible with both the shim and KiCad SWIG."""
    try:
        return pcb.NETINFO_ITEM(net_name, net_code)
    except TypeError:
        return pcbnew_shim.NETINFO_ITEM(net_name, net_code)


def _make_lset(pcb: Any, layer_ids: Iterable[int]) -> Any:
    """Construct a ``pcbnew.LSET`` compatible with both the shim and KiCad SWIG."""
    ids = [int(lid) for lid in layer_ids]
    try:
        return pcb.LSET(ids)
    except TypeError:
        lset = pcb.LSET()
        for lid in ids:
            lset.AddLayer(lid)
        return lset


def _mm_to_iu(val_mm: float) -> int:
    """Convert millimeters to KiCad nanometers."""
    return int(round(float(val_mm) * pcbnew_shim.IU_PER_MM))


def _x_iu(x_mm: float) -> int:
    """Convert IPC-2581 X coordinate (mm) to KiCad internal units (nm)."""
    return _mm_to_iu(x_mm)


def _y_iu(y_mm_up: float) -> int:
    """Flip IPC-2581 Y-up (mm) to KiCad Y-down internal units (nm)."""
    return _mm_to_iu(-float(y_mm_up))


def _point_yup_to_vec(pt: Point2D) -> Any:
    """Convert an IPC-2581 Y-up ``Point2D`` to a KiCad Y-down ``VECTOR2I``."""
    pcb = _active_pcbnew()
    return pcb.VECTOR2I(_x_iu(pt.x_mm), _y_iu(pt.y_mm))


def _bbox_yup_to_eda_rect(
    x_min_mm: float,
    y_min_mm: float,
    x_max_mm: float,
    y_max_mm: float,
) -> Any:
    """Convert an IPC-2581 Y-up bounding box (mm) to a KiCad Y-down ``EDA_RECT``."""
    pcb = _active_pcbnew()
    x0 = _x_iu(x_min_mm)
    x1 = _x_iu(x_max_mm)
    y0 = _y_iu(y_max_mm)
    y1 = _y_iu(y_min_mm)
    return pcb.EDA_RECT(x0, y0, max(0, x1 - x0), max(0, y1 - y0))


def _polygon_to_ydown_pts_iu(points: Sequence[Point2D]) -> List[Tuple[int, int]]:
    """Convert Y-up mm points to Y-down nm tuples."""
    return [(_x_iu(p.x_mm), _y_iu(p.y_mm)) for p in points]


def _point_in_polygon_2d(px: float, py: float, poly_pts: Sequence[Tuple[float, float]]) -> bool:
    """Even-odd ray casting test for point ``(px, py)`` in polygon ``poly_pts``."""
    n = len(poly_pts)
    if n < 3:
        return False
    inside = False
    x0, y0 = poly_pts[-1]
    for x1, y1 in poly_pts:
        if (y1 > py) != (y0 > py):
            x_intersect = (x0 - x1) * (py - y1) / (y0 - y1) + x1
            if px < x_intersect:
                inside = not inside
        x0, y0 = x1, y1
    return inside


def _polygon_yup_to_chain(points: Sequence[Point2D]) -> Any:
    """Convert a sequence of Y-up ``Point2D`` to a KiCad ``SHAPE_LINE_CHAIN``."""
    pcb = _active_pcbnew()
    chain = pcb.SHAPE_LINE_CHAIN()
    for pt in points:
        chain.Append(_x_iu(pt.x_mm), _y_iu(pt.y_mm))
    return chain


def _transform_local_offset_yup(
    offset_mm: Point2D,
    rotation_deg: float,
    mirror: bool,
) -> Tuple[float, float]:
    """Apply IPC-2581 local mirror (x -> -x) and CCW rotation in Y-up coordinates."""
    lx = -float(offset_mm.x_mm) if mirror else float(offset_mm.x_mm)
    ly = float(offset_mm.y_mm)
    if rotation_deg == 0.0:
        return lx, ly
    rad = math.radians(float(rotation_deg))
    c = math.cos(rad)
    s = math.sin(rad)
    return lx * c - ly * s, lx * s + ly * c


def _segment_to_polygon_yup(
    start: Point2D,
    end: Point2D,
    width_mm: float,
    cap_segments: int = 8,
) -> Polygon2D:
    """Expand a trace segment into a rounded-cap closed ``Polygon2D`` in Y-up mm."""
    r = max(0.5 * float(width_mm), 1e-4)
    dx = end.x_mm - start.x_mm
    dy = end.y_mm - start.y_mm
    length = math.hypot(dx, dy)
    pts: List[Point2D] = []
    if length <= 1e-9:
        for i in range(max(8, cap_segments * 2)):
            ang = 2.0 * math.pi * i / float(max(8, cap_segments * 2))
            pts.append(Point2D(start.x_mm + r * math.cos(ang), start.y_mm + r * math.sin(ang)))
        return Polygon2D(points=tuple(pts))

    base_ang = math.atan2(dy, dx)
    for i in range(cap_segments + 1):
        ang = base_ang - 0.5 * math.pi + math.pi * i / float(cap_segments)
        pts.append(Point2D(end.x_mm + r * math.cos(ang), end.y_mm + r * math.sin(ang)))
    for i in range(cap_segments + 1):
        ang = base_ang + 0.5 * math.pi + math.pi * i / float(cap_segments)
        pts.append(Point2D(start.x_mm + r * math.cos(ang), start.y_mm + r * math.sin(ang)))
    return Polygon2D(points=tuple(pts))


def _arc_to_polygon_yup(
    arc: IPC2581Arc,
    steps: int = 16,
) -> Polygon2D:
    """Expand a circular arc into a thickened closed ``Polygon2D`` in Y-up mm."""
    r_trace = max(0.5 * float(arc.width_mm), 1e-4)
    cx, cy = arc.center.x_mm, arc.center.y_mm
    r_arc = math.hypot(arc.start.x_mm - cx, arc.start.y_mm - cy)
    if r_arc <= 1e-9:
        return _segment_to_polygon_yup(arc.start, arc.end, arc.width_mm)

    a0 = math.atan2(arc.start.y_mm - cy, arc.start.x_mm - cx)
    a1 = math.atan2(arc.end.y_mm - cy, arc.end.x_mm - cx)
    tau = 2.0 * math.pi
    if arc.clockwise:
        span = -((a0 - a1) % tau)
        if span == 0.0 and (abs(arc.start.x_mm - arc.end.x_mm) < 1e-9 and abs(arc.start.y_mm - arc.end.y_mm) < 1e-9):
            span = -tau
    else:
        span = (a1 - a0) % tau
        if span == 0.0 and (abs(arc.start.x_mm - arc.end.x_mm) < 1e-9 and abs(arc.start.y_mm - arc.end.y_mm) < 1e-9):
            span = tau

    n = max(6, int(math.ceil(abs(span) / (math.pi / 12.0))))
    outer_pts: List[Point2D] = []
    inner_pts: List[Point2D] = []
    r_out = r_arc + r_trace
    r_in = max(0.0, r_arc - r_trace)
    for i in range(n + 1):
        ang = a0 + span * (i / float(n))
        ca, sa = math.cos(ang), math.sin(ang)
        outer_pts.append(Point2D(cx + r_out * ca, cy + r_out * sa))
        inner_pts.append(Point2D(cx + r_in * ca, cy + r_in * sa))
    inner_pts.reverse()
    return Polygon2D(points=tuple(outer_pts + inner_pts))


def _pad_to_polygon_yup(pad: IPC2581Pad) -> Optional[Polygon2D]:
    """Convert a pad (e.g., negative anti-pad) into a closed ``Polygon2D`` in Y-up mm."""
    if pad.custom_polygon is not None and len(pad.custom_polygon.points) >= 3:
        return pad.custom_polygon

    shape = (pad.shape or "RECT_CENTER").upper()
    w = max(0.0, float(pad.width_mm))
    h = max(0.0, float(pad.height_mm))
    if w <= 0.0 and h <= 0.0:
        return None

    cx, cy = pad.x_mm, pad.y_mm
    if pad.primitive is not None:
        ox, oy = _transform_local_offset_yup(
            pad.primitive.center_offset_mm, pad.rotation_deg, pad.mirror
        )
        cx += ox
        cy += oy

    if shape == "CIRCLE":
        r = 0.5 * max(w, h)
        pts = tuple(
            Point2D(cx + r * math.cos(2.0 * math.pi * i / 24.0), cy + r * math.sin(2.0 * math.pi * i / 24.0))
            for i in range(24)
        )
        return Polygon2D(points=pts)

    hw, hh = 0.5 * w, 0.5 * h
    local_pts = [
        Point2D(-hw, -hh),
        Point2D(hw, -hh),
        Point2D(hw, hh),
        Point2D(-hw, hh),
    ]
    rad = math.radians(float(pad.rotation_deg))
    c, s = math.cos(rad), math.sin(rad)
    world_pts = tuple(
        Point2D(cx + p.x_mm * c - p.y_mm * s, cy + p.x_mm * s + p.y_mm * c)
        for p in local_pts
    )
    return Polygon2D(points=world_pts)


def _bboxes_overlap(a: BoundingBox, b: BoundingBox) -> bool:
    """Return ``True`` if two Y-up bounding boxes intersect or touch."""
    return not (
        a.x_max_mm < b.x_min_mm
        or a.x_min_mm > b.x_max_mm
        or a.y_max_mm < b.y_min_mm
        or a.y_min_mm > b.y_max_mm
    )


# ---------------------------------------------------------------------------
# Duck-typed KiCad board primitives
# ---------------------------------------------------------------------------
class PCB_TRACK:
    """Duck-typed ``pcbnew.PCB_TRACK`` wrapping an ``IPC2581Trace``."""

    def __init__(
        self,
        start_iu: Any,
        end_iu: Any,
        width_iu: int,
        layer_id: int,
        net_name: str = "",
        net_code: int = 0,
    ) -> None:
        pcb = _active_pcbnew()
        self._start = start_iu
        self._end = end_iu
        self._width = max(0, int(width_iu))
        self._layer = int(layer_id)
        self._net_name = str(net_name or "")
        self._net_code = int(net_code)
        self._net = _make_netinfo(pcb, self._net_name, self._net_code)

        half_w = (self._width + 1) // 2
        x0 = min(int(start_iu.x), int(end_iu.x)) - half_w
        y0 = min(int(start_iu.y), int(end_iu.y)) - half_w
        x1 = max(int(start_iu.x), int(end_iu.x)) + half_w
        y1 = max(int(start_iu.y), int(end_iu.y)) + half_w
        self._bbox = pcb.EDA_RECT(x0, y0, max(1, x1 - x0), max(1, y1 - y0))

    def GetStart(self) -> Any:
        return self._start

    def GetEnd(self) -> Any:
        return self._end

    def GetWidth(self) -> int:
        return self._width

    def GetLayer(self) -> int:
        return self._layer

    def GetNetname(self) -> str:
        return self._net_name

    def GetNetCode(self) -> int:
        return self._net_code

    def GetNet(self) -> Any:
        return self._net

    def GetBoundingBox(self) -> Any:
        return self._bbox


class PCB_ARC:
    """Duck-typed ``pcbnew.PCB_ARC`` wrapping an ``IPC2581Arc``."""

    def __init__(
        self,
        start_iu: Any,
        mid_iu: Any,
        end_iu: Any,
        width_iu: int,
        layer_id: int,
        net_name: str = "",
        net_code: int = 0,
        bbox: Optional[Any] = None,
    ) -> None:
        pcb = _active_pcbnew()
        self._start = start_iu
        self._mid = mid_iu
        self._end = end_iu
        self._width = max(0, int(width_iu))
        self._layer = int(layer_id)
        self._net_name = str(net_name or "")
        self._net_code = int(net_code)
        self._net = _make_netinfo(pcb, self._net_name, self._net_code)

        if bbox is not None:
            self._bbox = bbox
        else:
            half_w = (self._width + 1) // 2
            xs = [int(start_iu.x), int(mid_iu.x), int(end_iu.x)]
            ys = [int(start_iu.y), int(mid_iu.y), int(end_iu.y)]
            x0, x1 = min(xs) - half_w, max(xs) + half_w
            y0, y1 = min(ys) - half_w, max(ys) + half_w
            self._bbox = pcb.EDA_RECT(x0, y0, max(1, x1 - x0), max(1, y1 - y0))

    def GetStart(self) -> Any:
        return self._start

    def GetMid(self) -> Any:
        return self._mid

    def GetEnd(self) -> Any:
        return self._end

    def GetWidth(self) -> int:
        return self._width

    def GetLayer(self) -> int:
        return self._layer

    def GetNetname(self) -> str:
        return self._net_name

    def GetNetCode(self) -> int:
        return self._net_code

    def GetNet(self) -> Any:
        return self._net

    def GetBoundingBox(self) -> Any:
        return self._bbox


class PCB_VIA:
    """Duck-typed ``pcbnew.PCB_VIA`` (type name intentionally contains ``VIA``)."""

    def __init__(
        self,
        pos_iu: Any,
        drill_iu: int,
        default_width_iu: int,
        layer_ids: Sequence[int],
        per_layer_widths_iu: Optional[Dict[int, int]] = None,
        net_name: str = "",
        net_code: int = 0,
    ) -> None:
        pcb = _active_pcbnew()
        self._pos = pos_iu
        self._drill = max(0, int(drill_iu))
        self._default_width = max(self._drill, int(default_width_iu))
        self._layers = list(layer_ids)
        self._layer_set = _make_lset(pcb, self._layers)
        self._per_layer_widths = dict(per_layer_widths_iu or {})
        self._net_name = str(net_name or "")
        self._net_code = int(net_code)
        self._net = _make_netinfo(pcb, self._net_name, self._net_code)

        max_w = max([self._default_width] + list(self._per_layer_widths.values()))
        half_w = (max_w + 1) // 2
        self._bbox = pcb.EDA_RECT(
            int(pos_iu.x) - half_w,
            int(pos_iu.y) - half_w,
            max(1, 2 * half_w),
            max(1, 2 * half_w),
        )

    def GetPosition(self) -> Any:
        return self._pos

    def GetWidth(self, layer_id: Optional[int] = None) -> int:
        if layer_id is not None and int(layer_id) in self._per_layer_widths:
            return self._per_layer_widths[int(layer_id)]
        return self._default_width

    def GetDrillValue(self) -> int:
        return self._drill

    def GetDrill(self) -> int:
        return self._drill

    def GetLayer(self) -> int:
        return self._layers[0] if self._layers else pcbnew_shim.F_Cu

    def GetLayerSet(self) -> Any:
        return self._layer_set

    def GetLayerPair(self) -> Tuple[int, int]:
        if not self._layers:
            return (pcbnew_shim.F_Cu, pcbnew_shim.B_Cu)
        return (self._layers[0], self._layers[-1])

    def GetNetname(self) -> str:
        return self._net_name

    def GetNetCode(self) -> int:
        return self._net_code

    def GetNet(self) -> Any:
        return self._net

    def GetBoundingBox(self) -> Any:
        return self._bbox


class PAD:
    """Duck-typed ``pcbnew.PAD`` wrapping an ``IPC2581Pad``."""

    def __init__(
        self,
        pad_model: IPC2581Pad,
        parent_fp: Any,
        layer_ids: Sequence[int],
        primary_layer_id: int,
        net_code: int = 0,
        layer_id_to_name: Optional[Dict[int, str]] = None,
        pad_number_override: Optional[str] = None,
    ) -> None:
        pcb = _active_pcbnew()
        self._model = pad_model
        self._parent = parent_fp
        self._layer_ids = list(layer_ids)
        self._primary_layer = int(primary_layer_id)
        self._net_name = str(pad_model.net_name or "")
        self._net_code = int(net_code)
        self._net = _make_netinfo(pcb, self._net_name, self._net_code)
        self._selected = False
        self._layer_id_to_name = dict(layer_id_to_name or {})
        self._pad_number = (
            str(pad_number_override)
            if pad_number_override is not None
            else str(pad_model.pin or "")
        )

        self._pos = pcb.VECTOR2I(_x_iu(pad_model.x_mm), _y_iu(pad_model.y_mm))
        self._shape_pos = self._compute_shape_pos(pad_model.primitive)
        self._attribute = self._resolve_attribute(pcb, pad_model)
        self._layer_set = _make_lset(
            pcb, [] if self._attribute == pcb.PAD_ATTRIB_NPTH else self._layer_ids
        )
        self._drill_size = pcb.VECTOR2I(
            _mm_to_iu(pad_model.drill_x_mm),
            _mm_to_iu(pad_model.drill_y_mm if pad_model.drill_y_mm > 0.0 else pad_model.drill_x_mm),
        )
        self._size = pcb.VECTOR2I(
            _mm_to_iu(pad_model.width_mm),
            _mm_to_iu(pad_model.height_mm),
        )
        self._orientation_deg = float(pad_model.rotation_deg)
        self._shape, self._chamfer_positions = self._resolve_shape(pcb, pad_model)
        self._corner_radius_iu = _mm_to_iu(pad_model.corner_radius_mm)
        self._chamfer_ratio = float(pad_model.chamfer_ratio)

        # Precompute custom hit-test geometry in KiCad Y-down mm if needed
        self._custom_polygons_mm: List[Tuple[List[Tuple[float, float]], List[List[Tuple[float, float]]]]] = []
        if self._shape == pcb.PAD_SHAPE_CUSTOM:
            self._prepare_custom_polygons()

        self._bbox = self._compute_bbox(pcb)

    @staticmethod
    def _resolve_attribute(pcb: Any, m: IPC2581Pad) -> int:
        status = (m.plating_status or "").upper()
        if status == "NONPLATED":
            return pcb.PAD_ATTRIB_NPTH
        if status in ("PLATED", "VIA") or m.drill_x_mm > 0.0 or m.drill_y_mm > 0.0:
            return pcb.PAD_ATTRIB_PTH
        return pcb.PAD_ATTRIB_SMD

    @staticmethod
    def _resolve_shape(pcb: Any, m: IPC2581Pad) -> Tuple[int, int]:
        shape_str = (m.shape or "RECT_CENTER").upper()
        chamfer_pos = int(m.chamfer_positions)
        if m.mirror and chamfer_pos:
            # Mirror across X swaps left <-> right bits: 1<->2, 4<->8
            mirrored = 0
            if chamfer_pos & 1:
                mirrored |= 2
            if chamfer_pos & 2:
                mirrored |= 1
            if chamfer_pos & 4:
                mirrored |= 8
            if chamfer_pos & 8:
                mirrored |= 4
            chamfer_pos = mirrored

        if m.custom_polygon is not None and len(m.custom_polygon.points) >= 3:
            if shape_str in ("POLYGON", "CONTOUR", "DIAMOND", "OCTAGON", "DONUT", "THERMAL", "BUTTERFLY", "USER_SPECIAL"):
                return pcb.PAD_SHAPE_CUSTOM, chamfer_pos

        if shape_str == "CIRCLE":
            return pcb.PAD_SHAPE_CIRCLE, 0
        if shape_str in ("RECT_CENTER", "RECT_CORNER", "RECT", "RECTANGLE"):
            return pcb.PAD_SHAPE_RECT, 0
        if shape_str == "OVAL":
            return pcb.PAD_SHAPE_OVAL, 0
        if shape_str == "RECT_ROUND":
            prim = m.primitive
            if prim is not None and not (
                prim.round_upper_left
                and prim.round_upper_right
                and prim.round_lower_left
                and prim.round_lower_right
            ) and m.corner_radius_mm > 0.0:
                return pcb.PAD_SHAPE_CUSTOM, 0
            return pcb.PAD_SHAPE_ROUNDRECT, 0
        if shape_str == "RECT_CHAMFER":
            return pcb.PAD_SHAPE_CHAMFERED_RECT, chamfer_pos
        return pcb.PAD_SHAPE_CUSTOM, chamfer_pos

    def _compute_shape_pos(self, prim: Optional[PrimitiveShape]) -> Any:
        pcb = _active_pcbnew()
        cx = float(self._model.x_mm)
        cy = float(self._model.y_mm)
        if prim is not None and (
            prim.center_offset_mm.x_mm != 0.0 or prim.center_offset_mm.y_mm != 0.0
        ):
            ox, oy = _transform_local_offset_yup(
                prim.center_offset_mm, self._model.rotation_deg, self._model.mirror
            )
            cx += ox
            cy += oy
        return pcb.VECTOR2I(_x_iu(cx), _y_iu(cy))

    def _prepare_custom_polygons(self) -> None:
        m = self._model
        if m.custom_polygon is not None and len(m.custom_polygon.points) >= 3:
            outer = [(float(p.x_mm), -float(p.y_mm)) for p in m.custom_polygon.points]
            holes = [
                [(float(p.x_mm), -float(p.y_mm)) for p in hole]
                for hole in m.custom_polygon.cutouts
                if len(hole) >= 3
            ]
            self._custom_polygons_mm.append((outer, holes))
        elif m.primitive is not None and m.primitive.polygon is not None and len(m.primitive.polygon.points) >= 3:
            cx, cy = m.x_mm, m.y_mm
            rad = math.radians(float(m.rotation_deg))
            c, s = math.cos(rad), math.sin(rad)

            def _to_world_ydown(pt: Point2D) -> Tuple[float, float]:
                lx = -pt.x_mm if m.mirror else pt.x_mm
                ly = pt.y_mm
                wx = cx + lx * c - ly * s
                wy = cy + lx * s + ly * c
                return (wx, -wy)

            outer = [_to_world_ydown(p) for p in m.primitive.polygon.points]
            holes = [
                [_to_world_ydown(p) for p in hole]
                for hole in m.primitive.polygon.cutouts
                if len(hole) >= 3
            ]
            self._custom_polygons_mm.append((outer, holes))

    def _compute_bbox(self, pcb: Any) -> Any:
        if self._custom_polygons_mm:
            xs = [pt[0] for outer, _ in self._custom_polygons_mm for pt in outer]
            ys = [pt[1] for outer, _ in self._custom_polygons_mm for pt in outer]
            if xs and ys:
                x0 = _mm_to_iu(min(xs))
                y0 = _mm_to_iu(min(ys))
                x1 = _mm_to_iu(max(xs))
                y1 = _mm_to_iu(max(ys))
                return pcb.EDA_RECT(x0, y0, max(1, x1 - x0), max(1, y1 - y0))

        w = max(0.0, float(self._model.width_mm))
        h = max(0.0, float(self._model.height_mm))
        if self._shape == pcb.PAD_SHAPE_CIRCLE:
            d = max(w, h)
            w_rot, h_rot = d, d
        else:
            rad = math.radians(self._orientation_deg)
            ca = abs(math.cos(rad))
            sa = abs(math.sin(rad))
            w_rot = w * ca + h * sa
            h_rot = w * sa + h * ca
        hw_iu = max(1, _mm_to_iu(0.5 * w_rot))
        hh_iu = max(1, _mm_to_iu(0.5 * h_rot))
        return pcb.EDA_RECT(
            int(self._shape_pos.x) - hw_iu,
            int(self._shape_pos.y) - hh_iu,
            2 * hw_iu,
            2 * hh_iu,
        )

    def GetNumber(self) -> str:
        return self._pad_number

    def GetPosition(self) -> Any:
        return self._pos

    def ShapePos(self, layer_id: Optional[int] = None) -> Any:
        if layer_id is not None and self._model.per_layer_shapes:
            lname = self._layer_id_to_name.get(int(layer_id))
            if lname and lname in self._model.per_layer_shapes:
                return self._compute_shape_pos(self._model.per_layer_shapes[lname])
        return self._shape_pos

    def GetShapePos(self) -> Any:
        return self._shape_pos

    def GetOffset(self) -> Any:
        pcb = _active_pcbnew()
        return pcb.VECTOR2I(0, 0)

    def GetLayer(self) -> int:
        return self._primary_layer

    def GetLayerSet(self) -> Any:
        return self._layer_set

    def GetAttribute(self) -> int:
        return self._attribute

    def GetDrillSize(self) -> Any:
        return self._drill_size

    def GetSize(self) -> Any:
        return self._size

    def GetShape(self) -> int:
        return self._shape

    def GetOrientationDegrees(self) -> float:
        return self._orientation_deg

    def GetOrientation(self) -> Any:
        pcb = _active_pcbnew()
        return pcb.EDA_ANGLE(self._orientation_deg, pcb.DEGREES_T)

    def GetRoundRectCornerRadius(self) -> int:
        return self._corner_radius_iu

    def GetRoundRectRadiusRatio(self) -> float:
        min_dim = min(float(self._model.width_mm), float(self._model.height_mm))
        if min_dim <= 0.0:
            return 0.0
        return max(0.0, min(0.5, float(self._model.corner_radius_mm) / min_dim))

    def GetChamferRectRatio(self) -> float:
        return self._chamfer_ratio

    def GetChamferPositions(self) -> int:
        return self._chamfer_positions

    def HitTest(self, pos: Any, accuracy: int = 0, layer_id: Optional[int] = None) -> bool:
        _ = (accuracy, layer_id)
        px_mm = float(pos.x) * pcbnew_shim.MM_PER_IU
        py_mm = float(pos.y) * pcbnew_shim.MM_PER_IU
        if self._custom_polygons_mm:
            for outer, holes in self._custom_polygons_mm:
                if _point_in_polygon_2d(px_mm, py_mm, outer):
                    if not any(_point_in_polygon_2d(px_mm, py_mm, h) for h in holes):
                        return True
            return False

        # Fallback: rotated bounding rectangle / donut / selective roundrect
        cx = float(self._shape_pos.x) * pcbnew_shim.MM_PER_IU
        cy = float(self._shape_pos.y) * pcbnew_shim.MM_PER_IU
        dx = px_mm - cx
        dy = py_mm - cy
        rad = math.radians(self._orientation_deg)
        ca, sa = math.cos(rad), math.sin(rad)
        lx = ca * dx - sa * dy
        ly = sa * dx + ca * dy
        hw = 0.5 * max(0.0, float(self._model.width_mm))
        hh = 0.5 * max(0.0, float(self._model.height_mm))

        shape_str = (self._model.shape or "").upper()
        if shape_str == "DONUT" and self._model.primitive is not None:
            r_out = 0.5 * max(self._model.primitive.diameter_mm, float(self._model.width_mm))
            r_in = 0.5 * max(0.0, self._model.primitive.inner_diameter_mm)
            d2 = dx * dx + dy * dy
            return (r_in * r_in) <= d2 <= (r_out * r_out)
        if shape_str == "DIAMOND" and hw > 0.0 and hh > 0.0:
            return (abs(lx) / hw + abs(ly) / hh) <= 1.0 + 1e-9

        return abs(lx) <= hw + 1e-9 and abs(ly) <= hh + 1e-9

    def GetBoundingBox(self) -> Any:
        return self._bbox

    def GetNetname(self) -> str:
        return self._net_name

    def GetNetCode(self) -> int:
        return self._net_code

    def GetNet(self) -> Any:
        return self._net

    def GetParent(self) -> Any:
        return self._parent

    def IsSelected(self) -> bool:
        return self._selected

    def SetSelected(self, selected: bool = True) -> None:
        self._selected = bool(selected)


class FOOTPRINT:
    """Duck-typed ``pcbnew.FOOTPRINT`` wrapping an ``IPC2581Component``."""

    def __init__(
        self,
        refdes: str,
        value: str = "",
        footprint_name: str = "",
        layer_id: int = pcbnew_shim.F_Cu,
        pos_iu: Optional[Any] = None,
    ) -> None:
        pcb = _active_pcbnew()
        self._refdes = str(refdes or "")
        self._value = str(value or "")
        self._fpid = pcb.LIB_ID("", str(footprint_name or ""))
        self._layer = int(layer_id)
        self._pos = pos_iu if pos_iu is not None else pcb.VECTOR2I(0, 0)
        self._pads: List[PAD] = []

    def add_pad(self, pad: PAD) -> None:
        """Append a pad owned by this footprint."""
        self._pads.append(pad)

    def GetReference(self) -> str:
        return self._refdes

    def GetValue(self) -> str:
        return self._value

    def GetFPID(self) -> Any:
        return self._fpid

    def GetLayer(self) -> int:
        return self._layer

    def GetPosition(self) -> Any:
        return self._pos

    def Pads(self) -> List[PAD]:
        return self._pads


class ZONE:
    """Duck-typed filled ``pcbnew.ZONE`` backed by a ``SHAPE_POLY_SET``."""

    def __init__(
        self,
        layer_id: int,
        poly_set: Any,
        bbox: Any,
        net_name: str = "",
        net_code: int = 0,
        priority: int = 0,
    ) -> None:
        pcb = _active_pcbnew()
        self._layer = int(layer_id)
        self._layer_set = _make_lset(pcb, [self._layer])
        self._poly_set = poly_set
        self._bbox = bbox
        self._net_name = str(net_name or "")
        self._net_code = int(net_code)
        self._net = _make_netinfo(pcb, self._net_name, self._net_code)
        self._priority = int(priority)

    def GetLayer(self) -> int:
        return self._layer

    def GetLayerSet(self) -> Any:
        return self._layer_set

    def IsOnLayer(self, layer_id: int) -> bool:
        return int(layer_id) == self._layer

    def IsFilled(self) -> bool:
        return True

    def GetFilledPolysList(self, layer_id: Optional[int] = None) -> Any:
        if layer_id is not None and int(layer_id) != self._layer:
            pcb = _active_pcbnew()
            return pcb.SHAPE_POLY_SET()
        return self._poly_set

    def Outline(self) -> Any:
        return self._poly_set

    def GetBoundingBox(self) -> Any:
        return self._bbox

    def GetNetname(self) -> str:
        return self._net_name

    def GetNetCode(self) -> int:
        return self._net_code

    def GetNet(self) -> Any:
        return self._net

    def GetAssignedPriority(self) -> int:
        return self._priority

    def GetIsRuleArea(self) -> bool:
        return False

    def GetIsKeepout(self) -> bool:
        return False


class PCB_SHAPE:
    """Duck-typed ``pcbnew.PCB_SHAPE`` drawing (used for ``User.Eco1`` thermal pads)."""

    def __init__(
        self,
        layer_id: int,
        bbox: Any,
        shape_name: str = "RECT",
        heatsink_polygon_mm: Optional[Sequence[Sequence[float]]] = None,
    ) -> None:
        self._layer = int(layer_id)
        self._bbox = bbox
        self._shape_name = str(shape_name)
        self.heatsink_polygon_mm: Optional[Tuple[Tuple[float, float], ...]] = (
            tuple((float(p[0]), float(p[1])) for p in heatsink_polygon_mm)
            if heatsink_polygon_mm is not None and len(heatsink_polygon_mm) >= 3
            else None
        )

    def GetLayer(self) -> int:
        return self._layer

    def GetBoundingBox(self) -> Any:
        return self._bbox

    def GetShape(self) -> str:
        return self._shape_name

    def GetPolyShape(self) -> Any:
        """Return a ``SHAPE_POLY_SET`` in KiCad internal units for polygon shapes."""
        pcb = _active_pcbnew()
        poly_set = pcb.SHAPE_POLY_SET()
        if self.heatsink_polygon_mm and len(self.heatsink_polygon_mm) >= 3:
            chain = pcb.SHAPE_LINE_CHAIN()
            for x_mm, y_mm in self.heatsink_polygon_mm:
                chain.Append(_mm_to_iu(x_mm), _mm_to_iu(y_mm))
            poly_set.AddOutline(chain)
        return poly_set

    def GetStart(self) -> Any:
        return self._bbox.GetOrigin()

    def GetEnd(self) -> Any:
        pcb = _active_pcbnew()
        return pcb.VECTOR2I(self._bbox.GetRight(), self._bbox.GetBottom())

    def GetCenter(self) -> Any:
        return self._bbox.GetCenter()

    def GetPosition(self) -> Any:
        return self._bbox.GetCenter()


# ---------------------------------------------------------------------------
# Board adapter & negative polarity / stackup resolution
# ---------------------------------------------------------------------------
def _assign_copper_layer_ids(
    copper_layers: Sequence[IPC2581CopperLayer],
    pcb: Any,
) -> Tuple[List[int], Dict[str, int], Dict[int, str]]:
    """Map ordered IPC-2581 copper layers (top->bottom) to KiCad layer IDs."""
    n = len(copper_layers)
    if n == 0:
        f_cu = int(getattr(pcb, "F_Cu", pcbnew_shim.F_Cu))
        b_cu = int(getattr(pcb, "B_Cu", pcbnew_shim.B_Cu))
        return [f_cu, b_cu], {"F.Cu": f_cu, "B.Cu": b_cu}, {f_cu: "F.Cu", b_cu: "B.Cu"}

    if n > 32:
        raise ValueError(f"KiCad supports at most 32 copper layers, got {n}.")

    f_cu = int(getattr(pcb, "F_Cu", pcbnew_shim.F_Cu))
    b_cu = int(getattr(pcb, "B_Cu", pcbnew_shim.B_Cu))

    copper_ids: List[int] = []
    name_to_id: Dict[str, int] = {}
    id_to_name: Dict[int, str] = {}

    for idx, layer in enumerate(copper_layers):
        if n == 1:
            lid = f_cu
        elif idx == 0:
            lid = f_cu
        elif idx == n - 1:
            lid = b_cu
        else:
            in_attr = f"In{idx}_Cu"
            lid = int(getattr(pcb, in_attr, idx))

        copper_ids.append(lid)
        id_to_name[lid] = layer.name
        name_to_id[layer.name] = lid
        name_to_id[layer.name.upper()] = lid

    # Canonical aliases if IPC-2581 used non-KiCad layer names (e.g., TOP/BOTTOM)
    top_lid = copper_ids[0]
    bot_lid = copper_ids[-1]
    for idx, layer in enumerate(copper_layers):
        if (layer.side or "").strip().upper() == "TOP":
            top_lid = copper_ids[idx]
            break
    for idx in range(len(copper_layers) - 1, -1, -1):
        if (copper_layers[idx].side or "").strip().upper() == "BOTTOM":
            bot_lid = copper_ids[idx]
            break

    name_to_id.setdefault("F.Cu", top_lid)
    name_to_id.setdefault("F.CU", top_lid)
    name_to_id.setdefault("TOP", top_lid)
    name_to_id.setdefault("TOP LAYER", top_lid)
    if len(copper_ids) >= 2:
        name_to_id.setdefault("B.Cu", bot_lid)
        name_to_id.setdefault("B.CU", bot_lid)
        name_to_id.setdefault("BOTTOM", bot_lid)
        name_to_id.setdefault("BOTTOM LAYER", bot_lid)
    for idx in range(1, max(0, len(copper_ids) - 1)):
        alias = f"In{idx}.Cu"
        name_to_id.setdefault(alias, copper_ids[idx])
        name_to_id.setdefault(alias.upper(), copper_ids[idx])

    return copper_ids, name_to_id, id_to_name


def _build_stackup_info(
    doc: IPC2581Document,
    copper_ids: List[int],
    id_to_name: Dict[int, str],
    stackup_override: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Build a ``parse_stackup_from_board_file``-compatible stackup dictionary."""
    override = dict(stackup_override or {})
    st = doc.stackup

    copper_entries: List[Dict[str, Any]] = []
    cu_override = override.get("copper_thickness_mm")
    for idx, lid in enumerate(copper_ids):
        name = id_to_name.get(lid, f"Layer_{lid}")
        th_mm: Optional[float] = None
        if idx < len(st.copper_layers):
            th_mm = st.copper_layers[idx].thickness_mm
        if isinstance(cu_override, (int, float)) and cu_override > 0:
            th_mm = float(cu_override)
        elif isinstance(cu_override, (list, tuple)) and idx < len(cu_override):
            if isinstance(cu_override[idx], (int, float)) and cu_override[idx] > 0:
                th_mm = float(cu_override[idx])
        elif isinstance(cu_override, dict):
            val = cu_override.get(name) or cu_override.get(str(idx))
            if isinstance(val, (int, float)) and val > 0:
                th_mm = float(val)
        if th_mm is None or th_mm <= 0:
            th_mm = 0.035
        copper_entries.append({
            "order": idx,
            "name": name,
            "layer_id": int(lid),
            "thickness_mm": float(th_mm),
        })

    dielectrics: List[Dict[str, Any]] = []
    for d in st.dielectric_layers:
        dielectrics.append({
            "order": int(d.sequence),
            "name": d.name,
            "type": d.layer_type,
            "thickness_mm": float(d.thickness_mm) if d.thickness_mm is not None else None,
        })

    expected_gaps = max(0, len(copper_ids) - 1)
    gaps_mm: List[float] = list(st.dielectric_gaps_mm)
    gap_override = override.get("dielectric_gaps_mm")
    if isinstance(gap_override, (int, float)) and gap_override > 0:
        gaps_mm = [float(gap_override)] * expected_gaps
    elif isinstance(gap_override, (list, tuple)) and len(gap_override) == expected_gaps:
        gaps_mm = [float(g) for g in gap_override]

    board_thickness_mm = st.board_thickness_mm
    if isinstance(override.get("board_thickness_mm"), (int, float)) and override["board_thickness_mm"] > 0:
        board_thickness_mm = float(override["board_thickness_mm"])

    if len(gaps_mm) != expected_gaps or any(g <= 0.0 for g in gaps_mm):
        total_cu = sum(float(c["thickness_mm"] or 0.0) for c in copper_entries)
        total_t = float(board_thickness_mm) if (board_thickness_mm and board_thickness_mm > 0) else 1.6
        if expected_gaps > 0:
            rem = max(0.05 * expected_gaps, total_t - total_cu)
            gaps_mm = [rem / float(expected_gaps)] * expected_gaps
        else:
            gaps_mm = []

    if board_thickness_mm is None or board_thickness_mm <= 0:
        board_thickness_mm = sum(float(c["thickness_mm"] or 0.0) for c in copper_entries) + sum(gaps_mm)
        if board_thickness_mm <= 0:
            board_thickness_mm = 1.6

    return {
        "board_thickness_mm": float(board_thickness_mm),
        "copper": copper_entries,
        "dielectrics": dielectrics,
        "copper_ids": list(copper_ids),
        "dielectric_gaps_mm": gaps_mm,
        "file_layer_count": len(copper_entries) + len(dielectrics),
    }


def _collect_negative_holes_for_layer(
    layer_name: str,
    is_negative_layer: bool,
    doc: IPC2581Document,
) -> Tuple[List[Tuple[Polygon2D, BoundingBox]], List[IPC2581Zone], List[IPC2581Trace], List[IPC2581Arc]]:
    """Separate negative-polarity cutouts from positive copper on one conductor layer.

    In IPC-2581:
    - On a ``POSITIVE`` layer: ``polarity == "POSITIVE"`` adds copper and
      ``polarity == "NEGATIVE"`` removes copper (cutout holes).
    - On a ``NEGATIVE`` layer: the base plane is the board outline, ``POSITIVE``
      features act as clearances/anti-pads removing copper from the plane, and
      ``NEGATIVE`` features restore positive copper.
    """
    holes: List[Tuple[Polygon2D, BoundingBox]] = []
    pos_zones: List[IPC2581Zone] = []
    pos_traces: List[IPC2581Trace] = []
    pos_arcs: List[IPC2581Arc] = []

    def _is_clear(polarity: str) -> bool:
        pol = (polarity or "POSITIVE").upper()
        return (pol != "NEGATIVE") if is_negative_layer else (pol == "NEGATIVE")

    for z in doc.zones:
        if z.layer_ref != layer_name:
            continue
        if _is_clear(z.polarity):
            holes.append((z.polygon, z.bbox))
        else:
            pos_zones.append(z)

    for tr in doc.traces:
        if tr.layer_ref != layer_name:
            continue
        if _is_clear(tr.polarity):
            poly = _segment_to_polygon_yup(tr.start, tr.end, tr.width_mm)
            bb = poly.bbox
            if bb is not None:
                holes.append((poly, bb))
        else:
            pos_traces.append(tr)

    for arc in doc.arcs:
        if arc.layer_ref != layer_name:
            continue
        if _is_clear(arc.polarity):
            poly = _arc_to_polygon_yup(arc)
            bb = poly.bbox
            if bb is not None:
                holes.append((poly, bb))
        else:
            pos_arcs.append(arc)

    for pad in doc.pads:
        if layer_name not in pad.layer_refs:
            continue
        if _is_clear(pad.polarity):
            poly = _pad_to_polygon_yup(pad)
            if poly is not None and poly.bbox is not None:
                holes.append((poly, poly.bbox))

    return holes, pos_zones, pos_traces, pos_arcs


def _build_zones_for_layer(
    pcb: Any,
    lid: int,
    layer_name: str,
    is_negative_layer: bool,
    doc: IPC2581Document,
    net_codes: Dict[str, int],
) -> Tuple[List[ZONE], List[IPC2581Trace], List[IPC2581Arc]]:
    """Build ``ZONE`` objects (with negative cutouts merged) and positive tracks/arcs."""
    holes, pos_zones, pos_traces, pos_arcs = _collect_negative_holes_for_layer(
        layer_name, is_negative_layer, doc
    )

    if is_negative_layer:
        plane_poly: Optional[Polygon2D] = doc.board_outline
        if plane_poly is None and doc.board_bbox is not None:
            bb = doc.board_bbox
            plane_poly = Polygon2D(
                points=(
                    Point2D(bb.x_min_mm, bb.y_min_mm),
                    Point2D(bb.x_max_mm, bb.y_min_mm),
                    Point2D(bb.x_max_mm, bb.y_max_mm),
                    Point2D(bb.x_min_mm, bb.y_max_mm),
                )
            )
        if plane_poly is not None and plane_poly.bbox is not None:
            plane_net = ""
            if pos_zones:
                plane_net = pos_zones[0].net_name
            pos_zones = [
                IPC2581Zone(
                    layer_ref=layer_name,
                    polygon=plane_poly,
                    bbox=plane_poly.bbox,
                    net_name=plane_net,
                    polarity="POSITIVE",
                    geometry_usage="NEGATIVE_PLANE_BASE",
                )
            ] + pos_zones

    zones_out: List[ZONE] = []
    for z in pos_zones:
        if len(z.polygon.points) < 3:
            continue
        poly_set = pcb.SHAPE_POLY_SET()
        outer_chain = _polygon_yup_to_chain(z.polygon.points)
        hole_chains = [
            _polygon_yup_to_chain(hole)
            for hole in z.polygon.cutouts
            if len(hole) >= 3
        ]
        # Attach any overlapping negative-polarity clearance polygons as holes
        for neg_poly, neg_bb in holes:
            if _bboxes_overlap(z.bbox, neg_bb) and len(neg_poly.points) >= 3:
                hole_chains.append(_polygon_yup_to_chain(neg_poly.points))

        poly_set.AddOutline(outer_chain, hole_chains)
        z_bbox = _bbox_yup_to_eda_rect(
            z.bbox.x_min_mm, z.bbox.y_min_mm, z.bbox.x_max_mm, z.bbox.y_max_mm
        )
        zones_out.append(
            ZONE(
                layer_id=lid,
                poly_set=poly_set,
                bbox=z_bbox,
                net_name=z.net_name,
                net_code=net_codes.get(z.net_name, 0),
            )
        )

    return zones_out, pos_traces, pos_arcs


def _resolve_heatsink_bbox_ydown(shape: IPC2581DocumentShape) -> Any:
    """Convert an ``IPC2581DocumentShape`` into a KiCad Y-down ``EDA_RECT``."""
    return _bbox_yup_to_eda_rect(
        shape.bbox.x_min_mm,
        shape.bbox.y_min_mm,
        shape.bbox.x_max_mm,
        shape.bbox.y_max_mm,
    )


def _normalize_heatsink_polygon_points_mm(
    points_mm: Sequence[Sequence[float]],
) -> Tuple[Tuple[float, float], ...]:
    """Validate and normalize Y-down polygon vertices ``((x0, y0), ...)`` in mm."""
    if isinstance(points_mm, (str, bytes)) or not isinstance(points_mm, Sequence):
        raise ValueError("Heatsink polygon points_mm must be a sequence of (x_mm, y_mm) pairs.")

    pts: List[Tuple[float, float]] = []
    for idx, pt in enumerate(points_mm):
        if isinstance(pt, (str, bytes)) or not isinstance(pt, Sequence) or len(pt) != 2:
            raise ValueError(
                f"Heatsink polygon vertex #{idx} must be a 2-element (x_mm, y_mm) pair."
            )
        vx = float(pt[0])
        vy = float(pt[1])
        if not (math.isfinite(vx) and math.isfinite(vy)):
            raise ValueError(
                f"Heatsink polygon vertex #{idx} coordinates must be finite numbers."
            )
        if not pts or (abs(vx - pts[-1][0]) > 1e-12 or abs(vy - pts[-1][1]) > 1e-12):
            pts.append((vx, vy))

    if len(pts) >= 2 and abs(pts[-1][0] - pts[0][0]) <= 1e-12 and abs(pts[-1][1] - pts[0][1]) <= 1e-12:
        pts.pop()

    if len(pts) < 3:
        raise ValueError(
            f"Heatsink polygon must have at least 3 distinct vertices (got {len(pts)})."
        )

    area2 = 0.0
    n = len(pts)
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        area2 += x0 * y1 - x1 * y0
    if 0.5 * abs(area2) <= 1e-12:
        raise ValueError("Heatsink polygon has zero area (collinear or degenerate vertices).")

    return tuple(pts)


def _normalize_heatsink_side(value: Optional[str] = None) -> str:
    """Validate and normalize heatsink mounting side (``'bottom'`` or ``'top'``)."""
    if value is None:
        return "bottom"
    if not isinstance(value, str):
        raise ValueError(f"Unsupported heatsink_side {value!r}; expected 'bottom' or 'top'.")
    side = value.strip().lower()
    if not side:
        return "bottom"
    if side not in ("bottom", "top"):
        raise ValueError(f"Unsupported heatsink_side {value!r}; expected 'bottom' or 'top'.")
    return side


class IPC2581Board:
    """Duck-typed KiCad ``BOARD`` backed by an ``IPC2581Document``.

    Parameters
    ----------
    document : IPC2581Document
        Parsed IPC-2581 PCB document in Y-up millimeters.
    heatsink_regions : sequence of dict or tuple or point sequence, optional
        Optional programmatic heatsink/thermal-pad rectangles or polygons in
        KiCad Y-down board millimeters: ``{"x_mm", "y_mm", "width_mm", "height_mm"}``,
        ``(x_mm, y_mm, width_mm, height_mm)``, or
        ``{"kind": "polygon", "points_mm": [[x0, y0], ...]}``.
    stackup_override : dict, optional
        Optional overrides for ``board_thickness_mm``, ``copper_thickness_mm``,
        or ``dielectric_gaps_mm``.
    heatsink_side : str, optional
        Board side where external heatsinks / thermal pads attach:
        ``"bottom"`` (default, ``B.Cu``) or ``"top"`` (``F.Cu``).
    """

    def __init__(
        self,
        document: IPC2581Document,
        heatsink_regions: Optional[
            Sequence[Union[Dict[str, Any], Tuple[float, float, float, float], Sequence[Sequence[float]]]]
        ] = None,
        stackup_override: Optional[Dict[str, Any]] = None,
        heatsink_side: str = "bottom",
    ) -> None:
        pcb = _active_pcbnew()
        layer_pcb = pcbnew_shim.ensure_pcbnew_shim()
        self.document = document
        self._filename = str(document.source_path or "")
        self._heatsink_side = _normalize_heatsink_side(heatsink_side)

        # 1. Copper layer IDs & name maps (use active pcbnew layer constants so
        # real KiCad 10 B_Cu=2 / In1_Cu=4 match upstream stackup/geometry modules)
        copper_ids, name_to_id, id_to_name = _assign_copper_layer_ids(
            document.stackup.copper_layers, layer_pcb
        )
        self._copper_ids = copper_ids
        self._name_to_id = name_to_id
        self._id_to_name = dict(id_to_name)

        eco1_id = int(getattr(layer_pcb, "Eco1_User", pcbnew_shim.Eco1_User))
        self._eco1_id = eco1_id
        self._id_to_name[eco1_id] = "User.Eco1"
        self._name_to_id["User.Eco1"] = eco1_id
        self._name_to_id["USER.ECO1"] = eco1_id
        self._name_to_id["Eco1.User"] = eco1_id
        self._name_to_id["ECO1"] = eco1_id

        # Provide _layer_names so any fallback dict inspection also works
        self._layer_names = dict(self._id_to_name)
        self._enabled_layers = _make_lset(pcb, list(copper_ids))

        # 2. Deterministic net codes (0 reserved for unconnected "")
        net_codes: Dict[str, int] = {"": 0}
        for net_name, net_obj in document.nets.items():
            if net_name:
                net_codes[net_name] = int(net_obj.net_code) if net_obj.net_code > 0 else len(net_codes)
        next_code = max([0] + list(net_codes.values())) + 1
        for net_name in (
            [p.net_name for p in document.pads]
            + [t.net_name for t in document.traces]
            + [a.net_name for a in document.arcs]
            + [v.net_name for v in document.vias]
            + [z.net_name for z in document.zones]
        ):
            if net_name and net_name not in net_codes:
                net_codes[net_name] = next_code
                next_code += 1
        self._net_codes = net_codes

        # 3. Stackup info
        self._stackup_info = _build_stackup_info(
            document, copper_ids, id_to_name, stackup_override=stackup_override
        )

        # 4. Zones, traces, arcs (with negative-polarity handling)
        self._zones: List[ZONE] = []
        self._tracks: List[Union[PCB_TRACK, PCB_ARC, PCB_VIA]] = []

        # Map each copper layer index -> (lid, name, is_negative)
        layer_pol_map: Dict[str, bool] = {}
        for cl in document.stackup.copper_layers:
            is_neg = (cl.polarity or "POSITIVE").upper() == "NEGATIVE"
            layer_pol_map[cl.name] = is_neg
            layer_pol_map[cl.name.upper()] = is_neg
        for lname, ldef in document.layers.items():
            is_neg = (ldef.polarity or "POSITIVE").upper() == "NEGATIVE"
            layer_pol_map.setdefault(lname, is_neg)
            layer_pol_map.setdefault(lname.upper(), is_neg)

        for lid in copper_ids:
            lname = id_to_name[lid]
            is_neg_layer = layer_pol_map.get(lname, layer_pol_map.get(lname.upper(), False))
            layer_zones, pos_traces, pos_arcs = _build_zones_for_layer(
                pcb, lid, lname, is_neg_layer, document, net_codes
            )
            self._zones.extend(layer_zones)

            for tr in pos_traces:
                self._tracks.append(
                    PCB_TRACK(
                        start_iu=_point_yup_to_vec(tr.start),
                        end_iu=_point_yup_to_vec(tr.end),
                        width_iu=_mm_to_iu(tr.width_mm),
                        layer_id=lid,
                        net_name=tr.net_name,
                        net_code=net_codes.get(tr.net_name, 0),
                    )
                )

            for arc in pos_arcs:
                arc_poly = _arc_to_polygon_yup(arc)
                arc_bb = None
                if arc_poly.bbox is not None:
                    arc_bb = _bbox_yup_to_eda_rect(
                        arc_poly.bbox.x_min_mm,
                        arc_poly.bbox.y_min_mm,
                        arc_poly.bbox.x_max_mm,
                        arc_poly.bbox.y_max_mm,
                    )
                self._tracks.append(
                    PCB_ARC(
                        start_iu=_point_yup_to_vec(arc.start),
                        mid_iu=_point_yup_to_vec(arc.mid),
                        end_iu=_point_yup_to_vec(arc.end),
                        width_iu=_mm_to_iu(arc.width_mm),
                        layer_id=lid,
                        net_name=arc.net_name,
                        net_code=net_codes.get(arc.net_name, 0),
                        bbox=arc_bb,
                    )
                )

        # 5. Vias ONLY (NPTH holes in document.holes MUST NOT become conductive vias!)
        for via in document.vias:
            if (via.plating_status or "").upper() == "NONPLATED":
                continue
            via_lids = self._resolve_via_layer_ids(via)
            if not via_lids:
                via_lids = list(copper_ids)
            per_layer_w = {
                self._resolve_layer_id(lname): _mm_to_iu(diam)
                for lname, diam in via.per_layer_diameters_mm.items()
                if self._resolve_layer_id(lname) is not None and diam > 0.0
            }
            drill_mm = max(0.0, float(via.drill_x_mm))
            outer_mm = float(via.outer_diameter_mm)
            if outer_mm <= 0.0:
                outer_mm = drill_mm
            self._tracks.append(
                PCB_VIA(
                    pos_iu=pcb.VECTOR2I(_x_iu(via.x_mm), _y_iu(via.y_mm)),
                    drill_iu=_mm_to_iu(drill_mm),
                    default_width_iu=_mm_to_iu(outer_mm),
                    layer_ids=via_lids,
                    per_layer_widths_iu=per_layer_w,
                    net_name=via.net_name,
                    net_code=net_codes.get(via.net_name, 0),
                )
            )

        # 6. Footprints & Pads
        self._footprints: List[FOOTPRINT] = []
        fp_map: Dict[str, FOOTPRINT] = {}
        for refdes, comp in document.components.items():
            comp_lid = self._resolve_layer_id(comp.layer_ref)
            if comp_lid is None:
                comp_lid = (
                    copper_ids[-1]
                    if (comp.mirror and len(copper_ids) >= 2)
                    else copper_ids[0]
                )
            fp = FOOTPRINT(
                refdes=comp.refdes or refdes,
                value=comp.value,
                footprint_name=comp.package_ref or comp.part,
                layer_id=comp_lid,
                pos_iu=pcb.VECTOR2I(_x_iu(comp.x_mm), _y_iu(comp.y_mm)),
            )
            fp_map[refdes] = fp
            self._footprints.append(fp)

        orphan_fp: Optional[FOOTPRINT] = None
        orphan_pad_counter = 0
        for pad in document.pads:
            # Skip any pad marked as VIA usage with no component ref (already in vias)
            if not pad.component_ref and (pad.usage or "").upper() == "VIA":
                continue
            # Negative-polarity pads (or positive pads on negative planes) act as
            # anti-pad clearances rather than conductive pads on those layers.
            pad_pol = (pad.polarity or "POSITIVE").upper()
            if pad.layer_refs:
                active_layer_refs = [
                    lr
                    for lr in pad.layer_refs
                    if (
                        (
                            layer_pol_map.get(lr, layer_pol_map.get(lr.upper(), False))
                            and pad_pol == "NEGATIVE"
                        )
                        or (
                            not layer_pol_map.get(lr, layer_pol_map.get(lr.upper(), False))
                            and pad_pol != "NEGATIVE"
                        )
                    )
                ]
                if not active_layer_refs:
                    continue
            else:
                if pad_pol == "NEGATIVE":
                    continue
                active_layer_refs = []

            if pad.component_ref:
                parent_fp = fp_map.get(pad.component_ref)
                if parent_fp is None:
                    comp_lid = (
                        self._resolve_layer_id(active_layer_refs[0])
                        if active_layer_refs
                        else copper_ids[0]
                    )
                    parent_fp = FOOTPRINT(
                        refdes=pad.component_ref,
                        layer_id=comp_lid if comp_lid is not None else copper_ids[0],
                        pos_iu=pcb.VECTOR2I(_x_iu(pad.x_mm), _y_iu(pad.y_mm)),
                    )
                    fp_map[pad.component_ref] = parent_fp
                    self._footprints.append(parent_fp)
                pad_num_override = None
            else:
                if orphan_fp is None:
                    orphan_fp = FOOTPRINT(refdes="_BOARD", layer_id=copper_ids[0])
                    self._footprints.append(orphan_fp)
                parent_fp = orphan_fp
                if pad.pin:
                    pad_num_override = None
                else:
                    orphan_pad_counter += 1
                    pad_num_override = f"PAD{orphan_pad_counter}"

            pad_lids = [
                lid
                for lr in active_layer_refs
                for lid in [self._resolve_layer_id(lr)]
                if lid is not None and lid in id_to_name
            ]
            is_pth = (
                (pad.plating_status or "").upper() in ("PLATED", "VIA")
                or pad.drill_x_mm > 0.0
                or pad.drill_y_mm > 0.0
            )
            if not pad_lids and is_pth and (pad.plating_status or "").upper() != "NONPLATED":
                pad_lids = [
                    lid
                    for lid in copper_ids
                    if (
                        (
                            layer_pol_map.get(id_to_name[lid], False)
                            and pad_pol == "NEGATIVE"
                        )
                        or (
                            not layer_pol_map.get(id_to_name[lid], False)
                            and pad_pol != "NEGATIVE"
                        )
                    )
                ] or list(copper_ids)
            if not pad_lids:
                pad_lids = [parent_fp.GetLayer()]

            # Deduplicate preserving stackup order
            lid_order = {lid: i for i, lid in enumerate(copper_ids)}
            pad_lids = sorted(set(pad_lids), key=lambda x: lid_order.get(x, x))
            primary_lid = (
                copper_ids[0]
                if (is_pth and len(pad_lids) > 1 and copper_ids[0] in pad_lids)
                else pad_lids[0]
            )

            parent_fp.add_pad(
                PAD(
                    pad_model=pad,
                    parent_fp=parent_fp,
                    layer_ids=pad_lids,
                    primary_layer_id=primary_lid,
                    net_code=net_codes.get(pad.net_name, 0),
                    layer_id_to_name=id_to_name,
                    pad_number_override=pad_num_override,
                )
            )

        # 7. Drawings (Eco1_User from IPC-2581 + programmatic heatsink_regions)
        self._drawings: List[PCB_SHAPE] = []
        for shape in document.eco1_shapes:
            poly_pts_ydown: Optional[Tuple[Tuple[float, float], ...]] = None
            if (
                shape.filled
                and shape.polygon is not None
                and len(shape.polygon.points) >= 3
                and (shape.kind != "RECT" or abs(shape.rotation_deg % 90.0) > 1e-6)
            ):
                poly_pts_ydown = tuple(
                    (float(p.x_mm), -float(p.y_mm)) for p in shape.polygon.points
                )
            self._drawings.append(
                PCB_SHAPE(
                    layer_id=eco1_id,
                    bbox=_resolve_heatsink_bbox_ydown(shape),
                    shape_name=shape.kind,
                    heatsink_polygon_mm=poly_pts_ydown,
                )
            )
        if heatsink_regions:
            for region in heatsink_regions:
                self.add_heatsink_region(region)

        if self._drawings:
            self._enabled_layers.AddLayer(eco1_id)

        # 8. Board bounding box (KiCad Y-down nm)
        self._bbox = self._compute_board_bbox(pcb, document)

    def _resolve_layer_id(self, layer_ref: Optional[str]) -> Optional[int]:
        if not layer_ref:
            return None
        if layer_ref in self._name_to_id:
            return self._name_to_id[layer_ref]
        return self._name_to_id.get(layer_ref.upper())

    def _resolve_via_layer_ids(self, via: IPC2581ViaOrHole) -> List[int]:
        lid_order = {lid: i for i, lid in enumerate(self._copper_ids)}
        if via.layer_refs:
            matched = [
                lid
                for lr in via.layer_refs
                for lid in [self._resolve_layer_id(lr)]
                if lid is not None and lid in lid_order
            ]
            if matched:
                return sorted(set(matched), key=lambda x: lid_order[x])
        if via.span_from and via.span_to:
            l_from = self._resolve_layer_id(via.span_from)
            l_to = self._resolve_layer_id(via.span_to)
            if l_from in lid_order and l_to in lid_order:
                i0, i1 = lid_order[l_from], lid_order[l_to]
                lo, hi = min(i0, i1), max(i0, i1)
                return list(self._copper_ids[lo:hi + 1])
        return list(self._copper_ids)

    def _compute_board_bbox(self, pcb: Any, doc: IPC2581Document) -> Any:
        if doc.board_bbox is not None and doc.board_bbox.width_mm > 0.0 and doc.board_bbox.height_mm > 0.0:
            return _bbox_yup_to_eda_rect(
                doc.board_bbox.x_min_mm,
                doc.board_bbox.y_min_mm,
                doc.board_bbox.x_max_mm,
                doc.board_bbox.y_max_mm,
            )

        xs: List[int] = []
        ys: List[int] = []
        x1s: List[int] = []
        y1s: List[int] = []

        def _acc(rect: Any) -> None:
            w, h = int(rect.GetWidth()), int(rect.GetHeight())
            if w > 0 or h > 0:
                x, y = int(rect.GetX()), int(rect.GetY())
                xs.append(x)
                ys.append(y)
                x1s.append(x + max(0, w))
                y1s.append(y + max(0, h))

        for fp in self._footprints:
            for pad in fp.Pads():
                _acc(pad.GetBoundingBox())
        for item in self._tracks:
            _acc(item.GetBoundingBox())
        for zone in self._zones:
            _acc(zone.GetBoundingBox())
        for drawing in self._drawings:
            _acc(drawing.GetBoundingBox())

        if xs and ys:
            x0, y0 = min(xs), min(ys)
            return pcb.EDA_RECT(x0, y0, max(1_000_000, max(x1s) - x0), max(1_000_000, max(y1s) - y0))
        return pcb.EDA_RECT(0, 0, 50_000_000, 50_000_000)

    def add_heatsink_polygon(self, points_mm: Sequence[Sequence[float]]) -> None:
        """Add a heatsink / thermal-pad polygon on ``User.Eco1``.

        Parameters
        ----------
        points_mm : sequence of (float, float)
            Polygon vertices ``[(x0, y0), (x1, y1), ...]`` in KiCad Y-down
            board millimeters. Must have at least 3 distinct vertices and
            non-zero area.
        """
        pts = _normalize_heatsink_polygon_points_mm(points_mm)
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        x_min, x_max = min(xs), max(xs)
        y_min, y_max = min(ys), max(ys)

        pcb = _active_pcbnew()
        bbox = pcb.EDA_RECT(
            _mm_to_iu(x_min),
            _mm_to_iu(y_min),
            max(1, _mm_to_iu(x_max - x_min)),
            max(1, _mm_to_iu(y_max - y_min)),
        )
        self._drawings.append(
            PCB_SHAPE(
                layer_id=self._eco1_id,
                bbox=bbox,
                shape_name="POLYGON",
                heatsink_polygon_mm=pts,
            )
        )
        self._enabled_layers.AddLayer(self._eco1_id)

    def add_heatsink_region(
        self,
        x_mm: Union[float, Dict[str, Any], Sequence[Any]],
        y_mm: Optional[float] = None,
        width_mm: Optional[float] = None,
        height_mm: Optional[float] = None,
    ) -> None:
        """Add a heatsink / thermal-pad rectangle or polygon on ``User.Eco1``.

        Coordinates are in KiCad Y-down board millimeters (matching
        ``inspect_board`` and ThermalSim grid coordinates).

        Supports either:
        - ``add_heatsink_region(x_mm, y_mm, width_mm, height_mm)``
        - ``add_heatsink_region(region_dict_or_tuple_or_points)``
        """
        if y_mm is None and width_mm is None and height_mm is None:
            region = x_mm
            if isinstance(region, dict):
                kind_norm = str(region.get("kind") or "").strip().lower()
                is_poly = kind_norm in ("polygon", "poly") or (
                    not kind_norm and ("points_mm" in region or "points" in region)
                )
                if is_poly:
                    raw_pts = region.get("points_mm") if "points_mm" in region else region.get("points")
                    if raw_pts is None:
                        raise ValueError("Heatsink polygon dict missing 'points_mm'.")
                    self.add_heatsink_polygon(raw_pts)
                    return
                rx = float(region["x_mm"])
                ry = float(region["y_mm"])
                rw = float(region["width_mm"])
                rh = float(region["height_mm"])
            elif isinstance(region, (tuple, list)):
                if len(region) > 0 and isinstance(region[0], (tuple, list)):
                    self.add_heatsink_polygon(region)
                    return
                if len(region) == 4:
                    rx, ry, rw, rh = (float(v) for v in region)
                else:
                    raise ValueError(
                        "Heatsink region sequence must be (x_mm, y_mm, width_mm, height_mm) or a polygon point list."
                    )
            else:
                raise ValueError("Unsupported heatsink region specification.")
        else:
            if y_mm is None or width_mm is None or height_mm is None:
                raise ValueError(
                    "add_heatsink_region requires either (region) or all 4 (x_mm, y_mm, width_mm, height_mm) arguments."
                )
            rx = float(x_mm)  # type: ignore[arg-type]
            ry = float(y_mm)
            rw = float(width_mm)
            rh = float(height_mm)

        if not all(math.isfinite(v) for v in (rx, ry, rw, rh)):
            raise ValueError("Heatsink region coordinates must be finite numbers.")
        if rw <= 0.0 or rh <= 0.0:
            raise ValueError(
                f"Heatsink region width and height must be > 0 (got {rw}x{rh})."
            )
        pcb = _active_pcbnew()
        bbox = pcb.EDA_RECT(
            _mm_to_iu(rx),
            _mm_to_iu(ry),
            max(1, _mm_to_iu(rw)),
            max(1, _mm_to_iu(rh)),
        )
        self._drawings.append(PCB_SHAPE(layer_id=self._eco1_id, bbox=bbox, shape_name="RECT"))
        self._enabled_layers.AddLayer(self._eco1_id)

    def get_stackup_info(self) -> Dict[str, Any]:
        """Return stackup metadata matching ``stackup_parser.parse_stackup_from_board_file``."""
        return {
            "board_thickness_mm": self._stackup_info["board_thickness_mm"],
            "copper": [dict(c) for c in self._stackup_info["copper"]],
            "dielectrics": [dict(d) for d in self._stackup_info["dielectrics"]],
            "copper_ids": list(self._stackup_info["copper_ids"]),
            "dielectric_gaps_mm": list(self._stackup_info["dielectric_gaps_mm"]),
            "file_layer_count": self._stackup_info["file_layer_count"],
        }

    # KiCad BOARD API methods
    def GetFileName(self) -> str:
        """Return source IPC-2581 file path (or empty string for in-memory documents)."""
        return self._filename

    def GetBoundingBox(self) -> Any:
        """Return overall board bounding box (``EDA_RECT`` in Y-down nm)."""
        return self._bbox

    def GetBoardEdgesBoundingBox(self) -> Any:
        """Return board edge bounding box (``EDA_RECT`` in Y-down nm)."""
        return self._bbox

    def ComputeBoundingBox(self, aBoardOnly: bool = True) -> Any:
        """Compute and return board bounding box."""
        _ = aBoardOnly
        return self._bbox

    def GetBoardPolygonOutlines(
        self,
        aOutlines: Any,
        aAllowUseArcsInPolygons: bool = False,
        aErrorMessage: Any = None,
        aIgnoreErrors: bool = False,
        aAllowHoleInOutline: bool = True,
    ) -> bool:
        """Populate ``aOutlines`` (``SHAPE_POLY_SET``) with the IPC-2581 board outline and cutouts."""
        _ = aAllowUseArcsInPolygons, aErrorMessage, aIgnoreErrors
        outline = getattr(self.document, "board_outline", None)
        if outline is None or len(outline.points) < 3 or aOutlines is None:
            return False

        pcb = _active_pcbnew()
        outer_chain = pcb.SHAPE_LINE_CHAIN()
        for pt in outline.points:
            outer_chain.Append(_x_iu(pt.x_mm), _y_iu(pt.y_mm))
        outline_idx = int(aOutlines.AddOutline(outer_chain))

        if aAllowHoleInOutline and getattr(outline, "cutouts", None):
            for hole in outline.cutouts:
                if len(hole) < 3:
                    continue
                hole_chain = pcb.SHAPE_LINE_CHAIN()
                for pt in hole:
                    hole_chain.Append(_x_iu(pt.x_mm), _y_iu(pt.y_mm))
                aOutlines.AddHole(hole_chain, outline_idx)
        return True

    def GetEnabledLayers(self) -> Any:
        """Return ``LSET`` of enabled board layers."""
        return self._enabled_layers

    def GetLayerName(self, layer_id: int) -> str:
        """Return display name for ``layer_id``."""
        lid = int(layer_id)
        if lid in self._id_to_name:
            return self._id_to_name[lid]
        return pcbnew_shim.STANDARD_LAYER_NAMES.get(lid, f"Layer_{lid}")

    def GetLayerID(self, name: str) -> int:
        """Return layer ID for ``name`` or ``-1`` if unknown."""
        lid = self._resolve_layer_id(name)
        return int(lid) if lid is not None else -1

    def Footprints(self) -> List[FOOTPRINT]:
        """Return all footprints on the board."""
        return self._footprints

    def GetFootprints(self) -> List[FOOTPRINT]:
        """Return all footprints on the board."""
        return self._footprints

    def Tracks(self) -> List[Union[PCB_TRACK, PCB_ARC, PCB_VIA]]:
        """Return all tracks, arcs, and vias on the board."""
        return self._tracks

    def GetTracks(self) -> List[Union[PCB_TRACK, PCB_ARC, PCB_VIA]]:
        """Return all tracks, arcs, and vias on the board."""
        return self._tracks

    def Zones(self) -> List[ZONE]:
        """Return all copper zones on the board."""
        return self._zones

    def GetZones(self) -> List[ZONE]:
        """Return all copper zones on the board."""
        return self._zones

    def GetDrawings(self) -> List[PCB_SHAPE]:
        """Return all graphic drawings on the board (including ``User.Eco1``)."""
        return self._drawings

    def Drawings(self) -> List[PCB_SHAPE]:
        """Return all graphic drawings on the board."""
        return self._drawings

    @property
    def heatsink_side(self) -> str:
        """Heatsink mounting side: ``'bottom'`` (``B.Cu``) or ``'top'`` (``F.Cu``)."""
        return self._heatsink_side

    @heatsink_side.setter
    def heatsink_side(self, value: Optional[str]) -> None:
        self._heatsink_side = _normalize_heatsink_side(value)


def adapt_document_to_board(
    document: IPC2581Document,
    heatsink_regions: Optional[
        Sequence[Union[Dict[str, Any], Tuple[float, float, float, float], Sequence[Sequence[float]]]]
    ] = None,
    stackup_override: Optional[Dict[str, Any]] = None,
    heatsink_side: str = "bottom",
) -> IPC2581Board:
    """Convert an ``IPC2581Document`` into a duck-typed KiCad ``BOARD``.

    Parameters
    ----------
    document : IPC2581Document
        Parsed IPC-2581 document.
    heatsink_regions : sequence, optional
        Programmatic heatsink rectangles ``(x_mm, y_mm, width_mm, height_mm)``
        or dicts (rectangles or ``{"kind": "polygon", "points_mm": ...}``)
        in KiCad Y-down board coordinates.
    stackup_override : dict, optional
        Optional stackup thickness overrides.
    heatsink_side : str, optional
        Heatsink mounting side (``"bottom"`` or ``"top"``).

    Returns
    -------
    IPC2581Board
        KiCad-compatible board object ready for ThermalSim solvers.
    """
    return IPC2581Board(
        document=document,
        heatsink_regions=heatsink_regions,
        stackup_override=stackup_override,
        heatsink_side=heatsink_side,
    )


__all__ = [
    "IPC2581Board",
    "FOOTPRINT",
    "PAD",
    "PCB_TRACK",
    "PCB_ARC",
    "PCB_VIA",
    "ZONE",
    "PCB_SHAPE",
    "adapt_document_to_board",
]
