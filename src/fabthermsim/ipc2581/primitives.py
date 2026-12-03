"""Units, transforms, dictionary lookups, and primitive geometry helpers for IPC-2581."""

from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .models import BoundingBox, Point2D, Polygon2D, PrimitiveShape, Transform2D

_UNIT_SCALE_TO_MM: Dict[str, float] = {
    "MILLIMETER": 1.0,
    "MILLIMETERS": 1.0,
    "MM": 1.0,
    "INCH": 25.4,
    "INCHES": 25.4,
    "IN": 25.4,
    "MICRON": 0.001,
    "MICRONS": 0.001,
    "MICROMETER": 0.001,
    "MICROMETERS": 0.001,
    "UM": 0.001,
    "MIL": 0.0254,
    "MILS": 0.0254,
    "THOU": 0.0254,
}


def strip_ns(tag: str) -> str:
    """Return the local XML tag name with any namespace URI stripped."""
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def unit_scale_to_mm(units: Optional[str], default: float = 1.0) -> float:
    """Return multiplier converting ``units`` to millimeters.

    Parameters
    ----------
    units : str or None
        IPC-2581 unit string (e.g., ``"MILLIMETER"``, ``"INCH"``, ``"MICRON"``).
    default : float, optional
        Fallback scale when ``units`` is ``None`` or empty.

    Returns
    -------
    float
        Scale factor to multiply raw numbers by to obtain millimeters.

    Raises
    ------
    ValueError
        If ``units`` is non-empty and unrecognized.
    """
    if not units or not str(units).strip():
        return default
    key = str(units).strip().upper()
    if key in _UNIT_SCALE_TO_MM:
        return _UNIT_SCALE_TO_MM[key]
    raise ValueError(f"Unsupported IPC-2581 unit specification: {units!r}")


def parse_float(value: Optional[str], default: float = 0.0) -> float:
    """Parse an optional numeric XML attribute safely."""
    if value is None or value == "":
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def parse_bool(value: Optional[str], default: bool = False) -> bool:
    """Parse an XML boolean attribute (``true``/``false``/``1``/``0``)."""
    if value is None or value == "":
        return default
    norm = str(value).strip().lower()
    if norm in {"true", "1", "yes"}:
        return True
    if norm in {"false", "0", "no"}:
        return False
    return default


def parse_location(elem: Optional[ET.Element], scale_to_mm: float = 1.0) -> Point2D:
    """Parse a ``<Location x="..." y="..."/>`` element into a ``Point2D`` in mm."""
    if elem is None:
        return Point2D(0.0, 0.0)
    return Point2D(
        parse_float(elem.attrib.get("x"), 0.0) * scale_to_mm,
        parse_float(elem.attrib.get("y"), 0.0) * scale_to_mm,
    )


def parse_xform(elem: Optional[ET.Element], scale_to_mm: float = 1.0) -> Transform2D:
    """Parse an IPC-2581 ``<Xform>`` element into a ``Transform2D``."""
    if elem is None:
        return Transform2D()
    x_off = parse_float(elem.attrib.get("xOffset"), 0.0) * scale_to_mm
    y_off = parse_float(elem.attrib.get("yOffset"), 0.0) * scale_to_mm
    rot = parse_float(elem.attrib.get("rotation"), 0.0)
    mirror = parse_bool(elem.attrib.get("mirror"), False)
    scale = parse_float(elem.attrib.get("scale"), 1.0)
    if scale == 0.0:
        scale = 1.0
    return Transform2D(
        x_offset_mm=x_off,
        y_offset_mm=y_off,
        rotation_deg=rot,
        mirror=mirror,
        scale=scale,
    )


def compose_xforms(outer: Transform2D, inner: Transform2D) -> Transform2D:
    """Compose two ``Transform2D`` objects approximately for flat pad/feature frames."""
    if outer.is_identity:
        return inner
    if inner.is_identity:
        return outer
    tx, ty = apply_xform_to_point(
        Point2D(inner.x_offset_mm, inner.y_offset_mm),
        outer,
    ).x_mm, apply_xform_to_point(
        Point2D(inner.x_offset_mm, inner.y_offset_mm),
        outer,
    ).y_mm
    rot = outer.rotation_deg + (-inner.rotation_deg if outer.mirror else inner.rotation_deg)
    return Transform2D(
        x_offset_mm=tx,
        y_offset_mm=ty,
        rotation_deg=rot % 360.0,
        mirror=(outer.mirror ^ inner.mirror),
        scale=outer.scale * inner.scale,
    )


