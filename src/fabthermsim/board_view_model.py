"""Pure-Python 2D board view model, viewport math, and spatial hit-testing.

This module extracts KiCad Y-down millimeter geometry from a loaded
:class:`~fabthermsim.board_adapter.IPC2581Board` (or compatible ``pcbnew.BOARD``)
into lightweight dataclasses for 2D rendering, cursor-anchored pan/zoom
transforms, exact rotated-shape pad hit-testing, box selection, net filtering,
and interactive heatsink rectangle editing.

All coordinates are strictly in KiCad Y-down millimeters, matching the upstream
thermal/electrical solvers and ``HeatsinkRegionsDialog``. This module has zero
``wx`` dependencies so it remains fast and unit-testable in headless
environments.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
import math
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from . import pcbnew_shim


# KiCad-inspired copper layer color palette (readable on a dark PCB canvas)
_TOP_LAYER_COLOR_RGB: Tuple[int, int, int] = (200, 52, 52)      # F.Cu red
_BOTTOM_LAYER_COLOR_RGB: Tuple[int, int, int] = (64, 132, 230)  # B.Cu blue
_INNER_LAYER_COLORS_RGB: Tuple[Tuple[int, int, int], ...] = (
    (76, 175, 80),    # Green
    (0, 188, 212),    # Cyan
    (234, 179, 8),    # Yellow / Gold
    (217, 70, 239),   # Magenta
    (249, 115, 22),   # Orange
    (20, 184, 166),   # Teal
    (132, 204, 22),   # Lime
    (168, 85, 247),   # Purple
)


def _rgb_to_hex(rgb: Tuple[int, int, int]) -> str:
    """Convert an ``(R, G, B)`` integer tuple to ``#RRGGBB`` hex string."""
    r, g, b = (max(0, min(255, int(c))) for c in rgb)
    return f"#{r:02X}{g:02X}{b:02X}"


def default_layer_color(
    layer_idx: int,
    layer_id: int,
    layer_name: str,
    total_layers: int,
) -> Tuple[Tuple[int, int, int], str]:
    """Return default ``((r, g, b), hex_str)`` colors matching KiCad conventions.

    Parameters
    ----------
    layer_idx : int
        Zero-based copper layer index from top (0) to bottom.
    layer_id : int
        KiCad layer ID (``F_Cu == 0``, ``B_Cu == 31``, ``In1_Cu..In30_Cu``).
    layer_name : str
        Copper layer display name.
    total_layers : int
        Total number of copper layers on the board.

    Returns
    -------
    tuple of ((int, int, int), str)
        RGB tuple and ``#RRGGBB`` hex string.
    """
    lname = str(layer_name or "").strip().upper()
    if lname == "F.CU" or layer_id == pcbnew_shim.F_Cu or layer_idx == 0:
        rgb = _TOP_LAYER_COLOR_RGB
    elif (
        lname == "B.CU"
        or layer_id == pcbnew_shim.B_Cu
        or (total_layers >= 2 and layer_idx == total_layers - 1)
    ):
        rgb = _BOTTOM_LAYER_COLOR_RGB
    else:
        inner_idx = max(0, layer_idx - 1)
        rgb = _INNER_LAYER_COLORS_RGB[inner_idx % len(_INNER_LAYER_COLORS_RGB)]
    return rgb, _rgb_to_hex(rgb)


# ---------------------------------------------------------------------------
# Low-level geometry helpers (KiCad Y-down mm)
# ---------------------------------------------------------------------------
def _bbox_from_points(
    points: Sequence[Tuple[float, float]],
    pad_mm: float = 0.0,
) -> Tuple[float, float, float, float]:
    """Return ``(x_min, y_min, x_max, y_max)`` for a sequence of 2D points."""
    if not points:
        return (0.0, 0.0, 0.0, 0.0)
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return (
        min(xs) - pad_mm,
        min(ys) - pad_mm,
        max(xs) + pad_mm,
        max(ys) + pad_mm,
    )


def _bboxes_intersect(
    a: Tuple[float, float, float, float],
    b: Tuple[float, float, float, float],
) -> bool:
    """Return ``True`` if two ``(x_min, y_min, x_max, y_max)`` boxes intersect."""
    return not (a[2] < b[0] or a[0] > b[2] or a[3] < b[1] or a[1] > b[3])


def _track_bbox(
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    width_mm: float,
) -> Tuple[float, float, float, float]:
    """Return tight ``(x_min, y_min, x_max, y_max)`` bounding box for a track segment."""
    hw = 0.5 * max(0.0, width_mm)
    if x0 <= x1:
        bx0, bx1 = x0 - hw, x1 + hw
    else:
        bx0, bx1 = x1 - hw, x0 + hw
    if y0 <= y1:
        by0, by1 = y0 - hw, y1 + hw
    else:
        by0, by1 = y1 - hw, y0 + hw
    return (bx0, by0, bx1, by1)