def apply_xform_to_point(
    pt: Point2D,
    xform: Transform2D,
    origin: Optional[Point2D] = None,
) -> Point2D:
    """Apply scale, mirror-X, CCW rotation, translation, and optional origin."""
    x = pt.x_mm * xform.scale
    y = pt.y_mm * xform.scale
    if xform.mirror:
        x = -x
    if xform.rotation_deg != 0.0:
        rad = math.radians(xform.rotation_deg)
        c = math.cos(rad)
        s = math.sin(rad)
        x, y = x * c - y * s, x * s + y * c
    x += xform.x_offset_mm
    y += xform.y_offset_mm
    if origin is not None:
        x += origin.x_mm
        y += origin.y_mm
    return Point2D(x, y)


def apply_xform_to_points(
    points: Sequence[Point2D],
    xform: Transform2D,
    origin: Optional[Point2D] = None,
) -> Tuple[Point2D, ...]:
    """Transform a sequence of points using ``xform`` and ``origin``."""
    if xform.is_identity and (origin is None or (origin.x_mm == 0.0 and origin.y_mm == 0.0)):
        return tuple(points)
    return tuple(apply_xform_to_point(p, xform, origin) for p in points)


def apply_xform_to_polygon(
    poly: Polygon2D,
    xform: Transform2D,
    origin: Optional[Point2D] = None,
) -> Polygon2D:
    """Transform an outer polygon ring and all its cutout rings."""
    if xform.is_identity and (origin is None or (origin.x_mm == 0.0 and origin.y_mm == 0.0)):
        return poly
    outer = apply_xform_to_points(poly.points, xform, origin)
    cutouts = tuple(apply_xform_to_points(hole, xform, origin) for hole in poly.cutouts)
    return Polygon2D(points=outer, cutouts=cutouts)


def compute_arc_midpoint(
    start: Point2D,
    end: Point2D,
    center: Point2D,
    clockwise: bool,
) -> Point2D:
    """Compute the exact geometric midpoint along a circular arc in Y-up space.

    Parameters
    ----------
    start : Point2D
        Arc start point in mm.
    end : Point2D
        Arc end point in mm.
    center : Point2D
        Arc center in mm.
    clockwise : bool
        Sweep direction (True for clockwise, False for counter-clockwise in Y-up).

    Returns
    -------
    Point2D
        Midpoint along the arc in mm.
    """
    r1 = math.hypot(start.x_mm - center.x_mm, start.y_mm - center.y_mm)
    r2 = math.hypot(end.x_mm - center.x_mm, end.y_mm - center.y_mm)
    radius = 0.5 * (r1 + r2) if (r1 > 0.0 and r2 > 0.0) else max(r1, r2)
    if radius <= 1e-12:
        return Point2D(0.5 * (start.x_mm + end.x_mm), 0.5 * (start.y_mm + end.y_mm))

    a1 = math.atan2(start.y_mm - center.y_mm, start.x_mm - center.x_mm)
    a2 = math.atan2(end.y_mm - center.y_mm, end.x_mm - center.x_mm)
    tau = 2.0 * math.pi

    if clockwise:
        span = (a1 - a2) % tau
        if span <= 1e-12:
            span = tau
        a_mid = a1 - 0.5 * span
    else:
        span = (a2 - a1) % tau
        if span <= 1e-12:
            span = tau
        a_mid = a1 + 0.5 * span

    return Point2D(
        center.x_mm + radius * math.cos(a_mid),
        center.y_mm + radius * math.sin(a_mid),
    )


def discretize_arc_points(
    start: Point2D,
    end: Point2D,
    center: Point2D,
    clockwise: bool,
    *,
    include_start: bool = False,
    max_step_deg: float = 5.0,
) -> List[Point2D]:
    """Discretize a circular arc into polyline points ending at ``end``.

    Parameters
    ----------
    start : Point2D
        Start point of the arc in mm.
    end : Point2D
        End point of the arc in mm.
    center : Point2D
        Circle center in mm.
    clockwise : bool
        True for clockwise sweep in Y-up coordinates.
    include_start : bool, optional
        Whether to prepend ``start`` in the returned point list.
    max_step_deg : float, optional
        Maximum angular step per segment in degrees.

    Returns
    -------
    list of Point2D
        Sampled points along the arc ending at ``end``.
    """
    r1 = math.hypot(start.x_mm - center.x_mm, start.y_mm - center.y_mm)
    r2 = math.hypot(end.x_mm - center.x_mm, end.y_mm - center.y_mm)
    radius = 0.5 * (r1 + r2) if (r1 > 0.0 and r2 > 0.0) else max(r1, r2)
    if radius <= 1e-12:
        return [start, end] if include_start else [end]

    a1 = math.atan2(start.y_mm - center.y_mm, start.x_mm - center.x_mm)
    a2 = math.atan2(end.y_mm - center.y_mm, end.x_mm - center.x_mm)
    tau = 2.0 * math.pi

    if clockwise:
        span = (a1 - a2) % tau
        if span <= 1e-12 and math.hypot(end.x_mm - start.x_mm, end.y_mm - start.y_mm) <= 1e-9:
            span = tau
        signed_span = -span
    else:
        span = (a2 - a1) % tau
        if span <= 1e-12 and math.hypot(end.x_mm - start.x_mm, end.y_mm - start.y_mm) <= 1e-9:
            span = tau
        signed_span = span

    steps = max(2, int(math.ceil(abs(math.degrees(signed_span)) / max(1.0, max_step_deg))))
    steps = min(steps, 180)
    pts: List[Point2D] = []
    if include_start:
        pts.append(start)
    for i in range(1, steps):
        ang = a1 + signed_span * (i / steps)
        pts.append(Point2D(center.x_mm + radius * math.cos(ang), center.y_mm + radius * math.sin(ang)))
    pts.append(end)
    return pts