def decimate_screen_points(
    pts: Sequence[Tuple[float, float]],
    min_dist_px: float = 1.5,
    *,
    closed: bool = True,
) -> List[Tuple[float, float]]:
    """Decimate consecutive screen-space points closer than ``min_dist_px``.

    Preserves overall polygon/polyline shape with zero visible loss while
    collapsing dense copper-pour vertices that map to sub-pixel distances.
    """
    n = len(pts)
    if min_dist_px <= 0.0 or n <= (6 if closed else 2):
        return [(float(px), float(py)) for px, py in pts]

    min_sq = float(min_dist_px) * float(min_dist_px)
    x0 = float(pts[0][0])
    y0 = float(pts[0][1])
    out: List[Tuple[float, float]] = [(x0, y0)]
    lx, ly = x0, y0

    if closed:
        for px, py in pts[1:]:
            fx = float(px)
            fy = float(py)
            dx = fx - lx
            dy = fy - ly
            if dx * dx + dy * dy >= min_sq:
                out.append((fx, fy))
                lx, ly = fx, fy
        if len(out) > 3:
            dx = out[-1][0] - x0
            dy = out[-1][1] - y0
            if dx * dx + dy * dy < min_sq:
                out.pop()
        if len(out) < 3:
            out = [
                (x0, y0),
                (float(pts[n // 3][0]), float(pts[n // 3][1])),
                (float(pts[(2 * n) // 3][0]), float(pts[(2 * n) // 3][1])),
            ]
        return out

    for px, py in pts[1:-1]:
        fx = float(px)
        fy = float(py)
        dx = fx - lx
        dy = fy - ly
        if dx * dx + dy * dy >= min_sq:
            out.append((fx, fy))
            lx, ly = fx, fy
    ex = float(pts[-1][0])
    ey = float(pts[-1][1])
    if (ex - lx) ** 2 + (ey - ly) ** 2 > 1e-12 or len(out) == 1:
        out.append((ex, ey))
    return out


def project_and_decimate_points(
    pts_mm: Sequence[Tuple[float, float]],
    center_x_mm: float,
    center_y_mm: float,
    scale_px_per_mm: float,
    half_w: float,
    half_h: float,
    min_dist_px: float = 1.5,
    *,
    closed: bool = True,
) -> List[Tuple[float, float]]:
    """Project world mm coordinates to screen pixels and decimate in a single pass."""
    n = len(pts_mm)
    if n == 0:
        return []
    if min_dist_px <= 0.0 or n <= (6 if closed else 2):
        return [
            (
                (wx - center_x_mm) * scale_px_per_mm + half_w,
                (wy - center_y_mm) * scale_px_per_mm + half_h,
            )
            for wx, wy in pts_mm
        ]

    min_sq = float(min_dist_px) * float(min_dist_px)
    wx0, wy0 = pts_mm[0]
    sx0 = (wx0 - center_x_mm) * scale_px_per_mm + half_w
    sy0 = (wy0 - center_y_mm) * scale_px_per_mm + half_h
    out: List[Tuple[float, float]] = [(sx0, sy0)]
    lx, ly = sx0, sy0

    if closed:
        for wx, wy in pts_mm[1:]:
            sx = (wx - center_x_mm) * scale_px_per_mm + half_w
            sy = (wy - center_y_mm) * scale_px_per_mm + half_h
            dx = sx - lx
            dy = sy - ly
            if dx * dx + dy * dy >= min_sq:
                out.append((sx, sy))
                lx, ly = sx, sy
        if len(out) > 3:
            dx = out[-1][0] - sx0
            dy = out[-1][1] - sy0
            if dx * dx + dy * dy < min_sq:
                out.pop()
        if len(out) < 3:
            w1x, w1y = pts_mm[n // 3]
            w2x, w2y = pts_mm[(2 * n) // 3]
            out = [
                (sx0, sy0),
                (
                    (w1x - center_x_mm) * scale_px_per_mm + half_w,
                    (w1y - center_y_mm) * scale_px_per_mm + half_h,
                ),
                (
                    (w2x - center_x_mm) * scale_px_per_mm + half_w,
                    (w2y - center_y_mm) * scale_px_per_mm + half_h,
                ),
            ]
        return out

    for wx, wy in pts_mm[1:-1]:
        sx = (wx - center_x_mm) * scale_px_per_mm + half_w
        sy = (wy - center_y_mm) * scale_px_per_mm + half_h
        dx = sx - lx
        dy = sy - ly
        if dx * dx + dy * dy >= min_sq:
            out.append((sx, sy))
            lx, ly = sx, sy
    wex, wey = pts_mm[-1]
    ex = (wex - center_x_mm) * scale_px_per_mm + half_w
    ey = (wey - center_y_mm) * scale_px_per_mm + half_h
    if (ex - lx) ** 2 + (ey - ly) ** 2 > 1e-12 or len(out) == 1:
        out.append((ex, ey))
    return out


def _point_in_polygon(
    px: float,
    py: float,
    poly: Sequence[Tuple[float, float]],
) -> bool:
    """Even-odd ray-casting test for ``(px, py)`` inside polygon ``poly``."""
    n = len(poly)
    if n < 3:
        return False
    inside = False
    x0, y0 = poly[-1]
    for x1, y1 in poly:
        if (y1 > py) != (y0 > py):
            x_int = (x0 - x1) * (py - y1) / (y0 - y1) + x1
            if px < x_int:
                inside = not inside
        x0, y0 = x1, y1
    return inside


def _point_to_segment_dist_sq(
    px: float,
    py: float,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
) -> float:
    """Return squared Euclidean distance from ``(px, py)`` to segment ``(x0, y0)-(x1, y1)``."""
    vx = x1 - x0
    vy = y1 - y0
    len_sq = vx * vx + vy * vy
    if len_sq <= 1e-24:
        dx = px - x0
        dy = py - y0
        return dx * dx + dy * dy
    t = ((px - x0) * vx + (py - y0) * vy) / len_sq
    t = max(0.0, min(1.0, t))
    proj_x = x0 + t * vx
    proj_y = y0 + t * vy
    dx = px - proj_x
    dy = py - proj_y
    return dx * dx + dy * dy


def _point_to_polygon_edge_dist(
    px: float,
    py: float,
    poly: Sequence[Tuple[float, float]],
) -> float:
    """Return minimum Euclidean distance from ``(px, py)`` to the edges of ``poly``."""
    n = len(poly)
    if n == 0:
        return float("inf")
    if n == 1:
        return math.hypot(px - poly[0][0], py - poly[0][1])
    best_sq = float("inf")
    x0, y0 = poly[-1]
    for x1, y1 in poly:
        d_sq = _point_to_segment_dist_sq(px, py, x0, y0, x1, y1)
        if d_sq < best_sq:
            best_sq = d_sq
        x0, y0 = x1, y1
    return math.sqrt(best_sq)


def _segments_intersect(
    ax0: float,
    ay0: float,
    ax1: float,
    ay1: float,
    bx0: float,
    by0: float,
    bx1: float,
    by1: float,
) -> bool:
    """Return ``True`` if closed segments A and B intersect."""
    def _orient(px: float, py: float, qx: float, qy: float, rx: float, ry: float) -> float:
        return (qx - px) * (ry - py) - (qy - py) * (rx - px)

    def _on_seg(px: float, py: float, qx: float, qy: float, rx: float, ry: float) -> bool:
        return (
            min(px, rx) - 1e-12 <= qx <= max(px, rx) + 1e-12
            and min(py, ry) - 1e-12 <= qy <= max(py, ry) + 1e-12
        )

    if max(ax0, ax1) < min(bx0, bx1) - 1e-12 or max(bx0, bx1) < min(ax0, ax1) - 1e-12:
        return False
    if max(ay0, ay1) < min(by0, by1) - 1e-12 or max(by0, by1) < min(ay0, ay1) - 1e-12:
        return False

    o1 = _orient(ax0, ay0, ax1, ay1, bx0, by0)
    o2 = _orient(ax0, ay0, ax1, ay1, bx1, by1)
    o3 = _orient(bx0, by0, bx1, by1, ax0, ay0)
    o4 = _orient(bx0, by0, bx1, by1, ax1, ay1)

    eps = 1e-12
    if (o1 > eps and o2 < -eps or o1 < -eps and o2 > eps) and (
        o3 > eps and o4 < -eps or o3 < -eps and o4 > eps
    ):
        return True
    if abs(o1) <= eps and _on_seg(ax0, ay0, bx0, by0, ax1, ay1):
        return True
    if abs(o2) <= eps and _on_seg(ax0, ay0, bx1, by1, ax1, ay1):
        return True
    if abs(o3) <= eps and _on_seg(bx0, by0, ax0, ay0, bx1, by1):
        return True
    if abs(o4) <= eps and _on_seg(bx0, by0, ax1, ay1, bx1, by1):
        return True
    return False


def _polygon_intersects_rect(
    poly: Sequence[Tuple[float, float]],
    rx0: float,
    ry0: float,
    rx1: float,
    ry1: float,
) -> bool:
    """Return ``True`` if polygon ``poly`` intersects axis-aligned rect ``[rx0, rx1] x [ry0, ry1]``."""
    if len(poly) < 3:
        return any(rx0 <= px <= rx1 and ry0 <= py <= ry1 for px, py in poly)

    # 1. Any polygon vertex inside rect
    for px, py in poly:
        if rx0 <= px <= rx1 and ry0 <= py <= ry1:
            return True

    # 2. Any rect corner inside polygon
    rect_corners = ((rx0, ry0), (rx1, ry0), (rx1, ry1), (rx0, ry1))
    for cx, cy in rect_corners:
        if _point_in_polygon(cx, cy, poly):
            return True

    # 3. Any polygon edge crosses any rect edge
    rect_edges = (
        (rx0, ry0, rx1, ry0),
        (rx1, ry0, rx1, ry1),
        (rx1, ry1, rx0, ry1),
        (rx0, ry1, rx0, ry0),
    )
    x0, y0 = poly[-1]
    for x1, y1 in poly:
        for ex0, ey0, ex1, ey1 in rect_edges:
            if _segments_intersect(x0, y0, x1, y1, ex0, ey0, ex1, ey1):
                return True
        x0, y0 = x1, y1

    return False


def _local_to_world_ydown(
    lx: float,
    ly: float,
    cx: float,
    cy: float,
    cos_a: float,
    sin_a: float,
) -> Tuple[float, float]:
    """Transform pad-local Y-down coordinates to world Y-down mm.

    Consistent with KiCad's positive CCW orientation in Y-down coordinates:
    ``local_x = cos(a)*dx - sin(a)*dy``, ``local_y = sin(a)*dx + cos(a)*dy``.
    """
    return (cx + cos_a * lx + sin_a * ly, cy - sin_a * lx + cos_a * ly)


def _world_to_local_ydown(
    wx: float,
    wy: float,
    cx: float,
    cy: float,
    cos_a: float,
    sin_a: float,
) -> Tuple[float, float]:
    """Transform world Y-down mm coordinates into pad-local Y-down coordinates."""
    dx = wx - cx
    dy = wy - cy
    return (cos_a * dx - sin_a * dy, sin_a * dx + cos_a * dy)


def _sample_arc_points_mm(
    sx: float,
    sy: float,
    mx: float,
    my: float,
    ex: float,
    ey: float,
) -> Tuple[Tuple[float, float], ...]:
    """Sample a 3-point circular arc ``(start, mid, end)`` into polyline points in mm."""
    det = 2.0 * (sx * (my - ey) + mx * (ey - sy) + ex * (sy - my))
    if abs(det) <= 1e-12:
        return ((sx, sy), (mx, my), (ex, ey))

    u1 = sx * sx + sy * sy
    u2 = mx * mx + my * my
    u3 = ex * ex + ey * ey
    cx = (u1 * (my - ey) + u2 * (ey - sy) + u3 * (sy - my)) / det
    cy = (u1 * (ex - mx) + u2 * (sx - ex) + u3 * (mx - sx)) / det
    radius = math.hypot(sx - cx, sy - cy)
    if radius <= 1e-9 or radius > 1e6:
        return ((sx, sy), (mx, my), (ex, ey))

    start_angle = math.atan2(sy - cy, sx - cx)
    middle_angle = math.atan2(my - cy, mx - cx)
    end_angle = math.atan2(ey - cy, ex - cx)
    tau = 2.0 * math.pi
    ccw_span = (end_angle - start_angle) % tau
    ccw_middle = (middle_angle - start_angle) % tau
    if ccw_middle <= ccw_span:
        signed_span = ccw_span
    else:
        signed_span = -((start_angle - end_angle) % tau)

    if abs(signed_span) <= 1e-9 and math.hypot(sx - ex, sy - ey) <= 1e-6:
        signed_span = tau

    steps = max(8, min(96, int(math.ceil(abs(signed_span) / (math.pi / 18.0)))))
    pts: List[Tuple[float, float]] = []
    for idx in range(steps + 1):
        ang = start_angle + signed_span * (idx / float(steps))
        pts.append((cx + radius * math.cos(ang), cy + radius * math.sin(ang)))
    return tuple(pts)


# ---------------------------------------------------------------------------
# Render & Hit-Test Data Classes
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ArcRenderItem:
    """Sampled copper arc polyline in KiCad Y-down millimeters."""

    points_mm: Tuple[Tuple[float, float], ...]
    width_mm: float
    net_name: str = ""
    bbox_mm: Tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)

    def __post_init__(self) -> None:
        if self.bbox_mm == (0.0, 0.0, 0.0, 0.0) and self.points_mm:
            object.__setattr__(
                self,
                "bbox_mm",
                _bbox_from_points(self.points_mm, pad_mm=0.5 * max(0.0, self.width_mm)),
            )


@dataclass(frozen=True)
class ZoneRenderItem:
    """Filled copper zone polygon with outer boundary and cutout holes in mm."""

    outer_mm: Tuple[Tuple[float, float], ...]
    holes_mm: Tuple[Tuple[Tuple[float, float], ...], ...] = ()
    net_name: str = ""
    bbox_mm: Tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)

    def __post_init__(self) -> None:
        if self.bbox_mm == (0.0, 0.0, 0.0, 0.0) and self.outer_mm:
            object.__setattr__(self, "bbox_mm", _bbox_from_points(self.outer_mm))


@dataclass
class LayerRenderData:
    """Per-copper-layer geometry bundle for 2D PCB rendering."""

    index: int
    layer_id: int
    name: str
    color_rgb: Tuple[int, int, int]
    color_hex: str
    tracks: List[Tuple[float, float, float, float, float, str]] = field(default_factory=list)
    arcs: List[ArcRenderItem] = field(default_factory=list)
    zones: List[ZoneRenderItem] = field(default_factory=list)
    track_bboxes: List[Tuple[float, float, float, float]] = field(default_factory=list)

    def __post_init__(self) -> None:
        if len(self.track_bboxes) != len(self.tracks):
            self.track_bboxes = [
                _track_bbox(x0, y0, x1, y1, w_mm)
                for x0, y0, x1, y1, w_mm, _ in self.tracks
            ]

    @property
    def color(self) -> Tuple[int, int, int]:
        """Alias for ``color_rgb``."""
        return self.color_rgb


@dataclass(frozen=True)
class ViaRenderItem:
    """Conductive via item in KiCad Y-down millimeters."""

    x_mm: float
    y_mm: float
    outer_d_mm: float
    drill_mm: float
    layer_indices: Tuple[int, ...]
    net_name: str = ""
    bbox_mm: Tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)

    def __post_init__(self) -> None:
        if self.bbox_mm == (0.0, 0.0, 0.0, 0.0) and self.outer_d_mm > 0.0:
            r = 0.5 * max(0.0, self.outer_d_mm)
            object.__setattr__(
                self,
                "bbox_mm",
                (self.x_mm - r, self.y_mm - r, self.x_mm + r, self.y_mm + r),
            )


@dataclass(frozen=True)
class Eco1RegionItem:
    """Native ``User.Eco1`` heatsink boundary shape in KiCad Y-down millimeters."""

    x_mm: float
    y_mm: float
    width_mm: float
    height_mm: float
    outline_mm: Tuple[Tuple[float, float], ...] = ()
    bbox_mm: Tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)

    def __post_init__(self) -> None:
        if self.bbox_mm == (0.0, 0.0, 0.0, 0.0):
            if self.outline_mm:
                object.__setattr__(self, "bbox_mm", _bbox_from_points(self.outline_mm))
            elif self.width_mm > 0.0 or self.height_mm > 0.0:
                object.__setattr__(
                    self,
                    "bbox_mm",
                    (self.x_mm, self.y_mm, self.x_mm + self.width_mm, self.y_mm + self.height_mm),
                )


@dataclass(frozen=True)
class ComponentLabelItem:
    """Component reference/value label metadata in KiCad Y-down millimeters."""

    ref: str
    value: str
    x_mm: float
    y_mm: float
    bbox_mm: Tuple[float, float, float, float]
    layer_idx: int


@dataclass
class PadHitItem:
    """Copper pad geometry, spatial hit-test metadata, and upstream descriptor."""

    pad_key: str
    name: str
    ref: str
    pad_number: str
    net_name: str
    net_code: int
    layer_indices: Tuple[int, ...]
    layer_names: Tuple[str, ...]
    primary_layer_idx: int
    x_mm: float
    y_mm: float
    width_mm: float
    height_mm: float
    rotation_deg: float
    shape: str
    is_pth: bool
    bbox_mm: Tuple[float, float, float, float]
    outline_mm: Tuple[Tuple[float, float], ...]
    descriptor: Dict[str, Any]
    drill_x_mm: float = 0.0
    drill_y_mm: float = 0.0
    corner_radius_mm: float = 0.0
    chamfer_ratio: float = 0.0
    chamfer_positions: int = 0
    holes_mm: Tuple[Tuple[Tuple[float, float], ...], ...] = ()
    area_mm2: float = 0.0

    def distance_to_point(self, x_mm: float, y_mm: float) -> float:
        """Return signed-like boundary distance in mm (``0.0`` when strictly inside).

        Parameters
        ----------
        x_mm, y_mm : float
            Query point in KiCad Y-down millimeters.

        Returns
        -------
        float
            ``0.0`` when the point lies inside or on the exact pad shape,
            otherwise the positive Euclidean distance to the pad boundary in mm.
        """
        hw = 0.5 * max(0.0, self.width_mm)
        hh = 0.5 * max(0.0, self.height_mm)
        shape = self.shape

        if shape == "circle":
            r = max(hw, hh)
            d = math.hypot(x_mm - self.x_mm, y_mm - self.y_mm)
            return max(0.0, d - r)

        if self.rotation_deg == 0.0:
            lx = x_mm - self.x_mm
            ly = y_mm - self.y_mm
        else:
            rad = math.radians(self.rotation_deg)
            cos_a = math.cos(rad)
            sin_a = math.sin(rad)
            lx, ly = _world_to_local_ydown(x_mm, y_mm, self.x_mm, self.y_mm, cos_a, sin_a)

        if shape == "rect":
            dx = max(0.0, abs(lx) - hw)
            dy = max(0.0, abs(ly) - hh)
            return math.hypot(dx, dy)

        if shape == "oval":
            if hw >= hh:
                seg = max(0.0, hw - hh)
                r = hh
                nx = max(-seg, min(seg, lx))
                d = math.hypot(lx - nx, ly)
            else:
                seg = max(0.0, hh - hw)
                r = hw
                ny = max(-seg, min(seg, ly))
                d = math.hypot(lx, ly - ny)
            return max(0.0, d - r)

        if shape == "roundrect":
            cr = min(max(self.corner_radius_mm, 0.0), hw, hh)
            if cr <= 1e-9:
                dx = max(0.0, abs(lx) - hw)
                dy = max(0.0, abs(ly) - hh)
                return math.hypot(dx, dy)
            qx = abs(lx) - (hw - cr)
            qy = abs(ly) - (hh - cr)
            sdf = math.hypot(max(qx, 0.0), max(qy, 0.0)) + min(max(qx, qy), 0.0) - cr
            return max(0.0, sdf)

        if shape == "donut" and self.outline_mm:
            # Check outer polygon and inner cutouts if present
            if _point_in_polygon(x_mm, y_mm, self.outline_mm):
                for hole in self.holes_mm:
                    if _point_in_polygon(x_mm, y_mm, hole):
                        return _point_to_polygon_edge_dist(x_mm, y_mm, hole)
                return 0.0
            return _point_to_polygon_edge_dist(x_mm, y_mm, self.outline_mm)

        if self.outline_mm and len(self.outline_mm) >= 3:
            if _point_in_polygon(x_mm, y_mm, self.outline_mm):
                for hole in self.holes_mm:
                    if _point_in_polygon(x_mm, y_mm, hole):
                        return _point_to_polygon_edge_dist(x_mm, y_mm, hole)
                return 0.0
            return _point_to_polygon_edge_dist(x_mm, y_mm, self.outline_mm)

        dx = max(0.0, abs(lx) - hw)
        dy = max(0.0, abs(ly) - hh)
        return math.hypot(dx, dy)

    def intersects_rect(self, x0_mm: float, y0_mm: float, x1_mm: float, y1_mm: float) -> bool:
        """Return ``True`` if this pad's exact shape intersects ``[x0, x1] x [y0, y1]``."""
        rx0, rx1 = (min(x0_mm, x1_mm), max(x0_mm, x1_mm))
        ry0, ry1 = (min(y0_mm, y1_mm), max(y0_mm, y1_mm))
        if not _bboxes_intersect(self.bbox_mm, (rx0, ry0, rx1, ry1)):
            return False

        if self.shape == "circle":
            r = 0.5 * max(self.width_mm, self.height_mm)
            cx = max(rx0, min(rx1, self.x_mm))
            cy = max(ry0, min(ry1, self.y_mm))
            return (self.x_mm - cx) ** 2 + (self.y_mm - cy) ** 2 <= (r + 1e-9) ** 2

        if self.outline_mm and len(self.outline_mm) >= 3:
            return _polygon_intersects_rect(self.outline_mm, rx0, ry0, rx1, ry1)
        return True


# ---------------------------------------------------------------------------
# Pad geometry & board extraction helpers
# ---------------------------------------------------------------------------
def _build_pad_outline_mm(
    shape: str,
    cx: float,
    cy: float,
    width_mm: float,
    height_mm: float,
    rotation_deg: float,
    corner_radius_mm: float,
    chamfer_ratio: float,
    chamfer_positions: int,
    custom_outer: Optional[Sequence[Tuple[float, float]]] = None,
) -> Tuple[Tuple[float, float], ...]:
    """Generate a closed-loop polygon outline in world Y-down mm for drawing and hit-testing."""
    if custom_outer is not None and len(custom_outer) >= 3:
        return tuple((float(px), float(py)) for px, py in custom_outer)

    hw = 0.5 * max(0.0, width_mm)
    hh = 0.5 * max(0.0, height_mm)
    rad = math.radians(rotation_deg)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)

    if shape == "circle":
        r = max(hw, hh)
        return tuple(
            (cx + r * math.cos(2.0 * math.pi * i / 24.0), cy + r * math.sin(2.0 * math.pi * i / 24.0))
            for i in range(24)
        )

    local_pts: List[Tuple[float, float]] = []
    if shape == "oval":
        steps = 10
        if hw >= hh:
            seg = max(0.0, hw - hh)
            r = hh
            for i in range(steps + 1):
                ang = -0.5 * math.pi + math.pi * (i / float(steps))
                local_pts.append((seg + r * math.cos(ang), r * math.sin(ang)))
            for i in range(steps + 1):
                ang = 0.5 * math.pi + math.pi * (i / float(steps))
                local_pts.append((-seg + r * math.cos(ang), r * math.sin(ang)))
        else:
            seg = max(0.0, hh - hw)
            r = hw
            for i in range(steps + 1):
                ang = math.pi * (i / float(steps))
                local_pts.append((r * math.cos(ang), seg + r * math.sin(ang)))
            for i in range(steps + 1):
                ang = math.pi + math.pi * (i / float(steps))
                local_pts.append((r * math.cos(ang), -seg + r * math.sin(ang)))
    elif shape == "roundrect":
        cr = min(max(corner_radius_mm, 0.0), hw, hh)
        if cr <= 1e-6:
            local_pts = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
        else:
            steps = 5
            corners = (
                (hw - cr, -hh + cr, -0.5 * math.pi, 0.0),
                (hw - cr, hh - cr, 0.0, 0.5 * math.pi),
                (-hw + cr, hh - cr, 0.5 * math.pi, math.pi),
                (-hw + cr, -hh + cr, math.pi, 1.5 * math.pi),
            )
            for ocx, ocy, a0, a1 in corners:
                for i in range(steps + 1):
                    ang = a0 + (a1 - a0) * (i / float(steps))
                    local_pts.append((ocx + cr * math.cos(ang), ocy + cr * math.sin(ang)))
    elif shape == "chamfered_rect":
        c_dist = min(max(chamfer_ratio, 0.0), 0.5) * min(width_mm, height_mm)
        if not chamfer_positions or c_dist <= 1e-6:
            local_pts = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
        else:
            # Y-down bitmask: 1=UL(-x,-y), 2=UR(+x,-y), 4=LL(-x,+y), 8=LR(+x,+y)
            if chamfer_positions & 1:
                local_pts.extend([(-hw, -hh + c_dist), (-hw + c_dist, -hh)])
            else:
                local_pts.append((-hw, -hh))
            if chamfer_positions & 2:
                local_pts.extend([(hw - c_dist, -hh), (hw, -hh + c_dist)])
            else:
                local_pts.append((hw, -hh))
            if chamfer_positions & 8:
                local_pts.extend([(hw, hh - c_dist), (hw - c_dist, hh)])
            else:
                local_pts.append((hw, hh))
            if chamfer_positions & 4:
                local_pts.extend([(-hw + c_dist, hh), (-hw, hh - c_dist)])
            else:
                local_pts.append((-hw, hh))
    elif shape == "diamond":
        local_pts = [(0.0, -hh), (hw, 0.0), (0.0, hh), (-hw, 0.0)]
    else:
        local_pts = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]

    return tuple(_local_to_world_ydown(lx, ly, cx, cy, cos_a, sin_a) for lx, ly in local_pts)


def _polygon_area(points: Sequence[Tuple[float, float]]) -> float:
    """Compute unsigned area of a simple polygon using the shoelace formula."""
    n = len(points)
    if n < 3:
        return 0.0
    acc = 0.0
    x0, y0 = points[-1]
    for x1, y1 in points:
        acc += x0 * y1 - x1 * y0
        x0, y0 = x1, y1
    return 0.5 * abs(acc)


def _extract_pad_shape_info(pad: Any) -> Tuple[str, float, float, int]:
    """Return ``(shape_str, corner_radius_mm, chamfer_ratio, chamfer_positions)``."""
    shape_code = None
    try:
        shape_code = pad.GetShape()
    except Exception:
        shape_code = None

    cr_mm = 0.0
    chamfer_ratio = 0.0
    chamfer_pos = 0

    try:
        size = pad.GetSize()
        w_mm = max(0.0, float(size.x) * 1e-6)
        h_mm = max(0.0, float(size.y) * 1e-6)
    except Exception:
        w_mm = 0.0
        h_mm = 0.0

    if shape_code == pcbnew_shim.PAD_SHAPE_CIRCLE:
        shape = "circle"
    elif shape_code == pcbnew_shim.PAD_SHAPE_OVAL:
        shape = "oval"
    elif shape_code in (pcbnew_shim.PAD_SHAPE_RECT, pcbnew_shim.PAD_SHAPE_RECTANGLE):
        shape = "rect"
    elif shape_code == pcbnew_shim.PAD_SHAPE_ROUNDRECT:
        shape = "roundrect"
        try:
            cr_mm = max(0.0, float(pad.GetRoundRectCornerRadius()) * 1e-6)
        except Exception:
            try:
                cr_mm = max(0.0, float(pad.GetRoundRectRadiusRatio()) * min(w_mm, h_mm))
            except Exception:
                cr_mm = 0.25 * min(w_mm, h_mm)
    elif shape_code == pcbnew_shim.PAD_SHAPE_CHAMFERED_RECT:
        shape = "chamfered_rect"
        try:
            chamfer_ratio = float(pad.GetChamferRectRatio())
            chamfer_pos = int(pad.GetChamferPositions())
        except Exception:
            chamfer_ratio = 0.0
            chamfer_pos = 0
    elif shape_code == pcbnew_shim.PAD_SHAPE_CUSTOM:
        model = getattr(pad, "_model", None)
        model_shape = str(getattr(model, "shape", "") or "").upper()
        if model_shape == "DONUT":
            shape = "donut"
        elif model_shape == "DIAMOND":
            shape = "diamond"
        else:
            shape = "polygon"
    else:
        shape = "rect"

    return shape, cr_mm, chamfer_ratio, chamfer_pos


def _extract_pad_orientation_deg(pad: Any) -> float:
    """Extract pad orientation in degrees."""
    try:
        return float(pad.GetOrientationDegrees())
    except Exception:
        pass
    try:
        ori = pad.GetOrientation()
        if hasattr(ori, "AsDegrees"):
            return float(ori.AsDegrees())
        return float(ori) / 10.0
    except Exception:
        return 0.0


def _extract_pad_center_mm(pad: Any, primary_layer_id: int, angle_deg: float) -> Tuple[float, float]:
    """Return pad copper shape center in Y-down mm."""
    if hasattr(pad, "ShapePos"):
        shape_pos = None
        try:
            shape_pos = pad.ShapePos(int(primary_layer_id))
        except TypeError:
            try:
                shape_pos = pad.ShapePos()
            except Exception:
                shape_pos = None
        except Exception:
            shape_pos = None
        if shape_pos is not None and hasattr(shape_pos, "x") and hasattr(shape_pos, "y"):
            return float(shape_pos.x) * 1e-6, float(shape_pos.y) * 1e-6

    try:
        pos = pad.GetPosition()
        cx = float(pos.x) * 1e-6
        cy = float(pos.y) * 1e-6
        if hasattr(pad, "GetOffset"):
            try:
                offset = pad.GetOffset()
                ox = float(offset.x) * 1e-6
                oy = float(offset.y) * 1e-6
                if ox != 0.0 or oy != 0.0:
                    rad = math.radians(angle_deg)
                    ca, sa = math.cos(rad), math.sin(rad)
                    cx += ox * ca + oy * sa
                    cy += -ox * sa + oy * ca
            except Exception:
                pass
        return cx, cy
    except Exception:
        bb = pad.GetBoundingBox()
        return (
            (float(bb.GetX()) + 0.5 * float(bb.GetWidth())) * 1e-6,
            (float(bb.GetY()) + 0.5 * float(bb.GetHeight())) * 1e-6,
        )


def _resolve_pad_layer_indices(
    pad: Any,
    copper_ids: Sequence[int],
    lid_to_idx: Dict[int, int],
) -> List[int]:
    """Resolve 0-based copper layer indices occupied by ``pad``."""
    if not copper_ids:
        return []

    try:
        attrib = pad.GetAttribute()
    except Exception:
        attrib = None

    if attrib == pcbnew_shim.PAD_ATTRIB_NPTH:
        return []

    if hasattr(pad, "GetLayerSet"):
        try:
            lset = pad.GetLayerSet()
        except Exception:
            lset = None
        if lset is not None:
            matched: List[int] = []
            if hasattr(lset, "Contains"):
                try:
                    matched = [
                        idx for idx, lid in enumerate(copper_ids) if lset.Contains(lid)
                    ]
                except Exception:
                    matched = []
            if not matched and hasattr(lset, "CuStack"):
                try:
                    matched = [
                        lid_to_idx[int(lid)]
                        for lid in lset.CuStack()
                        if int(lid) in lid_to_idx
                    ]
                except Exception:
                    matched = []
            if matched:
                return matched

    if attrib == pcbnew_shim.PAD_ATTRIB_PTH:
        return list(range(len(copper_ids)))

    try:
        idx = lid_to_idx.get(int(pad.GetLayer()))
        if idx is not None:
            return [idx]
    except Exception:
        pass

    if hasattr(pad, "GetParent"):
        try:
            parent = pad.GetParent()
            if parent is not None and hasattr(parent, "GetLayer"):
                idx = lid_to_idx.get(int(parent.GetLayer()))
                if idx is not None:
                    return [idx]
        except Exception:
            pass

    return []


def _extract_chain_points_mm(chain: Any) -> Tuple[Tuple[float, float], ...]:
    """Convert a ``SHAPE_LINE_CHAIN`` to a tuple of ``(x_mm, y_mm)``."""
    try:
        count = int(chain.PointCount())
    except Exception:
        return ()
    pts: List[Tuple[float, float]] = []
    for idx in range(count):
        try:
            pt = chain.CPoint(idx) if hasattr(chain, "CPoint") else chain.Point(idx)
            pts.append((float(pt.x) * 1e-6, float(pt.y) * 1e-6))
        except Exception:
            continue
    return tuple(pts)


def _polygon_area_mm2(points: Sequence[Sequence[float]]) -> float:
    """Compute unsigned shoelace area in mm^2 for a 2D polygon."""
    n = len(points)
    if n < 3:
        return 0.0
    area2 = 0.0
    for i in range(n):
        x0 = float(points[i][0])
        y0 = float(points[i][1])
        x1 = float(points[(i + 1) % n][0])
        y1 = float(points[(i + 1) % n][1])
        area2 += x0 * y1 - x1 * y0
    return 0.5 * abs(area2)


def _collapse_poly_points(points: Sequence[Any]) -> Optional[List[List[float]]]:
    """Validate and collapse consecutive/closing duplicate 2D points."""
    if isinstance(points, (str, bytes)) or not isinstance(points, Sequence):
        return None
    pts: List[Tuple[float, float]] = []
    for pt in points:
        if isinstance(pt, (str, bytes)) or not isinstance(pt, Sequence) or len(pt) != 2:
            return None
        try:
            vx = float(pt[0])
            vy = float(pt[1])
        except (TypeError, ValueError):
            return None
        if not (math.isfinite(vx) and math.isfinite(vy)):
            return None
        if not pts or (abs(vx - pts[-1][0]) > 1e-12 or abs(vy - pts[-1][1]) > 1e-12):
            pts.append((vx, vy))

    if len(pts) >= 2 and abs(pts[-1][0] - pts[0][0]) <= 1e-12 and abs(pts[-1][1] - pts[0][1]) <= 1e-12:
        pts.pop()
    if len(pts) < 3 or _polygon_area_mm2(pts) <= 1e-12:
        return None
    return [[x, y] for x, y in pts]


def _normalize_heatsink_rect_dict(region: Any) -> Optional[Dict[str, float]]:
    """Normalize a heatsink rectangle dict or 4-tuple into ``{x_mm, y_mm, width_mm, height_mm}``."""
    if isinstance(region, dict):
        kind_norm = str(region.get("kind") or "").strip().lower()
        if kind_norm in ("polygon", "poly") or (
            not kind_norm and ("points_mm" in region or "points" in region)
        ):
            return None
        if kind_norm and kind_norm not in ("rect", "rectangle"):
            return None
        try:
            x_mm = float(region["x_mm"])
            y_mm = float(region["y_mm"])
            w_mm = float(region["width_mm"])
            h_mm = float(region["height_mm"])
        except (KeyError, TypeError, ValueError):
            return None
    elif isinstance(region, (tuple, list)) and len(region) == 4 and not isinstance(region[0], (tuple, list)):
        try:
            x_mm, y_mm, w_mm, h_mm = (float(v) for v in region)
        except (TypeError, ValueError):
            return None
    else:
        return None
    if not all(math.isfinite(v) for v in (x_mm, y_mm, w_mm, h_mm)):
        return None
    if w_mm <= 0.0 or h_mm <= 0.0:
        return None
    return {
        "x_mm": x_mm,
        "y_mm": y_mm,
        "width_mm": w_mm,
        "height_mm": h_mm,
    }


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


def _normalize_heatsink_region_dict(region: Any) -> Optional[Dict[str, Any]]:
    """Normalize a heatsink rectangle or polygon into its canonical dict representation."""
    if isinstance(region, dict):
        kind_norm = str(region.get("kind") or "").strip().lower()
        is_poly = kind_norm in ("polygon", "poly") or (
            not kind_norm and ("points_mm" in region or "points" in region)
        )
        if is_poly:
            raw_pts = region.get("points_mm") if "points_mm" in region else region.get("points")
            pts = _collapse_poly_points(raw_pts) if raw_pts is not None else None
            if pts is None:
                return None
            return {"kind": "polygon", "points_mm": pts}
        return _normalize_heatsink_rect_dict(region)

    if isinstance(region, (tuple, list)) and len(region) > 0 and isinstance(region[0], (tuple, list)):
        pts = _collapse_poly_points(region)
        if pts is None:
            return None
        return {"kind": "polygon", "points_mm": pts}

    return _normalize_heatsink_rect_dict(region)


def heatsink_region_outline_mm(region: Any) -> Tuple[Tuple[float, float], ...]:
    """Return closed-loop vertices ``((x0, y0), ...)`` in Y-down mm for a rect or polygon heatsink."""
    norm = _normalize_heatsink_region_dict(region)
    if norm is None:
        return ()
    if norm.get("kind") == "polygon":
        return tuple((float(p[0]), float(p[1])) for p in norm["points_mm"])
    x0 = float(norm["x_mm"])
    y0 = float(norm["y_mm"])
    w = float(norm["width_mm"])
    h = float(norm["height_mm"])
    return (
        (x0, y0),
        (x0 + w, y0),
        (x0 + w, y0 + h),
        (x0, y0 + h),
    )


def heatsink_region_bbox_mm(region: Any) -> Tuple[float, float, float, float]:
    """Return ``(x_min_mm, y_min_mm, x_max_mm, y_max_mm)`` for a rect or polygon heatsink."""
    outline = heatsink_region_outline_mm(region)
    if not outline:
        return (0.0, 0.0, 0.0, 0.0)
    return _bbox_from_points(outline)


def normalize_drag_rect(
    x0_mm: float,
    y0_mm: float,
    x1_mm: float,
    y1_mm: float,
    min_size_mm: float = 0.2,
) -> Optional[Dict[str, float]]:
    """Normalize a mouse-drag rectangle into a heatsink region dict.

    Parameters
    ----------
    x0_mm, y0_mm : float
        Drag start point in KiCad Y-down millimeters.
    x1_mm, y1_mm : float
        Drag end point in KiCad Y-down millimeters.
    min_size_mm : float, optional
        Minimum width and height in mm required to accept the drag rectangle
        (prevents accidental single clicks from creating degenerate regions).

    Returns
    -------
    dict or None
        ``{"x_mm", "y_mm", "width_mm", "height_mm"}`` or ``None`` if smaller
        than ``min_size_mm`` or non-finite.
    """
    vals = (float(x0_mm), float(y0_mm), float(x1_mm), float(y1_mm), float(min_size_mm))
    if not all(math.isfinite(v) for v in vals):
        return None
    x_min = min(vals[0], vals[2])
    y_min = min(vals[1], vals[3])
    width = abs(vals[2] - vals[0])
    height = abs(vals[3] - vals[1])
    if width < vals[4] or height < vals[4]:
        return None
    return {
        "x_mm": x_min,
        "y_mm": y_min,
        "width_mm": width,
        "height_mm": height,
    }


# ---------------------------------------------------------------------------
# BoardViewModel
# ---------------------------------------------------------------------------
@dataclass
class BoardViewModel:
    """Complete 2D PCB geometry and hit-test model in KiCad Y-down millimeters.

    Attributes
    ----------
    board_bbox_mm : tuple of (float, float, float, float)
        Overall board bounding box ``(x_min, y_min, width, height)`` in mm.
    layers : list of LayerRenderData
        Copper layers ordered from top (index 0) to bottom.
    vias : list of ViaRenderItem
        Conductive vias with outer diameters, drills, and layer index spans.
    pads : list of PadHitItem
        Copper pads (excluding NPTH holes) with exact outlines and descriptors.
    components : list of ComponentLabelItem
        Component reference/value label items.
    native_eco1_rects : list of Eco1RegionItem
        Native ``User.Eco1`` heatsink boundary shapes from the loaded board.
    heatsink_regions : list of dict
        Mutable list of custom heatsink dicts (rectangles ``{x_mm, y_mm, width_mm, height_mm}``
        and polygons ``{kind: "polygon", points_mm: [[x0, y0], ...]}``).
    nets : list of str
        Sorted unique non-empty net names found on the board.
    board_outline_mm : tuple of (float, float), optional
        Optional detailed board outline polygon vertices in KiCad Y-down mm.
    board_outline_holes_mm : tuple of tuple of (float, float)
        Optional board cutout polygons in KiCad Y-down mm.
    """

    board_bbox_mm: Tuple[float, float, float, float]
    layers: List[LayerRenderData]
    vias: List[ViaRenderItem]
    pads: List[PadHitItem]
    components: List[ComponentLabelItem]
    native_eco1_rects: List[Eco1RegionItem]
    heatsink_regions: List[Dict[str, Any]]
    nets: List[str]
    board_outline_mm: Optional[Tuple[Tuple[float, float], ...]] = None
    board_outline_holes_mm: Tuple[Tuple[Tuple[float, float], ...], ...] = ()
    board_version: int = 0
    heatsink_version: int = 0
    heatsink_side: str = "bottom"
    _pad_by_key: Dict[str, PadHitItem] = field(default_factory=dict, init=False, repr=False)
    _pad_by_name: Dict[str, PadHitItem] = field(default_factory=dict, init=False, repr=False)
    _grid_cell_size_mm: float = field(default=2.0, init=False, repr=False)
    _pad_grid: Dict[Tuple[int, int], List[PadHitItem]] = field(default_factory=dict, init=False, repr=False)
    _oversize_pads: List[PadHitItem] = field(default_factory=list, init=False, repr=False)
    _indexed_pad_count: int = field(default=-1, init=False, repr=False)

    def __post_init__(self) -> None:
        self.heatsink_side = _normalize_heatsink_side(self.heatsink_side)
        self._rebuild_pad_indices()

    def _rebuild_pad_indices(self) -> None:
        self._pad_by_key = {}
        self._pad_by_name = {}
        cs = self._grid_cell_size_mm if self._grid_cell_size_mm > 0.0 else 2.0
        inv_cs = 1.0 / cs
        grid: Dict[Tuple[int, int], List[PadHitItem]] = {}
        oversize: List[PadHitItem] = []
        m_floor = math.floor

        for pad in self.pads:
            if pad.pad_key and pad.pad_key not in self._pad_by_key:
                self._pad_by_key[pad.pad_key] = pad
            if pad.name and pad.name not in self._pad_by_name:
                self._pad_by_name[pad.name] = pad
            desc_name = str(pad.descriptor.get("name", "") or "")
            if desc_name and desc_name not in self._pad_by_name:
                self._pad_by_name[desc_name] = pad

            bx0, by0, bx1, by1 = pad.bbox_mm
            gx0 = m_floor(bx0 * inv_cs)
            gx1 = m_floor(bx1 * inv_cs)
            gy0 = m_floor(by0 * inv_cs)
            gy1 = m_floor(by1 * inv_cs)
            if (gx1 - gx0 + 1) * (gy1 - gy0 + 1) > 256:
                oversize.append(pad)
            else:
                for gx in range(gx0, gx1 + 1):
                    for gy in range(gy0, gy1 + 1):
                        cell = (gx, gy)
                        bucket = grid.get(cell)
                        if bucket is None:
                            grid[cell] = [pad]
                        else:
                            bucket.append(pad)

        self._pad_grid = grid
        self._oversize_pads = oversize
        self._indexed_pad_count = len(self.pads)

    def query_pads_in_bounds(
        self,
        x0_mm: float,
        y0_mm: float,
        x1_mm: float,
        y1_mm: float,
    ) -> List[PadHitItem]:
        """Return candidate pads whose bounding box may intersect ``[x0, x1] x [y0, y1]``."""
        if self._indexed_pad_count != len(self.pads):
            self._rebuild_pad_indices()
        if not self.pads:
            return []

        cs = self._grid_cell_size_mm if self._grid_cell_size_mm > 0.0 else 2.0
        inv_cs = 1.0 / cs
        rx0, rx1 = (min(x0_mm, x1_mm), max(x0_mm, x1_mm))
        ry0, ry1 = (min(y0_mm, y1_mm), max(y0_mm, y1_mm))
        gx0 = math.floor(rx0 * inv_cs)
        gx1 = math.floor(rx1 * inv_cs)
        gy0 = math.floor(ry0 * inv_cs)
        gy1 = math.floor(ry1 * inv_cs)

        n_cells = (gx1 - gx0 + 1) * (gy1 - gy0 + 1)
        if n_cells > 1024 or n_cells > len(self.pads) * 2:
            return list(self.pads)

        grid = self._pad_grid
        seen: Set[int] = set()
        out: List[PadHitItem] = []
        for gx in range(gx0, gx1 + 1):
            for gy in range(gy0, gy1 + 1):
                bucket = grid.get((gx, gy))
                if bucket is None:
                    continue
                for pad in bucket:
                    pid = id(pad)
                    if pid not in seen:
                        seen.add(pid)
                        out.append(pad)
        for pad in self._oversize_pads:
            pid = id(pad)
            if pid not in seen:
                seen.add(pid)
                out.append(pad)
        return out

    def find_pad_by_key(self, pad_key: str) -> Optional[PadHitItem]:
        """Look up a ``PadHitItem`` by its stable ``pad_key``."""
        return self._pad_by_key.get(str(pad_key or ""))

    def find_pad_by_name(self, name: str) -> Optional[PadHitItem]:
        """Look up a ``PadHitItem`` by ``U1.37`` or descriptor display name."""
        return self._pad_by_name.get(str(name or ""))

    def pads_for_net(self, net_name: str) -> List[PadHitItem]:
        """Return all pads belonging to ``net_name``."""
        target = str(net_name or "")
        return [p for p in self.pads if p.net_name == target]

    def update_heatsink_regions(
        self,
        regions: Optional[Sequence[Any]],
    ) -> List[Dict[str, Any]]:
        """Replace ``heatsink_regions`` in place with normalized copies."""
        normalized: List[Dict[str, Any]] = []
        for reg in (regions or ()):
            norm = _normalize_heatsink_region_dict(reg)
            if norm is not None:
                normalized.append(norm)
        self.heatsink_regions[:] = normalized
        self.heatsink_version += 1
        return self.heatsink_regions

    def update_heatsink_side(self, side: Optional[str]) -> str:
        """Validate and update ``heatsink_side`` (``'bottom'`` or ``'top'``)."""
        norm = _normalize_heatsink_side(side)
        if norm != self.heatsink_side:
            self.heatsink_side = norm
            self.heatsink_version += 1
        return self.heatsink_side

    def net_bounds_mm(self, net_name: str) -> Optional[Tuple[float, float, float, float]]:
        """Return ``(x_min, y_min, x_max, y_max)`` covering all copper of ``net_name``."""
        target = str(net_name or "")
        if not target:
            return None
        xs: List[float] = []
        ys: List[float] = []

        for p in self.pads:
            if p.net_name == target:
                xs.extend((p.bbox_mm[0], p.bbox_mm[2]))
                ys.extend((p.bbox_mm[1], p.bbox_mm[3]))
        for v in self.vias:
            if v.net_name == target:
                r = 0.5 * max(0.0, v.outer_d_mm)
                xs.extend((v.x_mm - r, v.x_mm + r))
                ys.extend((v.y_mm - r, v.y_mm + r))
        for layer in self.layers:
            for x0, y0, x1, y1, w_mm, tnet in layer.tracks:
                if tnet == target:
                    hw = 0.5 * max(0.0, w_mm)
                    xs.extend((min(x0, x1) - hw, max(x0, x1) + hw))
                    ys.extend((min(y0, y1) - hw, max(y0, y1) + hw))
            for arc in layer.arcs:
                if arc.net_name == target:
                    xs.extend((arc.bbox_mm[0], arc.bbox_mm[2]))
                    ys.extend((arc.bbox_mm[1], arc.bbox_mm[3]))
            for zone in layer.zones:
                if zone.net_name == target:
                    xs.extend((zone.bbox_mm[0], zone.bbox_mm[2]))
                    ys.extend((zone.bbox_mm[1], zone.bbox_mm[3]))

        if not xs or not ys:
            return None
        return (min(xs), min(ys), max(xs), max(ys))

    @classmethod
    def from_board(
        cls,
        board: Any,
        copper_ids: Optional[Sequence[int]] = None,
        layer_names: Optional[Sequence[str]] = None,
        board_pads: Optional[Sequence[Dict[str, Any]]] = None,
        heatsink_regions: Optional[Sequence[Any]] = None,
        heatsink_side: Optional[str] = None,
    ) -> "BoardViewModel":
        """Build a :class:`BoardViewModel` from a duck-typed or native KiCad board.

        Parameters
        ----------
        board : IPC2581Board or pcbnew.BOARD
            Loaded board instance.
        copper_ids : sequence of int, optional
            Ordered copper layer IDs (top to bottom). Auto-detected if omitted.
        layer_names : sequence of str, optional
            Copper layer display names matching ``copper_ids``.
        board_pads : sequence of dict, optional
            Precomputed upstream pad descriptors (e.g., from
            ``ThermalPlugin._collect_board_pad_descriptors``) to align
            descriptor fields by ``pad_key``.
        heatsink_regions : sequence of dict or 4-tuple, optional
            Custom user heatsink rectangles ``{x_mm, y_mm, width_mm, height_mm}``.

        Returns
        -------
        BoardViewModel
            Populated 2D view model in KiCad Y-down millimeters.
        """
        c_ids = list(copper_ids or [])
        if not c_ids:
            c_ids = list(getattr(board, "_copper_ids", []) or [])
        if not c_ids and hasattr(board, "GetEnabledLayers"):
            lset = board.GetEnabledLayers()
            c_ids = [
                lid for lid in range(32)
                if pcbnew_shim.IsCopperLayer(lid) and lset.Contains(lid)
            ]
            c_ids.sort(key=pcbnew_shim.CopperLayerToOrdinal)
        if not c_ids:
            c_ids = [pcbnew_shim.F_Cu, pcbnew_shim.B_Cu]

        l_names = list(layer_names or [])
        resolved_names: List[str] = []
        for idx, lid in enumerate(c_ids):
            if idx < len(l_names) and l_names[idx]:
                resolved_names.append(str(l_names[idx]))
            else:
                try:
                    resolved_names.append(str(board.GetLayerName(lid)))
                except Exception:
                    resolved_names.append(
                        pcbnew_shim.STANDARD_LAYER_NAMES.get(int(lid), f"Layer_{lid}")
                    )

        lid_to_idx: Dict[int, int] = {int(lid): idx for idx, lid in enumerate(c_ids)}
        total_layers = len(c_ids)

        layers: List[LayerRenderData] = []
        for idx, (lid, lname) in enumerate(zip(c_ids, resolved_names)):
            rgb, hex_col = default_layer_color(idx, int(lid), lname, total_layers)
            layers.append(
                LayerRenderData(
                    index=idx,
                    layer_id=int(lid),
                    name=lname,
                    color_rgb=rgb,
                    color_hex=hex_col,
                )
            )

        net_set: Set[str] = set()

        # 1. Board bounding box in Y-down mm
        try:
            bbox = board.GetBoundingBox()
        except Exception:
            bbox = board.ComputeBoundingBox(True)
        bx = float(bbox.GetX()) * 1e-6
        by = float(bbox.GetY()) * 1e-6
        bw = max(0.0, float(bbox.GetWidth()) * 1e-6)
        bh = max(0.0, float(bbox.GetHeight()) * 1e-6)
        board_bbox_mm = (bx, by, bw, bh)

        # Optional detailed outline from IPC2581Document (flipped Y-up -> Y-down)
        doc = getattr(board, "document", None)
        board_outline_mm: Optional[Tuple[Tuple[float, float], ...]] = None
        board_outline_holes_mm: Tuple[Tuple[Tuple[float, float], ...], ...] = ()
        if doc is not None and getattr(doc, "board_outline", None) is not None:
            outline = doc.board_outline
            if len(outline.points) >= 3:
                board_outline_mm = tuple(
                    (float(p.x_mm), -float(p.y_mm)) for p in outline.points
                )
                board_outline_holes_mm = tuple(
                    tuple((float(p.x_mm), -float(p.y_mm)) for p in hole)
                    for hole in outline.cutouts
                    if len(hole) >= 3
                )

        # 2. Zones
        try:
            zones_iter = list(board.Zones() if hasattr(board, "Zones") else board.GetZones())
        except Exception:
            zones_iter = []

        for zone in zones_iter:
            try:
                if getattr(zone, "GetIsRuleArea", lambda: False)():
                    continue
                if getattr(zone, "GetIsKeepout", lambda: False)():
                    continue
            except Exception:
                pass
            try:
                if hasattr(zone, "IsFilled") and not zone.IsFilled():
                    continue
            except Exception:
                pass

            try:
                z_net = str(zone.GetNetname() or "")
            except Exception:
                z_net = ""
            if z_net:
                net_set.add(z_net)

            zone_layer_indices: List[int] = []
            for idx, lid in enumerate(c_ids):
                try:
                    if hasattr(zone, "IsOnLayer") and zone.IsOnLayer(lid):
                        zone_layer_indices.append(idx)
                    elif hasattr(zone, "GetLayerSet") and zone.GetLayerSet().Contains(lid):
                        zone_layer_indices.append(idx)
                except Exception:
                    continue
            if not zone_layer_indices:
                try:
                    z_idx = lid_to_idx.get(int(zone.GetLayer()))
                    if z_idx is not None:
                        zone_layer_indices.append(z_idx)
                except Exception:
                    pass

            for l_idx in zone_layer_indices:
                lid = c_ids[l_idx]
                poly_set = None
                if hasattr(zone, "GetFilledPolysList"):
                    try:
                        poly_set = zone.GetFilledPolysList(lid)
                    except TypeError:
                        poly_set = zone.GetFilledPolysList()
                    except Exception:
                        poly_set = None
                if poly_set is None and hasattr(zone, "Outline"):
                    try:
                        poly_set = zone.Outline()
                    except Exception:
                        poly_set = None
                if poly_set is None:
                    continue

                try:
                    n_outlines = int(poly_set.OutlineCount())
                except Exception:
                    n_outlines = 0
                for o_idx in range(n_outlines):
                    outer_pts = _extract_chain_points_mm(poly_set.Outline(o_idx))
                    if len(outer_pts) < 3:
                        continue
                    holes: List[Tuple[Tuple[float, float], ...]] = []
                    try:
                        n_holes = int(poly_set.HoleCount(o_idx))
                    except Exception:
                        n_holes = 0
                    for h_idx in range(n_holes):
                        h_pts = _extract_chain_points_mm(poly_set.Hole(o_idx, h_idx))
                        if len(h_pts) >= 3:
                            holes.append(h_pts)
                    layers[l_idx].zones.append(
                        ZoneRenderItem(
                            outer_mm=outer_pts,
                            holes_mm=tuple(holes),
                            net_name=z_net,
                            bbox_mm=_bbox_from_points(outer_pts),
                        )
                    )

        # 3. Tracks, Arcs, and Vias
        vias: List[ViaRenderItem] = []
        try:
            tracks_iter = list(board.Tracks() if hasattr(board, "Tracks") else board.GetTracks())
        except Exception:
            tracks_iter = []

        for item in tracks_iter:
            try:
                t_net = str(item.GetNetname() or "")
            except Exception:
                try:
                    t_net = str(item.GetNet().GetNetname() or "")
                except Exception:
                    t_net = ""
            if t_net:
                net_set.add(t_net)

            cls_name = type(item).__name__.upper()
            is_via = "VIA" in cls_name or hasattr(item, "GetDrillValue")
            if is_via:
                try:
                    pos = item.GetPosition()
                    vx, vy = float(pos.x) * 1e-6, float(pos.y) * 1e-6
                except Exception:
                    continue
                try:
                    drill_mm = max(0.0, float(item.GetDrillValue()) * 1e-6)
                except Exception:
                    try:
                        drill_mm = max(0.0, float(item.GetDrill()) * 1e-6)
                    except Exception:
                        drill_mm = 0.0
                via_indices: List[int] = []
                if hasattr(item, "GetLayerSet"):
                    try:
                        lset = item.GetLayerSet()
                        via_indices = [
                            idx for idx, lid in enumerate(c_ids) if lset.Contains(lid)
                        ]
                    except Exception:
                        via_indices = []
                if not via_indices:
                    via_indices = list(range(total_layers))
                outer_d_mm = 0.0
                for idx in via_indices:
                    try:
                        w = float(item.GetWidth(c_ids[idx])) * 1e-6
                    except TypeError:
                        w = float(item.GetWidth()) * 1e-6
                    except Exception:
                        w = 0.0
                    if w > outer_d_mm:
                        outer_d_mm = w
                if outer_d_mm <= 0.0:
                    try:
                        outer_d_mm = max(drill_mm, float(item.GetWidth()) * 1e-6)
                    except Exception:
                        outer_d_mm = drill_mm
                r_via = 0.5 * max(0.0, outer_d_mm)
                vias.append(
                    ViaRenderItem(
                        x_mm=vx,
                        y_mm=vy,
                        outer_d_mm=outer_d_mm,
                        drill_mm=drill_mm,
                        layer_indices=tuple(via_indices),
                        net_name=t_net,
                        bbox_mm=(vx - r_via, vy - r_via, vx + r_via, vy + r_via),
                    )
                )
                continue

            try:
                lid = int(item.GetLayer())
            except Exception:
                continue
            l_idx = lid_to_idx.get(lid)
            if l_idx is None:
                continue

            try:
                width_mm = max(0.0, float(item.GetWidth()) * 1e-6)
            except Exception:
                width_mm = 0.0

            if hasattr(item, "GetMid"):
                try:
                    s_pt = item.GetStart()
                    m_pt = item.GetMid()
                    e_pt = item.GetEnd()
                    pts = _sample_arc_points_mm(
                        float(s_pt.x) * 1e-6,
                        float(s_pt.y) * 1e-6,
                        float(m_pt.x) * 1e-6,
                        float(m_pt.y) * 1e-6,
                        float(e_pt.x) * 1e-6,
                        float(e_pt.y) * 1e-6,
                    )
                    layers[l_idx].arcs.append(
                        ArcRenderItem(
                            points_mm=pts,
                            width_mm=width_mm,
                            net_name=t_net,
                            bbox_mm=_bbox_from_points(pts, pad_mm=0.5 * width_mm),
                        )
                    )
                    continue
                except Exception:
                    pass

            try:
                s_pt = item.GetStart()
                e_pt = item.GetEnd()
                tx0 = float(s_pt.x) * 1e-6
                ty0 = float(s_pt.y) * 1e-6
                tx1 = float(e_pt.x) * 1e-6
                ty1 = float(e_pt.y) * 1e-6
                layers[l_idx].tracks.append(
                    (tx0, ty0, tx1, ty1, width_mm, t_net)
                )
                layers[l_idx].track_bboxes.append(
                    _track_bbox(tx0, ty0, tx1, ty1, width_mm)
                )
            except Exception:
                continue

        # 4. Footprints, Component Labels, and Pads
        bp_by_key: Dict[str, Dict[str, Any]] = {}
        for bp in (board_pads or ()):
            if isinstance(bp, dict) and bp.get("pad_key"):
                bp_by_key[str(bp["pad_key"])] = bp

        pads: List[PadHitItem] = []
        components: List[ComponentLabelItem] = []
        try:
            fps = list(board.Footprints() if hasattr(board, "Footprints") else board.GetFootprints())
        except Exception:
            fps = []

        for fp in fps:
            try:
                ref = str(fp.GetReference() or "")
            except Exception:
                ref = ""
            try:
                val = str(fp.GetValue() or "") if hasattr(fp, "GetValue") else ""
            except Exception:
                val = ""
            try:
                fp_pos = fp.GetPosition()
                fp_x_mm, fp_y_mm = float(fp_pos.x) * 1e-6, float(fp_pos.y) * 1e-6
            except Exception:
                fp_x_mm, fp_y_mm = 0.0, 0.0
            try:
                fp_layer_idx = lid_to_idx.get(int(fp.GetLayer()), 0)
            except Exception:
                fp_layer_idx = 0

            fp_pad_bboxes: List[Tuple[float, float, float, float]] = []

            for pad in fp.Pads():
                try:
                    attrib = pad.GetAttribute()
                except Exception:
                    attrib = None
                if attrib == pcbnew_shim.PAD_ATTRIB_NPTH:
                    continue

                pad_l_indices = _resolve_pad_layer_indices(pad, c_ids, lid_to_idx)
                if not pad_l_indices:
                    pad_l_indices = [fp_layer_idx] if total_layers > 0 else []
                pad_l_names = tuple(
                    resolved_names[i] for i in pad_l_indices if 0 <= i < len(resolved_names)
                )

                primary_idx = pad_l_indices[0] if pad_l_indices else 0
                if len(pad_l_indices) > 1 and fp_layer_idx in pad_l_indices:
                    primary_idx = fp_layer_idx
                primary_lid = c_ids[primary_idx] if 0 <= primary_idx < len(c_ids) else pcbnew_shim.F_Cu
                primary_lname = (
                    resolved_names[primary_idx]
                    if 0 <= primary_idx < len(resolved_names)
                    else str(primary_lid)
                )

                try:
                    pad_num = str(pad.GetNumber() or "")
                except Exception:
                    pad_num = ""

                try:
                    net_name = str(pad.GetNetname() or "")
                except Exception:
                    try:
                        net_name = str(pad.GetNet().GetNetname() or "")
                    except Exception:
                        net_name = ""
                if net_name:
                    net_set.add(net_name)

                try:
                    net_code = int(pad.GetNetCode())
                except Exception:
                    try:
                        net_code = int(pad.GetNet().GetNetCode())
                    except Exception:
                        net_code = 0

                try:
                    pos = pad.GetPosition()
                    px_iu, py_iu = int(pos.x), int(pos.y)
                except Exception:
                    px_iu, py_iu = 0, 0

                pad_key = f"{ref}:{pad_num}:{net_code}:{px_iu}:{py_iu}"
                pad_disp_name = f"{ref}.{pad_num}" if ref else pad_num

                try:
                    size = pad.GetSize()
                    w_mm = max(0.0, float(size.x) * 1e-6)
                    h_mm = max(0.0, float(size.y) * 1e-6)
                except Exception:
                    w_mm, h_mm = 0.0, 0.0

                try:
                    drill = pad.GetDrillSize()
                    dx_mm = max(0.0, float(drill.x) * 1e-6)
                    dy_mm = max(0.0, float(drill.y) * 1e-6)
                except Exception:
                    dx_mm, dy_mm = 0.0, 0.0

                is_pth = bool(
                    attrib == pcbnew_shim.PAD_ATTRIB_PTH
                    or dx_mm > 0.0
                    or dy_mm > 0.0
                    or len(pad_l_indices) > 1
                )

                angle_deg = _extract_pad_orientation_deg(pad)
                cx_mm, cy_mm = _extract_pad_center_mm(pad, primary_lid, angle_deg)
                shape_str, cr_mm, chamfer_ratio, chamfer_pos = _extract_pad_shape_info(pad)

                custom_polys = getattr(pad, "_custom_polygons_mm", None)
                custom_outer: Optional[Tuple[Tuple[float, float], ...]] = None
                pad_holes: List[Tuple[Tuple[float, float], ...]] = []
                if custom_polys:
                    first_outer, first_holes = custom_polys[0]
                    if len(first_outer) >= 3:
                        custom_outer = tuple((float(px), float(py)) for px, py in first_outer)
                        for hole in first_holes:
                            if len(hole) >= 3:
                                pad_holes.append(tuple((float(px), float(py)) for px, py in hole))

                if shape_str == "donut" and custom_outer is None:
                    model = getattr(pad, "_model", None)
                    prim = getattr(model, "primitive", None) if model is not None else None
                    r_out = 0.5 * max(
                        float(getattr(prim, "diameter_mm", 0.0) or 0.0),
                        w_mm,
                        h_mm,
                    )
                    r_in = 0.5 * max(0.0, float(getattr(prim, "inner_diameter_mm", 0.0) or 0.0))
                    if r_out > 0.0:
                        custom_outer = tuple(
                            (cx_mm + r_out * math.cos(2.0 * math.pi * i / 24.0),
                             cy_mm + r_out * math.sin(2.0 * math.pi * i / 24.0))
                            for i in range(24)
                        )
                        if r_in > 0.0:
                            pad_holes.append(
                                tuple(
                                    (cx_mm + r_in * math.cos(2.0 * math.pi * i / 24.0),
                                     cy_mm + r_in * math.sin(2.0 * math.pi * i / 24.0))
                                    for i in range(24)
                                )
                            )

                outline_mm = _build_pad_outline_mm(
                    shape=shape_str,
                    cx=cx_mm,
                    cy=cy_mm,
                    width_mm=w_mm,
                    height_mm=h_mm,
                    rotation_deg=angle_deg,
                    corner_radius_mm=cr_mm,
                    chamfer_ratio=chamfer_ratio,
                    chamfer_positions=chamfer_pos,
                    custom_outer=custom_outer,
                )

                if outline_mm:
                    pad_bbox = _bbox_from_points(outline_mm)
                else:
                    try:
                        pbb = pad.GetBoundingBox()
                        px0 = float(pbb.GetX()) * 1e-6
                        py0 = float(pbb.GetY()) * 1e-6
                        pad_bbox = (
                            px0,
                            py0,
                            px0 + max(0.0, float(pbb.GetWidth()) * 1e-6),
                            py0 + max(0.0, float(pbb.GetHeight()) * 1e-6),
                        )
                    except Exception:
                        pad_bbox = (
                            cx_mm - 0.5 * w_mm,
                            cy_mm - 0.5 * h_mm,
                            cx_mm + 0.5 * w_mm,
                            cy_mm + 0.5 * h_mm,
                        )

                area_mm2 = _polygon_area(outline_mm)
                for h_pts in pad_holes:
                    area_mm2 = max(0.0, area_mm2 - _polygon_area(h_pts))
                if area_mm2 <= 0.0:
                    area_mm2 = max(0.0, w_mm * h_mm)

                # Build descriptor compatible with SettingsDialog, PadPickerDialog,
                # ThermalPlugin, and headless_api.
                matched_bp = bp_by_key.get(pad_key)
                if matched_bp is not None:
                    descriptor = dict(matched_bp)
                    descriptor.setdefault("ref", ref)
                    descriptor.setdefault("pad", pad_num)
                    descriptor.setdefault("net", net_name)
                    descriptor["pad_key"] = pad_key
                    descriptor["net_name"] = str(descriptor.get("net_name", net_name) or net_name)
                    descriptor["net_code"] = int(descriptor.get("net_code", net_code))
                    descriptor["layer"] = str(descriptor.get("layer", primary_lname) or primary_lname)
                    descriptor.setdefault("current_a", 0.0)
                    if not descriptor.get("name"):
                        descriptor["name"] = pad_disp_name
                else:
                    descriptor = {
                        "pad_key": pad_key,
                        "name": pad_disp_name,
                        "ref": ref,
                        "pad": pad_num,
                        "net": net_name,
                        "net_name": net_name,
                        "net_code": net_code,
                        "layer": primary_lname,
                        "current_a": 0.0,
                    }

                fp_pad_bboxes.append(pad_bbox)
                pads.append(
                    PadHitItem(
                        pad_key=pad_key,
                        name=pad_disp_name,
                        ref=ref,
                        pad_number=pad_num,
                        net_name=net_name,
                        net_code=net_code,
                        layer_indices=tuple(pad_l_indices),
                        layer_names=pad_l_names,
                        primary_layer_idx=primary_idx,
                        x_mm=cx_mm,
                        y_mm=cy_mm,
                        width_mm=w_mm,
                        height_mm=h_mm,
                        rotation_deg=angle_deg,
                        shape=shape_str,
                        is_pth=is_pth,
                        bbox_mm=pad_bbox,
                        outline_mm=outline_mm,
                        descriptor=descriptor,
                        drill_x_mm=dx_mm,
                        drill_y_mm=dy_mm,
                        corner_radius_mm=cr_mm,
                        chamfer_ratio=chamfer_ratio,
                        chamfer_positions=chamfer_pos,
                        holes_mm=tuple(pad_holes),
                        area_mm2=area_mm2,
                    )
                )

            if ref and ref != "_BOARD":
                if fp_pad_bboxes:
                    comp_bbox = (
                        min(b[0] for b in fp_pad_bboxes),
                        min(b[1] for b in fp_pad_bboxes),
                        max(b[2] for b in fp_pad_bboxes),
                        max(b[3] for b in fp_pad_bboxes),
                    )
                else:
                    comp_bbox = (fp_x_mm - 0.5, fp_y_mm - 0.5, fp_x_mm + 0.5, fp_y_mm + 0.5)
                components.append(
                    ComponentLabelItem(
                        ref=ref,
                        value=val,
                        x_mm=fp_x_mm,
                        y_mm=fp_y_mm,
                        bbox_mm=comp_bbox,
                        layer_idx=fp_layer_idx,
                    )
                )

        # 5. Custom heatsink regions + native Eco1 shapes
        norm_heatsinks: List[Dict[str, Any]] = []
        for reg in (heatsink_regions or ()):
            norm = _normalize_heatsink_region_dict(reg)
            if norm is not None:
                norm_heatsinks.append(norm)

        native_eco1: List[Eco1RegionItem] = []
        if doc is not None and hasattr(doc, "eco1_shapes"):
            for shape in getattr(doc, "eco1_shapes", ()) or ():
                bb = shape.bbox
                x_min = float(bb.x_min_mm)
                y_min = -float(bb.y_max_mm)
                w = max(0.0, float(bb.width_mm))
                h = max(0.0, float(bb.height_mm))
                if shape.polygon is not None and len(shape.polygon.points) >= 3:
                    outline_pts = tuple(
                        (float(p.x_mm), -float(p.y_mm)) for p in shape.polygon.points
                    )
                else:
                    outline_pts = (
                        (x_min, y_min),
                        (x_min + w, y_min),
                        (x_min + w, y_min + h),
                        (x_min, y_min + h),
                    )
                native_eco1.append(
                    Eco1RegionItem(
                        x_mm=x_min,
                        y_mm=y_min,
                        width_mm=w,
                        height_mm=h,
                        outline_mm=outline_pts,
                        bbox_mm=_bbox_from_points(outline_pts),
                    )
                )
        else:
            eco1_id = int(getattr(board, "_eco1_id", pcbnew_shim.Eco1_User))
            try:
                drawings = list(board.GetDrawings() if hasattr(board, "GetDrawings") else [])
            except Exception:
                drawings = []
            eco1_drawings = []
            for d in drawings:
                try:
                    if int(d.GetLayer()) == eco1_id:
                        eco1_drawings.append(d)
                except Exception:
                    continue
            # Exclude trailing custom heatsink regions when board was constructed with them
            native_count = max(0, len(eco1_drawings) - len(norm_heatsinks))
            for d in eco1_drawings[:native_count]:
                try:
                    dbb = d.GetBoundingBox()
                    dx = float(dbb.GetX()) * 1e-6
                    dy = float(dbb.GetY()) * 1e-6
                    dw = max(0.0, float(dbb.GetWidth()) * 1e-6)
                    dh = max(0.0, float(dbb.GetHeight()) * 1e-6)
                    outline_pts: Tuple[Tuple[float, float], ...] = ()
                    poly_attr = getattr(d, "heatsink_polygon_mm", None)
                    if poly_attr is not None and len(poly_attr) >= 3:
                        outline_pts = tuple((float(p[0]), float(p[1])) for p in poly_attr)
                    elif hasattr(d, "GetPolyShape"):
                        try:
                            pset = d.GetPolyShape()
                            if pset is not None and int(pset.OutlineCount()) > 0:
                                outline_pts = _chain_to_mm(pset.Outline(0))
                        except Exception:
                            outline_pts = ()
                    if len(outline_pts) < 3:
                        outline_pts = (
                            (dx, dy),
                            (dx + dw, dy),
                            (dx + dw, dy + dh),
                            (dx, dy + dh),
                        )
                    bbox_item = _bbox_from_points(outline_pts)
                    native_eco1.append(
                        Eco1RegionItem(
                            x_mm=bbox_item[0],
                            y_mm=bbox_item[1],
                            width_mm=max(0.0, bbox_item[2] - bbox_item[0]),
                            height_mm=max(0.0, bbox_item[3] - bbox_item[1]),
                            outline_mm=outline_pts,
                            bbox_mm=bbox_item,
                        )
                    )
                except Exception:
                    continue

        resolved_heatsink_side = (
            _normalize_heatsink_side(heatsink_side)
            if heatsink_side is not None
            else _normalize_heatsink_side(getattr(board, "heatsink_side", "bottom"))
        )

        return cls(
            board_bbox_mm=board_bbox_mm,
            layers=layers,
            vias=vias,
            pads=pads,
            components=components,
            native_eco1_rects=native_eco1,
            heatsink_regions=norm_heatsinks,
            nets=sorted(net_set),
            board_outline_mm=board_outline_mm,
            board_outline_holes_mm=board_outline_holes_mm,
            heatsink_side=resolved_heatsink_side,
        )


# ---------------------------------------------------------------------------
# BoardViewport
# ---------------------------------------------------------------------------
class BoardViewport:
    """2D pan/zoom viewport mapping KiCad Y-down mm to screen pixels.

    Parameters
    ----------
    center_x_mm : float, optional
        World X coordinate at the center of the canvas (mm).
    center_y_mm : float, optional
        World Y coordinate at the center of the canvas (mm).
    scale_px_per_mm : float, optional
        Zoom factor in screen pixels per millimeter.
    canvas_w : int, optional
        Canvas width in pixels.
    canvas_h : int, optional
        Canvas height in pixels.
    min_scale : float, optional
        Minimum allowed zoom scale (px/mm).
    max_scale : float, optional
        Maximum allowed zoom scale (px/mm).
    """

    def __init__(
        self,
        center_x_mm: float = 0.0,
        center_y_mm: float = 0.0,
        scale_px_per_mm: float = 10.0,
        canvas_w: int = 800,
        canvas_h: int = 600,
        min_scale: float = 0.25,
        max_scale: float = 500.0,
    ) -> None:
        self.center_x_mm = float(center_x_mm)
        self.center_y_mm = float(center_y_mm)
        self.min_scale = max(1e-4, float(min_scale))
        self.max_scale = max(self.min_scale, float(max_scale))
        self.scale_px_per_mm = max(
            self.min_scale, min(self.max_scale, float(scale_px_per_mm))
        )
        self.canvas_w = max(1, int(canvas_w))
        self.canvas_h = max(1, int(canvas_h))

    def set_canvas_size(self, canvas_w: int, canvas_h: int) -> None:
        """Update canvas pixel dimensions."""
        self.canvas_w = max(1, int(canvas_w))
        self.canvas_h = max(1, int(canvas_h))

    def fit_bounds(
        self,
        x_min: float,
        y_min: float,
        width: float,
        height: float,
        padding_frac: float = 0.06,
    ) -> None:
        """Fit a world-space bounding box into the canvas with padding.

        Parameters
        ----------
        x_min, y_min : float
            Top-left world coordinates in mm.
        width, height : float
            Box dimensions in mm.
        padding_frac : float, optional
            Fractional margin reserved on each side of the canvas.
        """
        w = max(1e-3, float(width))
        h = max(1e-3, float(height))
        self.center_x_mm = float(x_min) + 0.5 * w
        self.center_y_mm = float(y_min) + 0.5 * h

        pad = max(0.0, min(0.45, float(padding_frac)))
        usable_w = max(1.0, float(self.canvas_w) * (1.0 - 2.0 * pad))
        usable_h = max(1.0, float(self.canvas_h) * (1.0 - 2.0 * pad))
        raw_scale = min(usable_w / w, usable_h / h)
        self.scale_px_per_mm = max(self.min_scale, min(self.max_scale, raw_scale))

    def world_to_screen(self, x_mm: float, y_mm: float) -> Tuple[float, float]:
        """Convert KiCad Y-down mm coordinates to canvas pixel coordinates."""
        px = (float(x_mm) - self.center_x_mm) * self.scale_px_per_mm + 0.5 * float(self.canvas_w)
        py = (float(y_mm) - self.center_y_mm) * self.scale_px_per_mm + 0.5 * float(self.canvas_h)
        return (px, py)

    def screen_to_world(self, px: float, py: float) -> Tuple[float, float]:
        """Convert canvas pixel coordinates to KiCad Y-down mm coordinates."""
        scale = self.scale_px_per_mm if self.scale_px_per_mm > 0.0 else 1e-6
        x_mm = (float(px) - 0.5 * float(self.canvas_w)) / scale + self.center_x_mm
        y_mm = (float(py) - 0.5 * float(self.canvas_h)) / scale + self.center_y_mm
        return (x_mm, y_mm)

    def zoom_at(
        self,
        px: float,
        py: float,
        factor: float,
        min_scale: Optional[float] = None,
        max_scale: Optional[float] = None,
    ) -> float:
        """Zoom by ``factor`` while keeping the world point under ``(px, py)`` fixed.

        Parameters
        ----------
        px, py : float
            Anchor cursor position in canvas pixels.
        factor : float
            Multiplicative scale factor (``> 1`` zooms in, ``< 1`` zooms out).
        min_scale, max_scale : float, optional
            Optional zoom clamp overrides.

        Returns
        -------
        float
            Updated ``scale_px_per_mm``.
        """
        if factor <= 0.0 or not math.isfinite(float(factor)):
            return self.scale_px_per_mm

        wx, wy = self.screen_to_world(px, py)
        lo = self.min_scale if min_scale is None else max(1e-4, float(min_scale))
        hi = self.max_scale if max_scale is None else max(lo, float(max_scale))
        new_scale = max(lo, min(hi, self.scale_px_per_mm * float(factor)))

        self.scale_px_per_mm = new_scale
        self.center_x_mm = wx - (float(px) - 0.5 * float(self.canvas_w)) / new_scale
        self.center_y_mm = wy - (float(py) - 0.5 * float(self.canvas_h)) / new_scale
        return new_scale

    def pan_by_px(self, dx_px: float, dy_px: float) -> None:
        """Pan the viewport by a pixel drag delta ``(dx_px, dy_px)``."""
        scale = self.scale_px_per_mm if self.scale_px_per_mm > 0.0 else 1e-6
        self.center_x_mm -= float(dx_px) / scale
        self.center_y_mm -= float(dy_px) / scale

    def zoom_to_rect(
        self,
        x0_mm: float,
        y0_mm: float,
        x1_mm: float,
        y1_mm: float,
        padding_frac: float = 0.25,
    ) -> None:
        """Zoom and center on a world-space rectangle (e.g., a pad or net).

        Parameters
        ----------
        x0_mm, y0_mm, x1_mm, y1_mm : float
            Opposite corners of the target world rectangle in mm.
        padding_frac : float, optional
            Fractional padding margin on each side (default ``0.25``).
        """
        x_min = min(float(x0_mm), float(x1_mm))
        y_min = min(float(y0_mm), float(y1_mm))
        raw_w = abs(float(x1_mm) - float(x0_mm))
        raw_h = abs(float(y1_mm) - float(y0_mm))
        w = max(raw_w, 0.5)
        h = max(raw_h, 0.5)
        adj_x = x_min - 0.5 * (w - raw_w)
        adj_y = y_min - 0.5 * (h - raw_h)
        self.fit_bounds(adj_x, adj_y, w, h, padding_frac=padding_frac)

    def visible_world_bounds(self) -> Tuple[float, float, float, float]:
        """Return ``(x_min_mm, y_min_mm, x_max_mm, y_max_mm)`` visible on screen."""
        x0, y0 = self.screen_to_world(0.0, 0.0)
        x1, y1 = self.screen_to_world(float(self.canvas_w), float(self.canvas_h))
        return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))

    def project_poly_decimated(
        self,
        pts_mm: Sequence[Tuple[float, float]],
        min_dist_px: float = 1.5,
        *,
        closed: bool = True,
    ) -> List[Tuple[float, float]]:
        """Project world mm polygon/polyline points to screen pixels with decimation."""
        return project_and_decimate_points(
            pts_mm,
            self.center_x_mm,
            self.center_y_mm,
            self.scale_px_per_mm,
            0.5 * float(self.canvas_w),
            0.5 * float(self.canvas_h),
            min_dist_px=min_dist_px,
            closed=closed,
        )