def _dedupe_ring(pts: List[Point2D], close: bool = True) -> Tuple[Point2D, ...]:
    """Remove consecutive duplicate points and redundant closing point if requested."""
    if not pts:
        return ()
    cleaned: List[Point2D] = [pts[0]]
    for pt in pts[1:]:
        prev = cleaned[-1]
        if abs(pt.x_mm - prev.x_mm) > 1e-12 or abs(pt.y_mm - prev.y_mm) > 1e-12:
            cleaned.append(pt)
    if close and len(cleaned) > 1:
        first, last = cleaned[0], cleaned[-1]
        if abs(first.x_mm - last.x_mm) <= 1e-12 and abs(first.y_mm - last.y_mm) <= 1e-12:
            cleaned.pop()
    return tuple(cleaned)


def parse_poly_steps(elem: ET.Element, scale_to_mm: float = 1.0, close: bool = True) -> Tuple[Point2D, ...]:
    """Parse ``<PolyBegin>``, ``<PolyStepSegment>``, and ``<PolyStepCurve>`` children."""
    pts: List[Point2D] = []
    for child in elem:
        tag = strip_ns(child.tag)
        if tag in ("PolyBegin", "PolyStepSegment"):
            x = parse_float(child.attrib.get("x"), 0.0) * scale_to_mm
            y = parse_float(child.attrib.get("y"), 0.0) * scale_to_mm
            pts.append(Point2D(x, y))
        elif tag == "PolyStepCurve":
            end_pt = Point2D(
                parse_float(child.attrib.get("x"), 0.0) * scale_to_mm,
                parse_float(child.attrib.get("y"), 0.0) * scale_to_mm,
            )
            center_pt = Point2D(
                parse_float(child.attrib.get("centerX"), 0.0) * scale_to_mm,
                parse_float(child.attrib.get("centerY"), 0.0) * scale_to_mm,
            )
            cw = parse_bool(child.attrib.get("clockwise"), False)
            if pts:
                pts.extend(discretize_arc_points(pts[-1], end_pt, center_pt, cw, include_start=False))
            else:
                pts.append(end_pt)
    return _dedupe_ring(pts, close=close)


def parse_polygon_element(elem: ET.Element, scale_to_mm: float = 1.0) -> Optional[Polygon2D]:
    """Parse an IPC-2581 ``<Polygon>`` element into a ``Polygon2D``."""
    ring = parse_poly_steps(elem, scale_to_mm=scale_to_mm, close=True)
    if len(ring) < 3:
        return None
    return Polygon2D(points=ring)


def parse_contour_element(elem: ET.Element, scale_to_mm: float = 1.0) -> Optional[Polygon2D]:
    """Parse an IPC-2581 ``<Contour>`` element (outer ``<Polygon>`` + ``<Cutout>`` holes)."""
    outer: Tuple[Point2D, ...] = ()
    cutouts: List[Tuple[Point2D, ...]] = []
    for child in elem:
        tag = strip_ns(child.tag)
        if tag == "Polygon":
            ring = parse_poly_steps(child, scale_to_mm=scale_to_mm, close=True)
            if len(ring) >= 3 and not outer:
                outer = ring
        elif tag == "Cutout":
            hole = parse_poly_steps(child, scale_to_mm=scale_to_mm, close=True)
            if len(hole) >= 3:
                cutouts.append(hole)
    if not outer:
        return None
    return Polygon2D(points=outer, cutouts=tuple(cutouts))


def _extract_corner_flags(attrib: Dict[str, str]) -> Tuple[bool, bool, bool, bool]:
    """Parse ``upperLeft``, ``upperRight``, ``lowerLeft``, ``lowerRight`` flags."""
    keys = ("upperLeft", "upperRight", "lowerLeft", "lowerRight")
    if any(k in attrib for k in keys):
        return (
            parse_bool(attrib.get("upperLeft"), False),
            parse_bool(attrib.get("upperRight"), False),
            parse_bool(attrib.get("lowerLeft"), False),
            parse_bool(attrib.get("lowerRight"), False),
        )
    return (True, True, True, True)


def _extract_line_and_fill(
    elem: ET.Element,
    scale_to_mm: float,
    line_desc_dict: Dict[str, float],
    fill_desc_dict: Dict[str, bool],
) -> Tuple[float, bool]:
    """Extract stroke width (mm) and filled flag from ``LineDesc``/``FillDesc`` children."""
    line_width = 0.0
    filled = True
    for child in elem:
        tag = strip_ns(child.tag)
        if tag == "LineDesc":
            line_width = parse_float(child.attrib.get("lineWidth"), 0.0) * scale_to_mm
        elif tag == "LineDescRef":
            ref_id = child.attrib.get("id", "")
            if ref_id in line_desc_dict:
                line_width = line_desc_dict[ref_id]
        elif tag == "FillDesc":
            prop = str(child.attrib.get("fillProperty", "FILL")).strip().upper()
            filled = prop != "HOLLOW"
        elif tag == "FillDescRef":
            ref_id = child.attrib.get("id", "")
            if ref_id in fill_desc_dict:
                filled = fill_desc_dict[ref_id]
    return line_width, filled


def _regular_polygon_points(radius_x: float, radius_y: float, sides: int, phase_deg: float = 0.0) -> Tuple[Point2D, ...]:
    """Generate vertices of a regular/scaled polygon centered at origin."""
    pts: List[Point2D] = []
    for i in range(sides):
        ang = math.radians(phase_deg + (360.0 * i) / sides)
        pts.append(Point2D(radius_x * math.cos(ang), radius_y * math.sin(ang)))
    return tuple(pts)


def _octagon_points(width: float, height: float, chamfer: float) -> Tuple[Point2D, ...]:
    """Generate octagon vertices centered at origin."""
    hw = 0.5 * width
    hh = 0.5 * height
    if chamfer <= 0.0:
        c = min(hw, hh) * (1.0 - math.tan(math.pi / 8.0))
        c = max(c, 0.2928932188 * min(width, height))
    else:
        c = min(chamfer, hw, hh)
    cx = max(0.0, hw - c)
    cy = max(0.0, hh - c)
    return _dedupe_ring([
        Point2D(-cx, hh),
        Point2D(cx, hh),
        Point2D(hw, cy),
        Point2D(hw, -cy),
        Point2D(cx, -hh),
        Point2D(-cx, -hh),
        Point2D(-hw, -cy),
        Point2D(-hw, cy),
    ])


def _rect_points(width: float, height: float, center: Point2D = Point2D(0.0, 0.0)) -> Tuple[Point2D, ...]:
    """Generate axis-aligned rectangle vertices."""
    hw = 0.5 * width
    hh = 0.5 * height
    return (
        Point2D(center.x_mm - hw, center.y_mm - hh),
        Point2D(center.x_mm + hw, center.y_mm - hh),
        Point2D(center.x_mm + hw, center.y_mm + hh),
        Point2D(center.x_mm - hw, center.y_mm + hh),
    )


def _circle_points(diameter: float, center: Point2D = Point2D(0.0, 0.0), segments: int = 36) -> Tuple[Point2D, ...]:
    """Generate circular polygon approximation."""
    r = 0.5 * diameter
    return tuple(
        Point2D(
            center.x_mm + r * math.cos(2.0 * math.pi * i / segments),
            center.y_mm + r * math.sin(2.0 * math.pi * i / segments),
        )
        for i in range(segments)
    )