# ---------------------------------------------------------------------------
# BoardSelectionState
# ---------------------------------------------------------------------------
VALID_INTERACTION_MODES: Tuple[str, ...] = (
    "select_pads",
    "draw_heatsink",
    "draw_heatsink_poly",
)


class BoardSelectionState:
    """Interactive layer visibility, filter, hover, pad selection, and hit-testing state.

    Parameters
    ----------
    visible_layers : iterable of int, optional
        Visible 0-based copper layer indices. If omitted (``None``), all layers
        are treated as visible until explicitly set or initialized via
        :meth:`from_view_model`.
    show_vias : bool, optional
        Whether vias are displayed.
    show_labels : bool, optional
        Whether component RefDes labels are displayed.
    show_heatsink : bool, optional
        Whether ``User.Eco1`` and custom heatsink overlays are displayed.
    mode : str, optional
        Interaction mode: ``"select_pads"``, ``"draw_heatsink"``, or
        ``"draw_heatsink_poly"``.
    net_filter : str, optional
        Active net filter (``""`` for all nets, ``"(no net)"`` for unassigned).
    search_text : str, optional
        Case-insensitive search filter string for pad lists.
    selected_pad_keys : sequence of str, optional
        Initial insertion-ordered selected pad keys.
    hovered_pad_key : str, optional
        Currently hovered pad key.
    highlight_net : str, optional
        Net name to emphasize across copper features.
    selected_heatsink_idx : int, optional
        Index of the currently selected custom heatsink region.
    heatsink_poly_draft : sequence of (float, float), optional
        In-progress polygon heatsink vertices in KiCad Y-down mm.
    """

    def __init__(
        self,
        visible_layers: Optional[Iterable[int]] = None,
        show_vias: bool = True,
        show_labels: bool = True,
        show_heatsink: bool = True,
        mode: str = "select_pads",
        net_filter: str = "",
        search_text: str = "",
        selected_pad_keys: Optional[Sequence[str]] = None,
        hovered_pad_key: Optional[str] = None,
        highlight_net: str = "",
        selected_heatsink_idx: Optional[int] = None,
        heatsink_poly_draft: Optional[Sequence[Tuple[float, float]]] = None,
    ) -> None:
        self._all_layers_implicit = visible_layers is None
        self._visible_layers: Set[int] = (
            set(int(x) for x in visible_layers) if visible_layers is not None else set()
        )
        self.show_vias = bool(show_vias)
        self.show_labels = bool(show_labels)
        self.show_heatsink = bool(show_heatsink)
        self.mode = mode if mode in VALID_INTERACTION_MODES else "select_pads"
        self.net_filter = str(net_filter or "")
        self.search_text = str(search_text or "")
        self.selected_pad_keys: List[str] = []
        if selected_pad_keys:
            self.set_selected_pads(selected_pad_keys)
        self.hovered_pad_key: Optional[str] = hovered_pad_key
        self.highlight_net = str(highlight_net or "")
        self.selected_heatsink_idx: Optional[int] = selected_heatsink_idx
        self.heatsink_poly_draft: List[Tuple[float, float]] = [
            (float(p[0]), float(p[1])) for p in (heatsink_poly_draft or ())
        ]

    @property
    def visible_layers(self) -> Set[int]:
        """Set of visible 0-based copper layer indices."""
        return self._visible_layers

    @visible_layers.setter
    def visible_layers(self, value: Iterable[int]) -> None:
        self._all_layers_implicit = False
        self._visible_layers = {int(x) for x in value}

    @classmethod
    def from_view_model(cls, view_model: BoardViewModel) -> "BoardSelectionState":
        """Create a default selection state with all layers of ``view_model`` visible."""
        return cls(visible_layers={layer.index for layer in view_model.layers})

    def sync_with_view_model(self, view_model: BoardViewModel) -> None:
        """Reset visible layers to ``view_model`` and prune stale selections."""
        self.visible_layers = {layer.index for layer in view_model.layers}
        valid_keys = {p.pad_key for p in view_model.pads}
        self.selected_pad_keys = [k for k in self.selected_pad_keys if k in valid_keys]
        if self.hovered_pad_key not in valid_keys:
            self.hovered_pad_key = None
        if self.net_filter and self.net_filter != "(no net)" and self.net_filter not in view_model.nets:
            self.net_filter = ""
        if self.selected_heatsink_idx is not None:
            if not (0 <= self.selected_heatsink_idx < len(view_model.heatsink_regions)):
                self.selected_heatsink_idx = None

    def set_mode(self, mode: str) -> None:
        """Set canvas interaction mode (``'select_pads'``, ``'draw_heatsink'``, or ``'draw_heatsink_poly'``)."""
        if mode not in VALID_INTERACTION_MODES:
            raise ValueError(
                f"Invalid mode {mode!r}; expected one of {VALID_INTERACTION_MODES}."
            )
        if self.mode == "draw_heatsink_poly" and mode != "draw_heatsink_poly":
            self.clear_heatsink_poly_draft()
        self.mode = mode

    def add_heatsink_poly_point(self, x_mm: float, y_mm: float) -> List[Tuple[float, float]]:
        """Append a finite ``(x_mm, y_mm)`` vertex to ``heatsink_poly_draft``."""
        fx = float(x_mm)
        fy = float(y_mm)
        if not (math.isfinite(fx) and math.isfinite(fy)):
            return list(self.heatsink_poly_draft)
        if self.heatsink_poly_draft:
            lx, ly = self.heatsink_poly_draft[-1]
            if abs(fx - lx) <= 1e-12 and abs(fy - ly) <= 1e-12:
                return list(self.heatsink_poly_draft)
        self.heatsink_poly_draft.append((fx, fy))
        return list(self.heatsink_poly_draft)

    def undo_heatsink_poly_point(self) -> Optional[Tuple[float, float]]:
        """Remove and return the most recently added draft polygon point, or ``None``."""
        if not self.heatsink_poly_draft:
            return None
        return self.heatsink_poly_draft.pop()

    def clear_heatsink_poly_draft(self) -> None:
        """Discard all in-progress polygon heatsink draft vertices."""
        self.heatsink_poly_draft.clear()

    def is_near_heatsink_poly_start(
        self,
        x_mm: float,
        y_mm: float,
        viewport: Optional[BoardViewport] = None,
        snap_px: float = 10.0,
    ) -> bool:
        """Return ``True`` if ``(x_mm, y_mm)`` is within ``snap_px`` of the first draft vertex.

        Requires at least 3 draft vertices so snapping can close a valid polygon.
        """
        if len(self.heatsink_poly_draft) < 3:
            return False
        fx = float(x_mm)
        fy = float(y_mm)
        if not (math.isfinite(fx) and math.isfinite(fy)):
            return False
        tol_px = max(0.0, float(snap_px))
        x0, y0 = self.heatsink_poly_draft[0]
        if viewport is not None:
            sx0, sy0 = viewport.world_to_screen(x0, y0)
            px, py = viewport.world_to_screen(fx, fy)
            return math.hypot(px - sx0, py - sy0) <= tol_px
        # Fallback world-space snap matching BoardViewport's default 10 px/mm scale
        return math.hypot(fx - x0, fy - y0) <= tol_px / 10.0

    def finish_heatsink_poly(self, min_area_mm2: float = 0.05) -> Optional[Dict[str, Any]]:
        """Finalize ``heatsink_poly_draft`` into a normalized polygon dict and clear the draft.

        Returns ``None`` if fewer than 3 distinct vertices exist or if the
        unsigned shoelace area is below ``min_area_mm2``.
        """
        raw_pts = list(self.heatsink_poly_draft)
        self.heatsink_poly_draft.clear()
        pts = _collapse_poly_points(raw_pts)
        if pts is None or len(pts) < 3:
            return None
        if _polygon_area_mm2(pts) < max(1e-12, float(min_area_mm2)):
            return None
        return {"kind": "polygon", "points_mm": pts}

    def is_layer_visible(self, layer_idx: int) -> bool:
        """Return ``True`` if copper layer index ``layer_idx`` is visible."""
        if self._all_layers_implicit and not self._visible_layers:
            return True
        return int(layer_idx) in self._visible_layers

    def _pad_visible_layer_indices(self, pad: PadHitItem) -> List[int]:
        """Return visible copper layer indices occupied by ``pad``."""
        if self._all_layers_implicit and not self._visible_layers:
            return list(pad.layer_indices)
        return [idx for idx in pad.layer_indices if idx in self._visible_layers]

    def _matches_net_filter(self, pad: PadHitItem) -> bool:
        """Return ``True`` if ``pad`` matches ``self.net_filter``."""
        if not self.net_filter:
            return True
        pad_net = pad.net_name or "(no net)"
        return pad_net == self.net_filter

    def effective_highlight_net(self, view_model: BoardViewModel) -> str:
        """Return the active net name to highlight (explicit, hovered, or single-selected)."""
        if self.highlight_net:
            return self.highlight_net
        if self.hovered_pad_key:
            pad = view_model.find_pad_by_key(self.hovered_pad_key)
            if pad is not None and pad.net_name:
                return pad.net_name
        if len(self.selected_pad_keys) == 1:
            pad = view_model.find_pad_by_key(self.selected_pad_keys[0])
            if pad is not None and pad.net_name:
                return pad.net_name
        return ""

    def hit_test_pad(
        self,
        view_model: BoardViewModel,
        x_mm: float,
        y_mm: float,
        tolerance_mm: float = 0.25,
        *,
        viewport: Optional[BoardViewport] = None,
        min_screen_px: float = 6.0,
    ) -> Optional[PadHitItem]:
        """Return the highest-priority visible pad hit at ``(x_mm, y_mm)``.

        Performs exact rotated-shape and polygon hit-testing with an optional
        screen-space minimum click tolerance when zoomed out. On overlapping
        pads, strictly interior hits beat tolerance-halo hits, and ties prefer
        the smallest pad, then top-most visible copper layer, then closest
        pad center.

        Parameters
        ----------
        view_model : BoardViewModel
            Board view model containing pads.
        x_mm, y_mm : float
            Cursor position in KiCad Y-down millimeters.
        tolerance_mm : float, optional
            Base world-space hit tolerance in mm (default ``0.25``).
        viewport : BoardViewport, optional
            Active viewport used to enforce a minimum ``min_screen_px`` click
            radius when zoomed far out.
        min_screen_px : float, optional
            Minimum clickable screen-space tolerance in pixels when
            ``viewport`` is provided (default ``6.0``).

        Returns
        -------
        PadHitItem or None
            Best matching pad or ``None`` if nothing was hit.
        """
        eff_tol = max(0.0, float(tolerance_mm))
        if viewport is not None and viewport.scale_px_per_mm > 0.0 and min_screen_px > 0.0:
            eff_tol = max(eff_tol, float(min_screen_px) / viewport.scale_px_per_mm)

        best_key: Optional[Tuple[Any, ...]] = None
        best_pad: Optional[PadHitItem] = None

        q_tol = eff_tol + 1e-9
        candidates = view_model.query_pads_in_bounds(
            x_mm - q_tol, y_mm - q_tol, x_mm + q_tol, y_mm + q_tol
        )
        for pad in candidates:
            if not self._matches_net_filter(pad):
                continue
            vis_layers = self._pad_visible_layer_indices(pad)
            if not vis_layers:
                continue

            bx0, by0, bx1, by1 = pad.bbox_mm
            if (
                x_mm < bx0 - eff_tol
                or x_mm > bx1 + eff_tol
                or y_mm < by0 - eff_tol
                or y_mm > by1 + eff_tol
            ):
                continue

            dist = pad.distance_to_point(x_mm, y_mm)
            if dist > eff_tol + 1e-9:
                continue

            is_halo = 0 if dist <= 1e-9 else 1
            top_layer = min(vis_layers)
            center_dist_sq = (x_mm - pad.x_mm) ** 2 + (y_mm - pad.y_mm) ** 2
            rank = (
                is_halo,
                round(dist, 6) if is_halo else 0.0,
                round(pad.area_mm2, 4),
                top_layer,
                center_dist_sq,
                pad.pad_key,
            )
            if best_key is None or rank < best_key:
                best_key = rank
                best_pad = pad

        return best_pad

    def box_select_pads(
        self,
        view_model: BoardViewModel,
        x0_mm: float,
        y0_mm: float,
        x1_mm: float,
        y1_mm: float,
        *,
        additive: bool = False,
    ) -> List[PadHitItem]:
        """Select all visible, filter-matching pads intersecting a drag rectangle.

        Parameters
        ----------
        view_model : BoardViewModel
            Board view model containing pads.
        x0_mm, y0_mm, x1_mm, y1_mm : float
            Drag rectangle corners in KiCad Y-down millimeters.
        additive : bool, optional
            When ``True``, append newly matched pads to the existing selection
            instead of replacing it.

        Returns
        -------
        list of PadHitItem
            Matched pads inside or intersecting the drag rectangle.
        """
        rx0, rx1 = (min(float(x0_mm), float(x1_mm)), max(float(x0_mm), float(x1_mm)))
        ry0, ry1 = (min(float(y0_mm), float(y1_mm)), max(float(y0_mm), float(y1_mm)))

        matched: List[PadHitItem] = []
        candidates = view_model.query_pads_in_bounds(rx0, ry0, rx1, ry1)
        for pad in candidates:
            if not self._matches_net_filter(pad):
                continue
            if not self._pad_visible_layer_indices(pad):
                continue
            if pad.intersects_rect(rx0, ry0, rx1, ry1):
                matched.append(pad)

        new_keys = [p.pad_key for p in matched]
        if additive:
            seen = set(self.selected_pad_keys)
            for key in new_keys:
                if key not in seen:
                    self.selected_pad_keys.append(key)
                    seen.add(key)
        else:
            self.set_selected_pads(new_keys)
        return matched

    def toggle_pad(self, pad_key: str, additive: bool = False) -> List[str]:
        """Select or toggle ``pad_key`` in ``selected_pad_keys``.

        Parameters
        ----------
        pad_key : str
            Pad key to select or toggle.
        additive : bool, optional
            When ``False`` (normal click), replace selection with ``[pad_key]``.
            When ``True`` (Shift/Ctrl click), toggle ``pad_key`` in or out while
            preserving insertion order.

        Returns
        -------
        list of str
            Updated ``selected_pad_keys``.
        """
        key = str(pad_key or "")
        if not key:
            if not additive:
                self.selected_pad_keys = []
            return list(self.selected_pad_keys)

        if not additive:
            self.selected_pad_keys = [key]
            return list(self.selected_pad_keys)

        if key in self.selected_pad_keys:
            self.selected_pad_keys = [k for k in self.selected_pad_keys if k != key]
        else:
            self.selected_pad_keys.append(key)
        return list(self.selected_pad_keys)

    def set_selected_pads(self, pad_keys: Sequence[str]) -> List[str]:
        """Replace ``selected_pad_keys`` with deduplicated keys preserving order."""
        seen: Set[str] = set()
        ordered: List[str] = []
        for raw in (pad_keys or ()):
            key = str(raw or "")
            if key and key not in seen:
                seen.add(key)
                ordered.append(key)
        self.selected_pad_keys = ordered
        return list(self.selected_pad_keys)

    def clear_selection(self) -> None:
        """Clear pad and heatsink selections."""
        self.selected_pad_keys = []
        self.selected_heatsink_idx = None

    def get_selected_pads(self, view_model: BoardViewModel) -> List[PadHitItem]:
        """Return selected ``PadHitItem`` objects in selection insertion order."""
        items: List[PadHitItem] = []
        for key in self.selected_pad_keys:
            pad = view_model.find_pad_by_key(key)
            if pad is not None:
                items.append(pad)
        return items

    def get_selected_descriptors(self, view_model: BoardViewModel) -> List[Dict[str, Any]]:
        """Return deep-copied upstream-compatible pad descriptors for selected pads."""
        return [copy.deepcopy(p.descriptor) for p in self.get_selected_pads(view_model)]

    def filter_pads(self, view_model: BoardViewModel) -> List[PadHitItem]:
        """Filter pads by ``net_filter`` and ``search_text``, sorted like ``PadPickerDialog``."""
        query = self.search_text.strip().lower()
        filtered: List[PadHitItem] = []
        for pad in view_model.pads:
            if not self._matches_net_filter(pad):
                continue
            if query:
                pad_net = pad.net_name or "(no net)"
                haystack = (
                    f"{pad.name} {pad.descriptor.get('name', '')} "
                    f"{pad_net} {' '.join(pad.layer_names)}"
                ).lower()
                if query not in haystack:
                    continue
            filtered.append(pad)
        filtered.sort(key=lambda p: (p.net_name, p.name, p.pad_key))
        return filtered

    def hit_test_heatsink(
        self,
        view_model: BoardViewModel,
        x_mm: float,
        y_mm: float,
        tolerance_mm: float = 0.0,
    ) -> Optional[int]:
        """Return the index of the custom heatsink region under ``(x_mm, y_mm)``.

        Supports both rectangle regions and exact point-in-polygon hit-testing
        for polygon regions. On overlapping heatsink regions, prefers the
        smallest-area region (and the most recently added one on equal area).
        """
        tol = max(0.0, float(tolerance_mm))
        best_rank: Optional[Tuple[float, int]] = None
        best_idx: Optional[int] = None
        for idx, reg in enumerate(view_model.heatsink_regions):
            if reg.get("kind") == "polygon" or "points_mm" in reg or "points" in reg:
                outline = heatsink_region_outline_mm(reg)
                if len(outline) < 3:
                    continue
                bx0, by0, bx1, by1 = _bbox_from_points(outline)
                if (
                    x_mm < bx0 - tol
                    or x_mm > bx1 + tol
                    or y_mm < by0 - tol
                    or y_mm > by1 + tol
                ):
                    continue
                hit = _point_in_polygon(x_mm, y_mm, outline) or (
                    _point_to_polygon_edge_dist(x_mm, y_mm, outline) <= tol + 1e-9
                )
                if hit:
                    area = _polygon_area_mm2(outline)
                    rank = (round(area, 6), -idx)
                    if best_rank is None or rank < best_rank:
                        best_rank = rank
                        best_idx = idx
            else:
                x0 = float(reg["x_mm"])
                y0 = float(reg["y_mm"])
                w = float(reg["width_mm"])
                h = float(reg["height_mm"])
                if (x0 - tol) <= x_mm <= (x0 + w + tol) and (y0 - tol) <= y_mm <= (y0 + h + tol):
                    rank = (round(w * h, 6), -idx)
                    if best_rank is None or rank < best_rank:
                        best_rank = rank
                        best_idx = idx
        return best_idx

    @staticmethod
    def normalize_drag_rect(
        x0_mm: float,
        y0_mm: float,
        x1_mm: float,
        y1_mm: float,
        min_size_mm: float = 0.2,
    ) -> Optional[Dict[str, float]]:
        """Normalize drag coordinates into ``{x_mm, y_mm, width_mm, height_mm}``."""
        return normalize_drag_rect(x0_mm, y0_mm, x1_mm, y1_mm, min_size_mm=min_size_mm)


__all__ = [
    "ArcRenderItem",
    "ZoneRenderItem",
    "LayerRenderData",
    "ViaRenderItem",
    "Eco1RegionItem",
    "ComponentLabelItem",
    "PadHitItem",
    "BoardViewModel",
    "BoardViewport",
    "BoardSelectionState",
    "VALID_INTERACTION_MODES",
    "default_layer_color",
    "decimate_screen_points",
    "project_and_decimate_points",
    "normalize_drag_rect",
    "heatsink_region_bbox_mm",
    "heatsink_region_outline_mm",
]