def parse_primitive_element(
    elem: ET.Element,
    scale_to_mm: float = 1.0,
    line_desc_dict: Optional[Dict[str, float]] = None,
    fill_desc_dict: Optional[Dict[str, bool]] = None,
    standard_dict: Optional[Dict[str, PrimitiveShape]] = None,
    user_dict: Optional[Dict[str, PrimitiveShape]] = None,
    raw_id: str = "",
) -> Optional[PrimitiveShape]:
    """Parse an IPC-2581 standard or user primitive XML element into ``PrimitiveShape``."""
    line_desc_dict = line_desc_dict or {}
    fill_desc_dict = fill_desc_dict or {}
    standard_dict = standard_dict or {}
    user_dict = user_dict or {}

    tag = strip_ns(elem.tag)
    lw, filled = _extract_line_and_fill(elem, scale_to_mm, line_desc_dict, fill_desc_dict)

    if tag == "StandardPrimitiveRef":
        ref_id = elem.attrib.get("id", "")
        if ref_id in standard_dict:
            return standard_dict[ref_id]
        return PrimitiveShape(kind="REF_STANDARD", raw_id=ref_id)

    if tag == "UserPrimitiveRef":
        ref_id = elem.attrib.get("id", "")
        if ref_id in user_dict:
            return user_dict[ref_id]
        return PrimitiveShape(kind="REF_USER", raw_id=ref_id)

    if tag == "Circle":
        d = parse_float(elem.attrib.get("diameter"), 0.0) * scale_to_mm
        return PrimitiveShape(
            kind="CIRCLE",
            width_mm=d,
            height_mm=d,
            diameter_mm=d,
            line_width_mm=lw,
            filled=filled,
            raw_id=raw_id,
        )

    if tag == "RectCenter":
        w = parse_float(elem.attrib.get("width"), 0.0) * scale_to_mm
        h = parse_float(elem.attrib.get("height"), 0.0) * scale_to_mm
        return PrimitiveShape(
            kind="RECT_CENTER",
            width_mm=w,
            height_mm=h,
            line_width_mm=lw,
            filled=filled,
            raw_id=raw_id,
        )

    if tag == "RectCorner":
        llx = parse_float(elem.attrib.get("lowerLeftX"), 0.0) * scale_to_mm
        lly = parse_float(elem.attrib.get("lowerLeftY"), 0.0) * scale_to_mm
        urx = parse_float(elem.attrib.get("upperRightX"), 0.0) * scale_to_mm
        ury = parse_float(elem.attrib.get("upperRightY"), 0.0) * scale_to_mm
        w = abs(urx - llx)
        h = abs(ury - lly)
        cx = 0.5 * (llx + urx)
        cy = 0.5 * (lly + ury)
        return PrimitiveShape(
            kind="RECT_CORNER",
            width_mm=w,
            height_mm=h,
            center_offset_mm=Point2D(cx, cy),
            line_width_mm=lw,
            filled=filled,
            raw_id=raw_id,
        )

    if tag == "RectRound":
        w = parse_float(elem.attrib.get("width"), 0.0) * scale_to_mm
        h = parse_float(elem.attrib.get("height"), 0.0) * scale_to_mm
        rad = parse_float(elem.attrib.get("radius"), 0.0) * scale_to_mm
        ul, ur, ll, lr = _extract_corner_flags(elem.attrib)
        any_round = ul or ur or ll or lr
        return PrimitiveShape(
            kind="RECT_ROUND" if (any_round and rad > 0.0) else "RECT_CENTER",
            width_mm=w,
            height_mm=h,
            corner_radius_mm=rad if any_round else 0.0,
            round_upper_left=ul,
            round_upper_right=ur,
            round_lower_left=ll,
            round_lower_right=lr,
            line_width_mm=lw,
            filled=filled,
            raw_id=raw_id,
        )

    if tag == "RectChamfer":
        w = parse_float(elem.attrib.get("width"), 0.0) * scale_to_mm
        h = parse_float(elem.attrib.get("height"), 0.0) * scale_to_mm
        chamfer_mm = parse_float(elem.attrib.get("chamfer"), 0.0) * scale_to_mm
        ul, ur, ll, lr = _extract_corner_flags(elem.attrib)
        pos_mask = (1 if ul else 0) | (2 if ur else 0) | (4 if ll else 0) | (8 if lr else 0)
        min_dim = min(w, h)
        ratio = min(0.5, chamfer_mm / min_dim) if min_dim > 0.0 else 0.0
        return PrimitiveShape(
            kind="RECT_CHAMFER" if (pos_mask and chamfer_mm > 0.0) else "RECT_CENTER",
            width_mm=w,
            height_mm=h,
            chamfer_ratio=ratio,
            chamfer_mm=chamfer_mm,
            chamfer_positions=pos_mask,
            chamfer_upper_left=ul,
            chamfer_upper_right=ur,
            chamfer_lower_left=ll,
            chamfer_lower_right=lr,
            line_width_mm=lw,
            filled=filled,
            raw_id=raw_id,
        )

    if tag == "Oval":
        w = parse_float(elem.attrib.get("width"), 0.0) * scale_to_mm
        h = parse_float(elem.attrib.get("height"), 0.0) * scale_to_mm
        return PrimitiveShape(
            kind="OVAL",
            width_mm=w,
            height_mm=h,
            line_width_mm=lw,
            filled=filled,
            raw_id=raw_id,
        )

    if tag == "Donut":
        od = parse_float(elem.attrib.get("outerDiameter"), 0.0) * scale_to_mm
        id_ = parse_float(elem.attrib.get("innerDiameter"), 0.0) * scale_to_mm
        dshape = str(elem.attrib.get("shape", "ROUND")).strip().upper()
        poly: Optional[Polygon2D] = None
        if dshape == "SQUARE":
            outer = _rect_points(od, od)
            inner = _rect_points(id_, id_) if id_ > 0.0 else ()
            poly = Polygon2D(points=outer, cutouts=(inner,) if inner else ())
        elif dshape == "HEXAGON":
            outer = _regular_polygon_points(0.5 * od, 0.5 * od, 6)
            inner = _regular_polygon_points(0.5 * id_, 0.5 * id_, 6) if id_ > 0.0 else ()
            poly = Polygon2D(points=outer, cutouts=(inner,) if inner else ())
        elif dshape == "OCTAGON":
            outer = _octagon_points(od, od, 0.0)
            inner = _octagon_points(id_, id_, 0.0) if id_ > 0.0 else ()
            poly = Polygon2D(points=outer, cutouts=(inner,) if inner else ())
        else:
            outer = _circle_points(od)
            inner = _circle_points(id_) if id_ > 0.0 else ()
            poly = Polygon2D(points=outer, cutouts=(inner,) if inner else ())
        return PrimitiveShape(
            kind="DONUT",
            width_mm=od,
            height_mm=od,
            diameter_mm=od,
            inner_diameter_mm=id_,
            polygon=poly,
            line_width_mm=lw,
            filled=filled,
            raw_id=raw_id,
        )

    if tag == "Diamond":
        w = parse_float(elem.attrib.get("width"), 0.0) * scale_to_mm
        h = parse_float(elem.attrib.get("height"), 0.0) * scale_to_mm
        pts = (
            Point2D(0.0, 0.5 * h),
            Point2D(0.5 * w, 0.0),
            Point2D(0.0, -0.5 * h),
            Point2D(-0.5 * w, 0.0),
        )
        return PrimitiveShape(
            kind="DIAMOND",
            width_mm=w,
            height_mm=h,
            polygon=Polygon2D(points=pts),
            line_width_mm=lw,
            filled=filled,
            raw_id=raw_id,
        )

    if tag == "Octagon":
        w = parse_float(elem.attrib.get("width"), 0.0) * scale_to_mm
        h = parse_float(elem.attrib.get("height"), 0.0) * scale_to_mm
        ch = parse_float(elem.attrib.get("chamfer"), 0.0) * scale_to_mm
        pts = _octagon_points(w, h, ch)
        return PrimitiveShape(
            kind="OCTAGON",
            width_mm=w,
            height_mm=h,
            chamfer_mm=ch,
            polygon=Polygon2D(points=pts),
            line_width_mm=lw,
            filled=filled,
            raw_id=raw_id,
        )

    if tag == "Thermal":
        od = parse_float(elem.attrib.get("outerDiameter"), 0.0) * scale_to_mm
        id_ = parse_float(elem.attrib.get("innerDiameter"), 0.0) * scale_to_mm
        spoke_cnt = int(parse_float(elem.attrib.get("spokeCount"), 4.0))
        spoke_w = parse_float(elem.attrib.get("spokeWidth"), 0.0) * scale_to_mm
        spoke_ang = parse_float(elem.attrib.get("spokeStartAngle"), 0.0)
        outer = _circle_points(od)
        inner = _circle_points(id_) if id_ > 0.0 else ()
        return PrimitiveShape(
            kind="THERMAL",
            width_mm=od,
            height_mm=od,
            diameter_mm=od,
            inner_diameter_mm=id_,
            spoke_count=spoke_cnt,
            spoke_width_mm=spoke_w,
            spoke_angle_deg=spoke_ang,
            polygon=Polygon2D(points=outer, cutouts=(inner,) if inner else ()),
            line_width_mm=lw,
            filled=filled,
            raw_id=raw_id,
        )

    if tag == "Butterfly":
        diam = parse_float(elem.attrib.get("diameter"), 0.0) * scale_to_mm
        side = parse_float(elem.attrib.get("side"), 0.0) * scale_to_mm
        bshape = str(elem.attrib.get("shape", "ROUND")).strip().upper()
        size = diam if diam > 0.0 else side
        r = 0.5 * size
        if bshape == "SQUARE":
            pts = (
                Point2D(-r, r),
                Point2D(0.0, r),
                Point2D(0.0, -r),
                Point2D(r, -r),
                Point2D(r, 0.0),
                Point2D(-r, 0.0),
            )
        else:
            # Two opposite quadrants (top-left and bottom-right)
            q1 = [Point2D(0.0, 0.0)]
            for i in range(10):
                ang = math.radians(90.0 + 9.0 * i)
                q1.append(Point2D(r * math.cos(ang), r * math.sin(ang)))
            for i in range(10):
                ang = math.radians(270.0 + 9.0 * i)
                q1.append(Point2D(r * math.cos(ang), r * math.sin(ang)))
            pts = _dedupe_ring(q1)
        return PrimitiveShape(
            kind="BUTTERFLY",
            width_mm=size,
            height_mm=size,
            diameter_mm=size,
            polygon=Polygon2D(points=pts),
            line_width_mm=lw,
            filled=filled,
            raw_id=raw_id,
        )

    if tag == "Polygon":
        poly = parse_polygon_element(elem, scale_to_mm=scale_to_mm)
        if poly is None:
            return None
        bb = poly.bbox
        return PrimitiveShape(
            kind="POLYGON",
            width_mm=bb.width_mm if bb else 0.0,
            height_mm=bb.height_mm if bb else 0.0,
            polygon=poly,
            line_width_mm=lw,
            filled=filled,
            raw_id=raw_id,
        )

    if tag == "Contour":
        poly = parse_contour_element(elem, scale_to_mm=scale_to_mm)
        if poly is None:
            return None
        # Check FillDesc/LineDesc inside Contour's outer Polygon child as KiCad puts them there.
        for child in elem:
            if strip_ns(child.tag) == "Polygon":
                sub_lw, sub_filled = _extract_line_and_fill(
                    child, scale_to_mm, line_desc_dict, fill_desc_dict
                )
                if sub_lw > 0.0:
                    lw = sub_lw
                if not sub_filled:
                    filled = False
                break
        bb = poly.bbox
        return PrimitiveShape(
            kind="CONTOUR",
            width_mm=bb.width_mm if bb else 0.0,
            height_mm=bb.height_mm if bb else 0.0,
            polygon=poly,
            line_width_mm=lw,
            filled=filled,
            raw_id=raw_id,
        )

    if tag == "Line":
        sx = parse_float(elem.attrib.get("startX"), 0.0) * scale_to_mm
        sy = parse_float(elem.attrib.get("startY"), 0.0) * scale_to_mm
        ex = parse_float(elem.attrib.get("endX"), 0.0) * scale_to_mm
        ey = parse_float(elem.attrib.get("endY"), 0.0) * scale_to_mm
        return PrimitiveShape(
            kind="LINE",
            start=Point2D(sx, sy),
            end=Point2D(ex, ey),
            line_width_mm=lw,
            filled=True,
            raw_id=raw_id,
        )

    if tag == "Arc":
        sx = parse_float(elem.attrib.get("startX"), 0.0) * scale_to_mm
        sy = parse_float(elem.attrib.get("startY"), 0.0) * scale_to_mm
        ex = parse_float(elem.attrib.get("endX"), 0.0) * scale_to_mm
        ey = parse_float(elem.attrib.get("endY"), 0.0) * scale_to_mm
        cx = parse_float(elem.attrib.get("centerX"), 0.0) * scale_to_mm
        cy = parse_float(elem.attrib.get("centerY"), 0.0) * scale_to_mm
        cw = parse_bool(elem.attrib.get("clockwise"), False)
        return PrimitiveShape(
            kind="ARC",
            start=Point2D(sx, sy),
            end=Point2D(ex, ey),
            center=Point2D(cx, cy),
            clockwise=cw,
            line_width_mm=lw,
            filled=True,
            raw_id=raw_id,
        )

    if tag == "Polyline":
        pts = parse_poly_steps(elem, scale_to_mm=scale_to_mm, close=False)
        if not pts:
            return None
        return PrimitiveShape(
            kind="POLYLINE",
            polyline=pts,
            line_width_mm=lw,
            filled=False,
            raw_id=raw_id,
        )

    if tag == "UserSpecial":
        cur_loc = Point2D(0.0, 0.0)
        cur_xform = Transform2D()
        subs: List[Tuple[Point2D, Transform2D, PrimitiveShape]] = []
        for child in elem:
            ctag = strip_ns(child.tag)
            if ctag == "Location":
                cur_loc = parse_location(child, scale_to_mm)
            elif ctag == "Xform":
                cur_xform = parse_xform(child, scale_to_mm)
            elif ctag in ("LineDesc", "LineDescRef", "FillDesc", "FillDescRef"):
                continue
            else:
                sub = parse_primitive_element(
                    child,
                    scale_to_mm=scale_to_mm,
                    line_desc_dict=line_desc_dict,
                    fill_desc_dict=fill_desc_dict,
                    standard_dict=standard_dict,
                    user_dict=user_dict,
                )
                if sub is not None:
                    subs.append((cur_loc, cur_xform, sub))
        if not subs:
            return None
        if len(subs) == 1 and subs[0][0] == Point2D(0.0, 0.0) and subs[0][1].is_identity:
            single = subs[0][2]
            if raw_id and not single.raw_id:
                return PrimitiveShape(
                    **{**single.__dict__, "raw_id": raw_id}
                )
            return single
        # Compute aggregate bounding box from sub-shapes
        all_bb: Optional[BoundingBox] = None
        for loc, xf, sub in subs:
            bb = primitive_bbox(sub, loc, xf)
            if bb is not None:
                all_bb = bb if all_bb is None else all_bb.union(bb)
        # Prefer first filled contour/polygon if present (KiCad duplicates filled + hollow outline in UPOLY)
        primary_poly: Optional[Polygon2D] = None
        for loc, xf, sub in subs:
            if sub.polygon is not None and sub.filled:
                primary_poly = apply_xform_to_polygon(sub.polygon, xf, loc)
                break
        if primary_poly is None:
            for loc, xf, sub in subs:
                if sub.polygon is not None:
                    primary_poly = apply_xform_to_polygon(sub.polygon, xf, loc)
                    break
        return PrimitiveShape(
            kind="USER_SPECIAL",
            width_mm=all_bb.width_mm if all_bb else 0.0,
            height_mm=all_bb.height_mm if all_bb else 0.0,
            polygon=primary_poly,
            filled=any(s[2].filled for s in subs),
            line_width_mm=max((s[2].line_width_mm for s in subs), default=0.0),
            sub_shapes=tuple(subs),
            raw_id=raw_id,
        )

    return None


def primitive_to_polygon(
    shape: PrimitiveShape,
    center: Point2D = Point2D(0.0, 0.0),
    xform: Transform2D = Transform2D(),
) -> Optional[Polygon2D]:
    """Convert a ``PrimitiveShape`` placed at ``center`` with ``xform`` into a ``Polygon2D``."""
    if shape.polygon is not None:
        return apply_xform_to_polygon(shape.polygon, xform, center)

    if shape.kind == "CIRCLE" and shape.diameter_mm > 0.0:
        pts = _circle_points(shape.diameter_mm)
        return apply_xform_to_polygon(Polygon2D(points=pts), xform, center)

    if shape.kind in ("RECT_CENTER", "RECT_CORNER", "RECT_ROUND", "RECT_CHAMFER", "OVAL"):
        if shape.width_mm > 0.0 and shape.height_mm > 0.0:
            pts = _rect_points(shape.width_mm, shape.height_mm, shape.center_offset_mm)
            return apply_xform_to_polygon(Polygon2D(points=pts), xform, center)

    return None


def primitive_bbox(
    shape: PrimitiveShape,
    center: Point2D = Point2D(0.0, 0.0),
    xform: Transform2D = Transform2D(),
) -> Optional[BoundingBox]:
    """Compute axis-aligned ``BoundingBox`` for a placed ``PrimitiveShape`` in mm."""
    if shape.kind == "USER_SPECIAL" and shape.sub_shapes:
        agg: Optional[BoundingBox] = None
        for sub_loc, sub_xf, sub in shape.sub_shapes:
            combined_xf = compose_xforms(xform, sub_xf)
            combined_loc = apply_xform_to_point(sub_loc, xform, center)
            bb = primitive_bbox(sub, combined_loc, combined_xf)
            if bb is not None:
                agg = bb if agg is None else agg.union(bb)
        return agg

    if shape.polygon is not None:
        transformed = apply_xform_to_polygon(shape.polygon, xform, center)
        return transformed.bbox

    if shape.kind == "LINE" and shape.start is not None and shape.end is not None:
        p1 = apply_xform_to_point(shape.start, xform, center)
        p2 = apply_xform_to_point(shape.end, xform, center)
        pad = 0.5 * shape.line_width_mm
        return BoundingBox(
            min(p1.x_mm, p2.x_mm) - pad,
            min(p1.y_mm, p2.y_mm) - pad,
            max(p1.x_mm, p2.x_mm) + pad,
            max(p1.y_mm, p2.y_mm) + pad,
        )

    if shape.kind == "POLYLINE" and shape.polyline:
        pts = apply_xform_to_points(shape.polyline, xform, center)
        bb = BoundingBox.from_points(pts)
        if bb is None:
            return None
        pad = 0.5 * shape.line_width_mm
        return BoundingBox(bb.x_min_mm - pad, bb.y_min_mm - pad, bb.x_max_mm + pad, bb.y_max_mm + pad)

    if shape.kind == "ARC" and shape.start is not None and shape.end is not None and shape.center is not None:
        pts = discretize_arc_points(shape.start, shape.end, shape.center, shape.clockwise, include_start=True)
        pts_tx = apply_xform_to_points(pts, xform, center)
        bb = BoundingBox.from_points(pts_tx)
        if bb is None:
            return None
        pad = 0.5 * shape.line_width_mm
        return BoundingBox(bb.x_min_mm - pad, bb.y_min_mm - pad, bb.x_max_mm + pad, bb.y_max_mm + pad)

    if shape.kind == "CIRCLE":
        r = 0.5 * shape.diameter_mm * abs(xform.scale)
        c = apply_xform_to_point(Point2D(0.0, 0.0), xform, center)
        return BoundingBox(c.x_mm - r, c.y_mm - r, c.x_mm + r, c.y_mm + r)

    w = shape.width_mm
    h = shape.height_mm
    if w > 0.0 or h > 0.0:
        pts = _rect_points(w, h, shape.center_offset_mm)
        tx = apply_xform_to_points(pts, xform, center)
        return BoundingBox.from_points(tx)

    return None
