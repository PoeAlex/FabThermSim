"""Streaming IPC-2581 (Rev A / B / C) XML, CVG, and ZIP parser.

Uses Python's standard library ``xml.etree.ElementTree.iterparse`` with
incremental element clearing so large boards parse with bounded memory and
zero third-party XML dependencies.
"""

from __future__ import annotations

import gzip
import io
import math
import xml.etree.ElementTree as ET
import zipfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO, Dict, Iterator, List, Optional, Sequence, Set, Tuple, Union

from .models import (
    BoundingBox,
    IPC2581Arc,
    IPC2581Component,
    IPC2581Document,
    IPC2581DocumentShape,
    IPC2581LayerDef,
    IPC2581Net,
    IPC2581Pad,
    IPC2581Trace,
    IPC2581ViaOrHole,
    IPC2581Zone,
    Point2D,
    Polygon2D,
    PrimitiveShape,
    Transform2D,
)
from .primitives import (
    apply_xform_to_point,
    apply_xform_to_points,
    apply_xform_to_polygon,
    compose_xforms,
    compute_arc_midpoint,
    discretize_arc_points,
    parse_bool,
    parse_contour_element,
    parse_float,
    parse_location,
    parse_poly_steps,
    parse_polygon_element,
    parse_primitive_element,
    parse_xform,
    primitive_bbox,
    primitive_to_polygon,
    strip_ns,
    unit_scale_to_mm,
)
from .stackup import (
    RawSpec,
    RawStackupLayer,
    is_conductor_layer,
    is_eco1_layer,
    resolve_layer_span,
    resolve_stackup,
)

_SHAPE_PRIM_TAGS = frozenset({
    "Circle",
    "RectCenter",
    "RectCorner",
    "RectRound",
    "RectChamfer",
    "Oval",
    "Donut",
    "Diamond",
    "Octagon",
    "Thermal",
    "Butterfly",
    "Polygon",
    "Contour",
    "Line",
    "Arc",
    "Polyline",
    "UserSpecial",
    "StandardPrimitiveRef",
    "UserPrimitiveRef",
})


@dataclass
class _BomEntry:
    refdes: str
    value: str = ""
    part: str = ""
    package_ref: str = ""
    layer_ref: str = ""
    populate: bool = True


@dataclass
class _PackagePin:
    number: str
    location: Point2D
    xform: Transform2D
    primitive: Optional[PrimitiveShape] = None


@dataclass
class _PackageDef:
    name: str
    pins: Dict[str, _PackagePin] = field(default_factory=dict)


@dataclass
class _PadstackHole:
    name: str
    diameter_mm: float
    drill_y_mm: float
    plating_status: str
    offset: Point2D
    is_slot: bool = False


@dataclass
class _PadstackPad:
    layer_ref: str
    pad_use: str
    offset: Point2D
    xform: Transform2D
    primitive: Optional[PrimitiveShape] = None


@dataclass
class _PadstackDef:
    name: str
    holes: List[_PadstackHole] = field(default_factory=list)
    pads: List[_PadstackPad] = field(default_factory=list)


@dataclass
class _RawPad:
    layer_ref: str
    net_name: str
    polarity: str
    pad_usage: str
    padstack_def_ref: str
    location: Optional[Point2D]
    xform: Transform2D
    primitive: Optional[PrimitiveShape]
    component_ref: str
    pin: str


@dataclass
class _RawFeatureItem:
    layer_ref: str
    net_name: str
    polarity: str
    geometry_usage: str
    location: Point2D
    xform: Transform2D
    shape: PrimitiveShape


@dataclass
class _RawHoleItem:
    layer_ref: str
    net_name: str
    padstack_def_ref: str
    name: str
    x_mm: float
    y_mm: float
    drill_x_mm: float
    drill_y_mm: float
    plating_status: str
    rotation_deg: float = 0.0
    is_slot: bool = False


@dataclass
class _StepRepeatSpec:
    step_ref: str
    x_mm: float
    y_mm: float
    nx: int
    ny: int
    dx_mm: float
    dy_mm: float
    rotation_deg: float
    mirror: bool


@dataclass
class _StepBuffer:
    name: str
    step_type: str = ""
    datum: Point2D = field(default_factory=lambda: Point2D(0.0, 0.0))
    profile: Optional[Polygon2D] = None
    packages: Dict[str, _PackageDef] = field(default_factory=dict)
    padstacks: Dict[str, _PadstackDef] = field(default_factory=dict)
    components: Dict[str, IPC2581Component] = field(default_factory=dict)
    logical_nets: Dict[str, List[Tuple[str, str]]] = field(default_factory=dict)
    phy_net_points: Dict[str, List[Tuple[str, float, float]]] = field(default_factory=dict)
    raw_pads: List[_RawPad] = field(default_factory=list)
    raw_features: List[_RawFeatureItem] = field(default_factory=list)
    raw_holes: List[_RawHoleItem] = field(default_factory=list)
    step_repeats: List[_StepRepeatSpec] = field(default_factory=list)


def _select_zip_member(zf: zipfile.ZipFile) -> str:
    """Pick the IPC-2581 XML/CVG entry inside a ZIP archive."""
    candidates = [
        info
        for info in zf.infolist()
        if not info.is_dir()
        and not info.filename.startswith("__MACOSX/")
        and not info.filename.split("/")[-1].startswith(".")
    ]
    if not candidates:
        raise ValueError("ZIP archive contains no readable files.")

    xml_like = [
        info
        for info in candidates
        if info.filename.lower().endswith((".xml", ".cvg", ".ipc2581"))
    ]
    pool = xml_like or candidates
    # Prefer largest XML/CVG file (in case a manifest or readme is also included)
    pool.sort(key=lambda info: info.file_size, reverse=True)
    for info in pool:
        with zf.open(info, "r") as fh:
            head = fh.read(2048)
        if b"IPC-2581" in head or b"<" in head:
            return info.filename
    return pool[0].filename


@contextmanager
def _open_ipc2581_stream(path: Path) -> Iterator[BinaryIO]:
    """Open an ``.xml``, ``.cvg``, ``.zip``, or gzipped IPC-2581 file as binary stream."""
    if not path.exists():
        raise FileNotFoundError(f"IPC-2581 file not found: {path}")

    with open(path, "rb") as probe:
        magic = probe.read(4)

    if magic[:2] == b"PK" and zipfile.is_zipfile(path):
        with zipfile.ZipFile(path, "r") as zf:
            member = _select_zip_member(zf)
            with zf.open(member, "r") as zfh:
                yield zfh  # type: ignore[misc]
        return

    if magic[:2] == b"\x1f\x8b":
        with gzip.open(path, "rb") as gz:
            yield gz  # type: ignore[misc]
        return

    with open(path, "rb") as fh:
        yield fh


def _resolve_primitive_ref(
    shape: Optional[PrimitiveShape],
    standard_dict: Dict[str, PrimitiveShape],
    user_dict: Dict[str, PrimitiveShape],
) -> Optional[PrimitiveShape]:
    """Resolve deferred ``REF_STANDARD`` / ``REF_USER`` references if dictionaries appeared later."""
    if shape is None:
        return None
    if shape.kind == "REF_STANDARD":
        return standard_dict.get(shape.raw_id, shape)
    if shape.kind == "REF_USER":
        return user_dict.get(shape.raw_id, shape)
    if shape.kind == "USER_SPECIAL" and shape.sub_shapes:
        resolved_subs = []
        changed = False
        for loc, xf, sub in shape.sub_shapes:
            rsub = _resolve_primitive_ref(sub, standard_dict, user_dict)
            if rsub is not sub:
                changed = True
            if rsub is not None:
                resolved_subs.append((loc, xf, rsub))
        if changed:
            return PrimitiveShape(
                **{**shape.__dict__, "sub_shapes": tuple(resolved_subs)}
            )
    return shape


def _shape_dimensions_mm(shape: Optional[PrimitiveShape]) -> Tuple[float, float]:
    """Return ``(width_mm, height_mm)`` for a ``PrimitiveShape``."""
    if shape is None:
        return 0.0, 0.0
    if shape.kind == "CIRCLE":
        return shape.diameter_mm, shape.diameter_mm
    if shape.width_mm > 0.0 or shape.height_mm > 0.0:
        return shape.width_mm, shape.height_mm
    if shape.diameter_mm > 0.0:
        return shape.diameter_mm, shape.diameter_mm
    if shape.polygon is not None:
        bb = shape.polygon.bbox
        if bb is not None:
            return bb.width_mm, bb.height_mm
    return 0.0, 0.0


def _primitive_outer_diameter_mm(shape: Optional[PrimitiveShape]) -> float:
    """Return representative outer diameter in mm for circular/via pad shapes."""
    if shape is None:
        return 0.0
    if shape.diameter_mm > 0.0:
        return shape.diameter_mm
    w, h = _shape_dimensions_mm(shape)
    return max(w, h)


def _extract_package_element(
    elem: ET.Element,
    scale_to_mm: float,
    line_desc_dict: Dict[str, float],
    fill_desc_dict: Dict[str, bool],
    standard_dict: Dict[str, PrimitiveShape],
    user_dict: Dict[str, PrimitiveShape],
) -> _PackageDef:
    """Parse a ``<Package>`` element into ``_PackageDef``."""
    pkg = _PackageDef(name=elem.attrib.get("name", ""))
    for child in elem:
        if strip_ns(child.tag) == "Pin":
            pin_num = child.attrib.get("number", "")
            loc = Point2D(0.0, 0.0)
            xf = Transform2D()
            prim: Optional[PrimitiveShape] = None
            for pc in child:
                ptag = strip_ns(pc.tag)
                if ptag == "Location":
                    loc = parse_location(pc, scale_to_mm)
                elif ptag == "Xform":
                    xf = parse_xform(pc, scale_to_mm)
                elif ptag in _SHAPE_PRIM_TAGS:
                    prim = parse_primitive_element(
                        pc,
                        scale_to_mm=scale_to_mm,
                        line_desc_dict=line_desc_dict,
                        fill_desc_dict=fill_desc_dict,
                        standard_dict=standard_dict,
                        user_dict=user_dict,
                    )
            if pin_num:
                pkg.pins[pin_num] = _PackagePin(
                    number=pin_num,
                    location=loc,
                    xform=xf,
                    primitive=prim,
                )
    return pkg


def _extract_padstack_def(
    elem: ET.Element,
    scale_to_mm: float,
    line_desc_dict: Dict[str, float],
    fill_desc_dict: Dict[str, bool],
    standard_dict: Dict[str, PrimitiveShape],
    user_dict: Dict[str, PrimitiveShape],
) -> _PadstackDef:
    """Parse a ``<PadStackDef>`` element."""
    pdef = _PadstackDef(name=elem.attrib.get("name", ""))
    for child in elem:
        tag = strip_ns(child.tag)
        if tag == "PadstackHoleDef":
            diam = parse_float(child.attrib.get("diameter"), 0.0) * scale_to_mm
            dx = parse_float(child.attrib.get("xSize"), diam / scale_to_mm if scale_to_mm else 0.0) * scale_to_mm
            dy = parse_float(child.attrib.get("ySize"), diam / scale_to_mm if scale_to_mm else 0.0) * scale_to_mm
            if dx <= 0.0:
                dx = diam
            if dy <= 0.0:
                dy = diam
            pdef.holes.append(
                _PadstackHole(
                    name=child.attrib.get("name", ""),
                    diameter_mm=dx if dx > 0.0 else diam,
                    drill_y_mm=dy if dy > 0.0 else diam,
                    plating_status=str(child.attrib.get("platingStatus", "PLATED")).strip().upper(),
                    offset=Point2D(
                        parse_float(child.attrib.get("x"), 0.0) * scale_to_mm,
                        parse_float(child.attrib.get("y"), 0.0) * scale_to_mm,
                    ),
                    is_slot=abs(dx - dy) > 1e-9,
                )
            )
        elif tag == "PadstackPadDef":
            layer_ref = child.attrib.get("layerRef", "")
            pad_use = str(child.attrib.get("padUse", "REGULAR")).strip().upper()
            loc = Point2D(0.0, 0.0)
            xf = Transform2D()
            prim: Optional[PrimitiveShape] = None
            for pc in child:
                ptag = strip_ns(pc.tag)
                if ptag == "Location":
                    loc = parse_location(pc, scale_to_mm)
                elif ptag == "Xform":
                    xf = parse_xform(pc, scale_to_mm)
                elif ptag in _SHAPE_PRIM_TAGS:
                    prim = parse_primitive_element(
                        pc,
                        scale_to_mm=scale_to_mm,
                        line_desc_dict=line_desc_dict,
                        fill_desc_dict=fill_desc_dict,
                        standard_dict=standard_dict,
                        user_dict=user_dict,
                    )
            pdef.pads.append(
                _PadstackPad(
                    layer_ref=layer_ref,
                    pad_use=pad_use,
                    offset=loc,
                    xform=xf,
                    primitive=prim,
                )
            )
    return pdef


def _extract_component(
    elem: ET.Element,
    scale_to_mm: float,
    bom_map: Dict[str, _BomEntry],
) -> Optional[IPC2581Component]:
    """Parse a ``<Component>`` element merged with BOM metadata."""
    refdes = elem.attrib.get("refDes", "").strip()
    if not refdes:
        return None
    loc = Point2D(0.0, 0.0)
    xf = Transform2D()
    value = elem.attrib.get("value", "").strip()
    for child in elem:
        ctag = strip_ns(child.tag)
        if ctag == "Location":
            loc = parse_location(child, scale_to_mm)
        elif ctag == "Xform":
            xf = parse_xform(child, scale_to_mm)
        elif ctag == "NonstandardAttribute":
            aname = child.attrib.get("name", "").strip().lower()
            if aname == "value" and not value:
                value = child.attrib.get("value", "").strip()

    bom = bom_map.get(refdes)
    if bom is not None and not value:
        value = bom.value
    part = elem.attrib.get("part", "") or (bom.part if bom else "")
    package_ref = elem.attrib.get("packageRef", "") or (bom.package_ref if bom else "")
    layer_ref = elem.attrib.get("layerRef", "") or (bom.layer_ref if bom else "")
    populate = bom.populate if bom is not None else True

    return IPC2581Component(
        refdes=refdes,
        value=value,
        part=part,
        package_ref=package_ref,
        layer_ref=layer_ref,
        x_mm=loc.x_mm,
        y_mm=loc.y_mm,
        rotation_deg=xf.rotation_deg,
        mirror=xf.mirror,
        mount_type=elem.attrib.get("mountType", ""),
        populate=populate,
    )


def _extract_set_items(
    set_elem: ET.Element,
    *,
    layer_ref: str,
    default_polarity: str,
    scale_to_mm: float,
    line_desc_dict: Dict[str, float],
    fill_desc_dict: Dict[str, bool],
    standard_dict: Dict[str, PrimitiveShape],
    user_dict: Dict[str, PrimitiveShape],
    step: _StepBuffer,
) -> None:
    """Extract pads, features, holes, and slot cavities from a ``<Set>`` element."""
    net_name = set_elem.attrib.get("net", "")
    polarity = str(set_elem.attrib.get("polarity") or default_polarity or "POSITIVE").strip().upper()
    pad_usage = str(set_elem.attrib.get("padUsage") or "NONE").strip().upper()
    geom_usage = str(set_elem.attrib.get("geometryUsage") or "").strip().upper()
    set_geometry = set_elem.attrib.get("geometry", "")

    for child in set_elem:
        tag = strip_ns(child.tag)

        if tag == "Pad":
            padstack_ref = child.attrib.get("padstackDefRef", "") or set_geometry
            loc: Optional[Point2D] = None
            xf = Transform2D()
            prim: Optional[PrimitiveShape] = None
            comp_ref = ""
            pin = ""
            for pc in child:
                ptag = strip_ns(pc.tag)
                if ptag == "Location":
                    loc = parse_location(pc, scale_to_mm)
                elif ptag == "Xform":
                    xf = parse_xform(pc, scale_to_mm)
                elif ptag == "PinRef":
                    comp_ref = pc.attrib.get("componentRef", "").strip()
                    pin = pc.attrib.get("pin", "").strip()
                elif ptag in _SHAPE_PRIM_TAGS:
                    prim = parse_primitive_element(
                        pc,
                        scale_to_mm=scale_to_mm,
                        line_desc_dict=line_desc_dict,
                        fill_desc_dict=fill_desc_dict,
                        standard_dict=standard_dict,
                        user_dict=user_dict,
                    )
            step.raw_pads.append(
                _RawPad(
                    layer_ref=layer_ref,
                    net_name=net_name,
                    polarity=polarity,
                    pad_usage=pad_usage,
                    padstack_def_ref=padstack_ref,
                    location=loc,
                    xform=xf,
                    primitive=prim,
                    component_ref=comp_ref,
                    pin=pin,
                )
            )

        elif tag == "Features":
            cur_loc = Point2D(0.0, 0.0)
            cur_xf = Transform2D()
            for fc in child:
                ftag = strip_ns(fc.tag)
                if ftag == "Location":
                    cur_loc = parse_location(fc, scale_to_mm)
                elif ftag == "Xform":
                    cur_xf = parse_xform(fc, scale_to_mm)
                elif ftag in _SHAPE_PRIM_TAGS:
                    shape = parse_primitive_element(
                        fc,
                        scale_to_mm=scale_to_mm,
                        line_desc_dict=line_desc_dict,
                        fill_desc_dict=fill_desc_dict,
                        standard_dict=standard_dict,
                        user_dict=user_dict,
                    )
                    if shape is not None:
                        step.raw_features.append(
                            _RawFeatureItem(
                                layer_ref=layer_ref,
                                net_name=net_name,
                                polarity=polarity,
                                geometry_usage=geom_usage,
                                location=cur_loc,
                                xform=cur_xf,
                                shape=shape,
                            )
                        )

        elif tag == "Hole":
            diam = parse_float(child.attrib.get("diameter"), 0.0) * scale_to_mm
            plating = str(child.attrib.get("platingStatus", "PLATED")).strip().upper()
            hx = parse_float(child.attrib.get("x"), 0.0) * scale_to_mm
            hy = parse_float(child.attrib.get("y"), 0.0) * scale_to_mm
            step.raw_holes.append(
                _RawHoleItem(
                    layer_ref=layer_ref,
                    net_name=net_name,
                    padstack_def_ref=set_geometry,
                    name=child.attrib.get("name", ""),
                    x_mm=hx,
                    y_mm=hy,
                    drill_x_mm=diam,
                    drill_y_mm=diam,
                    plating_status=plating,
                    is_slot=False,
                )
            )

        elif tag == "SlotCavity":
            plating = str(child.attrib.get("platingStatus", "PLATED")).strip().upper()
            loc = Point2D(0.0, 0.0)
            xf = Transform2D()
            slot_w = 0.0
            slot_h = 0.0
            for sc in child:
                stag = strip_ns(sc.tag)
                if stag == "Location":
                    loc = parse_location(sc, scale_to_mm)
                elif stag == "Xform":
                    xf = parse_xform(sc, scale_to_mm)
                elif stag in _SHAPE_PRIM_TAGS:
                    s_prim = parse_primitive_element(
                        sc,
                        scale_to_mm=scale_to_mm,
                        line_desc_dict=line_desc_dict,
                        fill_desc_dict=fill_desc_dict,
                        standard_dict=standard_dict,
                        user_dict=user_dict,
                    )
                    if s_prim is not None:
                        slot_w, slot_h = _shape_dimensions_mm(s_prim)
            step.raw_holes.append(
                _RawHoleItem(
                    layer_ref=layer_ref,
                    net_name=net_name,
                    padstack_def_ref=set_geometry,
                    name=child.attrib.get("name", ""),
                    x_mm=loc.x_mm,
                    y_mm=loc.y_mm,
                    drill_x_mm=slot_w,
                    drill_y_mm=slot_h,
                    plating_status=plating,
                    rotation_deg=xf.rotation_deg,
                    is_slot=True,
                )
            )


def _expand_step_repeats(
    step_name: str,
    steps: Dict[str, _StepBuffer],
    visited: Set[str],
) -> _StepBuffer:
    """Recursively expand any ``<StepRepeat>`` blocks into a consolidated ``_StepBuffer``."""
    base = steps[step_name]
    if not base.step_repeats:
        return base

    if step_name in visited:
        return base
    visited = visited | {step_name}

    out = _StepBuffer(
        name=base.name,
        step_type=base.step_type,
        datum=base.datum,
        profile=base.profile,
        packages=dict(base.packages),
        padstacks=dict(base.padstacks),
        components=dict(base.components),
        logical_nets={k: list(v) for k, v in base.logical_nets.items()},
        phy_net_points={k: list(v) for k, v in base.phy_net_points.items()},
        raw_pads=list(base.raw_pads),
        raw_features=list(base.raw_features),
        raw_holes=list(base.raw_holes),
    )

    for rep in base.step_repeats:
        if rep.step_ref not in steps or rep.step_ref in visited:
            continue
        sub = _expand_step_repeats(rep.step_ref, steps, visited)
        out.packages.update(sub.packages)
        out.padstacks.update(sub.padstacks)

        for ix in range(max(1, rep.nx)):
            for iy in range(max(1, rep.ny)):
                inst_xf = Transform2D(
                    x_offset_mm=rep.x_mm + ix * rep.dx_mm,
                    y_offset_mm=rep.y_mm + iy * rep.dy_mm,
                    rotation_deg=rep.rotation_deg,
                    mirror=rep.mirror,
                )
                suffix = f"_{ix}_{iy}" if (rep.nx > 1 or rep.ny > 1) else ""
                for refdes, comp in sub.components.items():
                    new_ref = f"{refdes}{suffix}"
                    while new_ref in out.components:
                        new_ref = f"{new_ref}_r"
                    pt = apply_xform_to_point(Point2D(comp.x_mm, comp.y_mm), inst_xf)
                    rot = (comp.rotation_deg + (-rep.rotation_deg if comp.mirror else rep.rotation_deg)) % 360.0
                    out.components[new_ref] = IPC2581Component(
                        refdes=new_ref,
                        value=comp.value,
                        part=comp.part,
                        package_ref=comp.package_ref,
                        layer_ref=comp.layer_ref,
                        x_mm=pt.x_mm,
                        y_mm=pt.y_mm,
                        rotation_deg=rot,
                        mirror=(comp.mirror ^ rep.mirror),
                        mount_type=comp.mount_type,
                        populate=comp.populate,
                    )

                for pad in sub.raw_pads:
                    ploc = apply_xform_to_point(pad.location, inst_xf) if pad.location else None
                    new_comp = f"{pad.component_ref}{suffix}" if pad.component_ref else ""
                    out.raw_pads.append(
                        _RawPad(
                            layer_ref=pad.layer_ref,
                            net_name=pad.net_name,
                            polarity=pad.polarity,
                            pad_usage=pad.pad_usage,
                            padstack_def_ref=pad.padstack_def_ref,
                            location=ploc,
                            xform=compose_xforms(inst_xf, pad.xform),
                            primitive=pad.primitive,
                            component_ref=new_comp,
                            pin=pad.pin,
                        )
                    )

                for feat in sub.raw_features:
                    floc = apply_xform_to_point(feat.location, inst_xf)
                    out.raw_features.append(
                        _RawFeatureItem(
                            layer_ref=feat.layer_ref,
                            net_name=feat.net_name,
                            polarity=feat.polarity,
                            geometry_usage=feat.geometry_usage,
                            location=floc,
                            xform=compose_xforms(inst_xf, feat.xform),
                            shape=feat.shape,
                        )
                    )

                for hole in sub.raw_holes:
                    hpt = apply_xform_to_point(Point2D(hole.x_mm, hole.y_mm), inst_xf)
                    out.raw_holes.append(
                        _RawHoleItem(
                            layer_ref=hole.layer_ref,
                            net_name=hole.net_name,
                            padstack_def_ref=hole.padstack_def_ref,
                            name=f"{hole.name}{suffix}" if hole.name else "",
                            x_mm=hpt.x_mm,
                            y_mm=hpt.y_mm,
                            drill_x_mm=hole.drill_x_mm,
                            drill_y_mm=hole.drill_y_mm,
                            plating_status=hole.plating_status,
                            rotation_deg=(hole.rotation_deg + rep.rotation_deg) % 360.0,
                            is_slot=hole.is_slot,
                        )
                    )
    return out


def _emit_conductor_feature(
    shape: PrimitiveShape,
    location: Point2D,
    xform: Transform2D,
    *,
    layer_ref: str,
    net_name: str,
    polarity: str,
    geometry_usage: str,
    traces: List[IPC2581Trace],
    arcs: List[IPC2581Arc],
    zones: List[IPC2581Zone],
) -> None:
    """Convert a resolved ``PrimitiveShape`` on a conductor layer into traces, arcs, or zones."""
    if shape.kind == "USER_SPECIAL" and shape.sub_shapes:
        for sub_loc, sub_xf, sub_shape in shape.sub_shapes:
            comb_loc = apply_xform_to_point(sub_loc, xform, location)
            comb_xf = compose_xforms(xform, sub_xf)
            _emit_conductor_feature(
                sub_shape,
                comb_loc,
                comb_xf,
                layer_ref=layer_ref,
                net_name=net_name,
                polarity=polarity,
                geometry_usage=geometry_usage,
                traces=traces,
                arcs=arcs,
                zones=zones,
            )
        return

    if shape.kind == "LINE" and shape.start is not None and shape.end is not None:
        p1 = apply_xform_to_point(shape.start, xform, location)
        p2 = apply_xform_to_point(shape.end, xform, location)
        traces.append(
            IPC2581Trace(
                layer_ref=layer_ref,
                start=p1,
                end=p2,
                width_mm=shape.line_width_mm,
                net_name=net_name,
                polarity=polarity,
            )
        )
        return

    if shape.kind == "ARC" and shape.start is not None and shape.end is not None and shape.center is not None:
        p1 = apply_xform_to_point(shape.start, xform, location)
        p2 = apply_xform_to_point(shape.end, xform, location)
        pc = apply_xform_to_point(shape.center, xform, location)
        cw = shape.clockwise ^ xform.mirror
        mid = compute_arc_midpoint(p1, p2, pc, cw)
        arcs.append(
            IPC2581Arc(
                layer_ref=layer_ref,
                start=p1,
                end=p2,
                center=pc,
                mid=mid,
                clockwise=cw,
                width_mm=shape.line_width_mm,
                net_name=net_name,
                polarity=polarity,
            )
        )
        return

    if shape.kind == "POLYLINE" and len(shape.polyline) >= 2:
        pts = apply_xform_to_points(shape.polyline, xform, location)
        for p1, p2 in zip(pts, pts[1:]):
            traces.append(
                IPC2581Trace(
                    layer_ref=layer_ref,
                    start=p1,
                    end=p2,
                    width_mm=shape.line_width_mm,
                    net_name=net_name,
                    polarity=polarity,
                )
            )
        return

    poly = primitive_to_polygon(shape, location, xform)
    if poly is not None and len(poly.points) >= 3:
        if not shape.filled and shape.line_width_mm > 0.0:
            ring = poly.points
            for p1, p2 in zip(ring, ring[1:] + (ring[0],)):
                traces.append(
                    IPC2581Trace(
                        layer_ref=layer_ref,
                        start=p1,
                        end=p2,
                        width_mm=shape.line_width_mm,
                        net_name=net_name,
                        polarity=polarity,
                    )
                )
        else:
            bb = poly.bbox
            if bb is not None:
                zones.append(
                    IPC2581Zone(
                        layer_ref=layer_ref,
                        polygon=poly,
                        bbox=bb,
                        net_name=net_name,
                        polarity=polarity,
                        geometry_usage=geometry_usage,
                    )
                )


def _emit_document_shapes(
    shape: PrimitiveShape,
    location: Point2D,
    xform: Transform2D,
    *,
    layer_ref: str,
    out_shapes: List[IPC2581DocumentShape],
) -> None:
    """Convert a documentation/outline/Eco1 feature into ``IPC2581DocumentShape`` items."""
    if shape.kind == "USER_SPECIAL" and shape.sub_shapes:
        for sub_loc, sub_xf, sub_shape in shape.sub_shapes:
            comb_loc = apply_xform_to_point(sub_loc, xform, location)
            comb_xf = compose_xforms(xform, sub_xf)
            _emit_document_shapes(
                sub_shape,
                comb_loc,
                comb_xf,
                layer_ref=layer_ref,
                out_shapes=out_shapes,
            )
        return

    bb = primitive_bbox(shape, location, xform)
    if bb is None:
        return

    if shape.kind == "LINE" and shape.start is not None and shape.end is not None:
        p1 = apply_xform_to_point(shape.start, xform, location)
        p2 = apply_xform_to_point(shape.end, xform, location)
        out_shapes.append(
            IPC2581DocumentShape(
                layer_ref=layer_ref,
                kind="LINE",
                bbox=bb,
                filled=False,
                line_width_mm=shape.line_width_mm,
                start=p1,
                end=p2,
            )
        )
        return

    if shape.kind == "ARC" and shape.start is not None and shape.end is not None and shape.center is not None:
        p1 = apply_xform_to_point(shape.start, xform, location)
        p2 = apply_xform_to_point(shape.end, xform, location)
        pc = apply_xform_to_point(shape.center, xform, location)
        out_shapes.append(
            IPC2581DocumentShape(
                layer_ref=layer_ref,
                kind="ARC",
                bbox=bb,
                filled=False,
                line_width_mm=shape.line_width_mm,
                start=p1,
                end=p2,
                center=pc,
            )
        )
        return

    if shape.kind == "POLYLINE" and shape.polyline:
        pts = apply_xform_to_points(shape.polyline, xform, location)
        out_shapes.append(
            IPC2581DocumentShape(
                layer_ref=layer_ref,
                kind="POLYLINE",
                bbox=bb,
                polygon=Polygon2D(points=pts) if len(pts) >= 3 else None,
                filled=False,
                line_width_mm=shape.line_width_mm,
            )
        )
        return

    if shape.kind == "CIRCLE":
        c = apply_xform_to_point(Point2D(0.0, 0.0), xform, location)
        poly = primitive_to_polygon(shape, location, xform)
        out_shapes.append(
            IPC2581DocumentShape(
                layer_ref=layer_ref,
                kind="CIRCLE",
                bbox=bb,
                polygon=poly,
                filled=shape.filled,
                line_width_mm=shape.line_width_mm,
                center=c,
                diameter_mm=shape.diameter_mm * abs(xform.scale),
            )
        )
        return

    poly = primitive_to_polygon(shape, location, xform)
    kind = "RECT" if shape.kind.startswith("RECT") else "POLYGON"
    out_shapes.append(
        IPC2581DocumentShape(
            layer_ref=layer_ref,
            kind=kind,
            bbox=bb,
            polygon=poly,
            filled=shape.filled,
            line_width_mm=shape.line_width_mm,
            rotation_deg=xform.rotation_deg,
        )
    )


def _synthesize_outline_from_doc_shapes(
    doc_shapes: Sequence[IPC2581DocumentShape],
    layer_defs: Dict[str, IPC2581LayerDef],
) -> Optional[Polygon2D]:
    """Build a fallback board outline from ``Edge.Cuts`` / ``BOARD_OUTLINE`` shapes."""
    outline_shapes = [
        s
        for s in doc_shapes
        if s.layer_ref.upper() == "EDGE.CUTS"
        or (s.layer_ref in layer_defs and layer_defs[s.layer_ref].layer_function.upper() == "BOARD_OUTLINE")
    ]
    if not outline_shapes:
        return None
    for s in outline_shapes:
        if s.polygon is not None and len(s.polygon.points) >= 3:
            return s.polygon
    # Combine bounding boxes of Edge.Cuts lines/arcs into rectangular outline
    agg: Optional[BoundingBox] = None
    for s in outline_shapes:
        agg = s.bbox if agg is None else agg.union(s.bbox)
    if agg is None:
        return None
    return Polygon2D(
        points=(
            Point2D(agg.x_min_mm, agg.y_min_mm),
            Point2D(agg.x_max_mm, agg.y_min_mm),
            Point2D(agg.x_max_mm, agg.y_max_mm),
            Point2D(agg.x_min_mm, agg.y_max_mm),
        )
    )


def parse_ipc2581(path: Union[str, Path]) -> IPC2581Document:
    """Parse an IPC-2581 (Rev A / B / C) ``.xml``, ``.cvg``, or ``.zip`` file.

    Parameters
    ----------
    path : str or pathlib.Path
        Path to the IPC-2581 file or ZIP archive containing an IPC-2581 XML.

    Returns
    -------
    IPC2581Document
        Parsed document with all coordinates normalized to millimeters (Y-up).

    Raises
    ------
    FileNotFoundError
        If ``path`` does not exist.
    ValueError
        If the file is empty, malformed, or lacks valid IPC-2581 content.
    """
    src_path = Path(path)
    with _open_ipc2581_stream(src_path) as stream:
        return _parse_ipc2581_stream(stream, source_path=str(src_path))


def parse_ipc2581_bytes(data: bytes, source_path: str = "<bytes>") -> IPC2581Document:
    """Parse raw IPC-2581 XML bytes into an ``IPC2581Document``."""
    if data[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
            member = _select_zip_member(zf)
            with zf.open(member, "r") as zfh:
                return _parse_ipc2581_stream(zfh, source_path=source_path)  # type: ignore[arg-type]
    if data[:2] == b"\x1f\x8b":
        with gzip.GzipFile(fileobj=io.BytesIO(data), mode="rb") as gz:
            return _parse_ipc2581_stream(gz, source_path=source_path)  # type: ignore[arg-type]
    return _parse_ipc2581_stream(io.BytesIO(data), source_path=source_path)


def _parse_ipc2581_stream(stream: BinaryIO, source_path: str = "") -> IPC2581Document:
    """Stream-parse an IPC-2581 XML binary stream using ``ET.iterparse``."""
    revision = ""
    cad_units = "MILLIMETER"
    cad_scale = 1.0
    preferred_step_names: List[str] = []

    line_desc_dict: Dict[str, float] = {}
    fill_desc_dict: Dict[str, bool] = {}
    standard_dict: Dict[str, PrimitiveShape] = {}
    user_dict: Dict[str, PrimitiveShape] = {}

    bom_map: Dict[str, _BomEntry] = {}
    layer_defs: Dict[str, IPC2581LayerDef] = {}
    specs: Dict[str, RawSpec] = {}
    stackup_name = ""
    raw_stackup_layers: List[RawStackupLayer] = []
    stackup_overall_thick_mm: Optional[float] = None
    stackup_where_measured = ""

    steps: Dict[str, _StepBuffer] = {}
    active_step: Optional[_StepBuffer] = None
    active_layer_ref = ""

    # Scope unit scales
    dict_line_scale = 1.0
    dict_fill_scale = 1.0
    dict_std_scale = 1.0
    dict_usr_scale = 1.0
    stackup_scale = 1.0
    stackup_group_scale = 1.0
    in_content = False
    in_stackup = False
    in_stackup_group = False

    try:
        context = ET.iterparse(stream, events=("start", "end"))
        for event, elem in context:
            tag = strip_ns(elem.tag)

            if event == "start":
                if tag == "IPC-2581":
                    revision = elem.attrib.get("revision", "")
                elif tag == "Content":
                    in_content = True
                elif tag == "CadHeader":
                    cad_units = elem.attrib.get("units", "MILLIMETER")
                    cad_scale = unit_scale_to_mm(cad_units)
                    dict_line_scale = cad_scale
                    dict_fill_scale = cad_scale
                    dict_std_scale = cad_scale
                    dict_usr_scale = cad_scale
                    stackup_scale = cad_scale
                    stackup_group_scale = cad_scale
                elif tag == "DictionaryLineDesc":
                    u = elem.attrib.get("units")
                    dict_line_scale = unit_scale_to_mm(u) if u else cad_scale
                elif tag == "DictionaryFillDesc":
                    u = elem.attrib.get("units")
                    dict_fill_scale = unit_scale_to_mm(u) if u else cad_scale
                elif tag == "DictionaryStandard":
                    u = elem.attrib.get("units")
                    dict_std_scale = unit_scale_to_mm(u) if u else cad_scale
                elif tag == "DictionaryUser":
                    u = elem.attrib.get("units")
                    dict_usr_scale = unit_scale_to_mm(u) if u else cad_scale
                elif tag == "Stackup":
                    in_stackup = True
                    stackup_name = elem.attrib.get("name", "")
                    u = elem.attrib.get("units")
                    stackup_scale = unit_scale_to_mm(u) if u else cad_scale
                    stackup_group_scale = stackup_scale
                    if "overallThickness" in elem.attrib:
                        stackup_overall_thick_mm = parse_float(elem.attrib.get("overallThickness"), 0.0) * stackup_scale
                    stackup_where_measured = elem.attrib.get("whereMeasured", "")
                elif tag == "StackupGroup" and in_stackup:
                    in_stackup_group = True
                    u = elem.attrib.get("units")
                    stackup_group_scale = unit_scale_to_mm(u) if u else stackup_scale
                    if stackup_overall_thick_mm is None and "thickness" in elem.attrib:
                        stackup_overall_thick_mm = parse_float(elem.attrib.get("thickness"), 0.0) * stackup_group_scale
                elif tag == "Step":
                    sname = elem.attrib.get("name", f"STEP_{len(steps) + 1}")
                    stype = elem.attrib.get("type", "")
                    active_step = steps.get(sname)
                    if active_step is None:
                        active_step = _StepBuffer(name=sname, step_type=stype)
                        steps[sname] = active_step
                elif tag == "LayerFeature":
                    active_layer_ref = elem.attrib.get("layerRef", "")

            else:  # event == "end"
                if tag == "StepRef" and in_content:
                    sref = elem.attrib.get("name", "")
                    if sref:
                        preferred_step_names.append(sref)
                elif tag == "Content":
                    in_content = False

                elif tag == "EntryLineDesc":
                    eid = elem.attrib.get("id", "")
                    if eid:
                        for child in elem:
                            if strip_ns(child.tag) == "LineDesc":
                                line_desc_dict[eid] = parse_float(child.attrib.get("lineWidth"), 0.0) * dict_line_scale
                    elem.clear()

                elif tag == "EntryFillDesc":
                    eid = elem.attrib.get("id", "")
                    if eid:
                        for child in elem:
                            if strip_ns(child.tag) == "FillDesc":
                                prop = str(child.attrib.get("fillProperty", "FILL")).strip().upper()
                                fill_desc_dict[eid] = prop != "HOLLOW"
                    elem.clear()

                elif tag == "EntryStandard":
                    eid = elem.attrib.get("id", "")
                    if eid:
                        for child in elem:
                            if strip_ns(child.tag) in _SHAPE_PRIM_TAGS:
                                prim = parse_primitive_element(
                                    child,
                                    scale_to_mm=dict_std_scale,
                                    line_desc_dict=line_desc_dict,
                                    fill_desc_dict=fill_desc_dict,
                                    standard_dict=standard_dict,
                                    user_dict=user_dict,
                                    raw_id=eid,
                                )
                                if prim is not None:
                                    standard_dict[eid] = prim
                    elem.clear()

                elif tag == "EntryUser":
                    eid = elem.attrib.get("id", "")
                    if eid:
                        for child in elem:
                            if strip_ns(child.tag) in _SHAPE_PRIM_TAGS:
                                prim = parse_primitive_element(
                                    child,
                                    scale_to_mm=dict_usr_scale,
                                    line_desc_dict=line_desc_dict,
                                    fill_desc_dict=fill_desc_dict,
                                    standard_dict=standard_dict,
                                    user_dict=user_dict,
                                    raw_id=eid,
                                )
                                if prim is not None:
                                    user_dict[eid] = prim
                    elem.clear()

                elif tag == "BomItem":
                    oem_part = elem.attrib.get("OEMDesignNumberRef", "")
                    val = ""
                    part_txt = oem_part
                    refdes_entries: List[Tuple[str, str, str, bool]] = []
                    for child in elem:
                        ctag = strip_ns(child.tag)
                        if ctag == "RefDes":
                            rname = child.attrib.get("name", "").strip()
                            if rname:
                                refdes_entries.append((
                                    rname,
                                    child.attrib.get("packageRef", ""),
                                    child.attrib.get("layerRef", ""),
                                    parse_bool(child.attrib.get("populate"), True),
                                ))
                        elif ctag == "Characteristics":
                            for gc in child:
                                if strip_ns(gc.tag) == "Textual":
                                    cname = gc.attrib.get("textualCharacteristicName", "").strip().lower()
                                    cval = gc.attrib.get("textualCharacteristicValue", "").strip()
                                    if cname == "value" and cval:
                                        val = cval
                    for rname, pkg_ref, lref, pop in refdes_entries:
                        bom_map[rname] = _BomEntry(
                            refdes=rname,
                            value=val,
                            part=part_txt,
                            package_ref=pkg_ref,
                            layer_ref=lref,
                            populate=pop,
                        )
                    elem.clear()

                elif tag == "Layer" and active_step is None:
                    lname = elem.attrib.get("name", "").strip()
                    if lname:
                        span_from: Optional[str] = None
                        span_to: Optional[str] = None
                        for child in elem:
                            if strip_ns(child.tag) == "Span":
                                span_from = child.attrib.get("fromLayer")
                                span_to = child.attrib.get("toLayer")
                        layer_defs[lname] = IPC2581LayerDef(
                            name=lname,
                            layer_function=elem.attrib.get("layerFunction", ""),
                            polarity=elem.attrib.get("polarity", "POSITIVE"),
                            side=elem.attrib.get("side", "NONE"),
                            span_from=span_from,
                            span_to=span_to,
                        )
                    elem.clear()

                elif tag == "Spec" and active_step is None:
                    sname = elem.attrib.get("name", "").strip()
                    if sname:
                        mat = ""
                        eps_r: Optional[float] = None
                        loss_tan: Optional[float] = None
                        spec_thick: Optional[float] = None
                        for child in elem:
                            ctag = strip_ns(child.tag)
                            if ctag == "General":
                                for prop in child:
                                    if strip_ns(prop.tag) == "Property":
                                        ptext = prop.attrib.get("text", "")
                                        if ptext and not mat:
                                            mat = ptext
                            elif ctag == "Dielectric":
                                dtype = child.attrib.get("type", "").strip().upper()
                                for prop in child:
                                    if strip_ns(prop.tag) == "Property":
                                        v = parse_float(prop.attrib.get("value"), -1.0)
                                        if v > 0.0:
                                            if dtype == "DIELECTRIC_CONSTANT":
                                                eps_r = v
                                            elif dtype == "LOSS_TANGENT":
                                                loss_tan = v
                            elif ctag == "Conductor":
                                pass
                            elif ctag == "Thickness":
                                v = parse_float(child.attrib.get("value"), -1.0)
                                if v > 0.0:
                                    spec_thick = v * cad_scale
                        specs[sname] = RawSpec(
                            name=sname,
                            material=mat,
                            epsilon_r=eps_r,
                            loss_tangent=loss_tan,
                            thickness_mm=spec_thick,
                        )
                    elem.clear()

                elif tag == "StackupLayer" and in_stackup:
                    lref = elem.attrib.get("layerOrGroupRef", "").strip()
                    if lref:
                        cur_scale = stackup_group_scale if in_stackup_group else stackup_scale
                        raw_t = elem.attrib.get("thickness")
                        th_mm = parse_float(raw_t, -1.0) * cur_scale if raw_t is not None else None
                        if th_mm is not None and th_mm <= 0.0:
                            th_mm = None
                        seq = int(parse_float(elem.attrib.get("sequence"), float(len(raw_stackup_layers))))
                        spec_ref = ""
                        for child in elem:
                            if strip_ns(child.tag) == "SpecRef":
                                spec_ref = child.attrib.get("id", "")
                                break
                        raw_stackup_layers.append(
                            RawStackupLayer(
                                name=lref,
                                thickness_mm=th_mm,
                                sequence=seq,
                                spec_ref=spec_ref,
                            )
                        )
                elif tag == "StackupGroup" and in_stackup:
                    in_stackup_group = False
                elif tag == "Stackup":
                    in_stackup = False
                    elem.clear()

                elif active_step is not None:
                    if tag == "Datum":
                        active_step.datum = Point2D(
                            parse_float(elem.attrib.get("x"), 0.0) * cad_scale,
                            parse_float(elem.attrib.get("y"), 0.0) * cad_scale,
                        )
                    elif tag == "Profile":
                        outer: Tuple[Point2D, ...] = ()
                        cutouts: List[Tuple[Point2D, ...]] = []
                        for child in elem:
                            ctag = strip_ns(child.tag)
                            if ctag == "Polygon":
                                p = parse_polygon_element(child, scale_to_mm=cad_scale)
                                if p is not None and not outer:
                                    outer = p.points
                            elif ctag == "Contour":
                                p = parse_contour_element(child, scale_to_mm=cad_scale)
                                if p is not None and not outer:
                                    outer = p.points
                                    cutouts.extend(p.cutouts)
                            elif ctag == "Cutout":
                                hole = parse_poly_steps(child, scale_to_mm=cad_scale, close=True)
                                if len(hole) >= 3:
                                    cutouts.append(hole)
                        if outer:
                            active_step.profile = Polygon2D(points=outer, cutouts=tuple(cutouts))
                        elem.clear()

                    elif tag == "Package":
                        pkg = _extract_package_element(
                            elem,
                            cad_scale,
                            line_desc_dict,
                            fill_desc_dict,
                            standard_dict,
                            user_dict,
                        )
                        if pkg.name:
                            active_step.packages[pkg.name] = pkg
                        elem.clear()

                    elif tag == "PadStackDef":
                        pdef = _extract_padstack_def(
                            elem,
                            cad_scale,
                            line_desc_dict,
                            fill_desc_dict,
                            standard_dict,
                            user_dict,
                        )
                        if pdef.name:
                            active_step.padstacks[pdef.name] = pdef
                        elem.clear()

                    elif tag == "Component":
                        comp = _extract_component(elem, cad_scale, bom_map)
                        if comp is not None:
                            active_step.components[comp.refdes] = comp
                        elem.clear()

                    elif tag == "LogicalNet":
                        nname = elem.attrib.get("name", "")
                        if nname:
                            pin_refs = active_step.logical_nets.setdefault(nname, [])
                            for child in elem:
                                if strip_ns(child.tag) == "PinRef":
                                    cref = child.attrib.get("componentRef", "").strip()
                                    pin = child.attrib.get("pin", "").strip()
                                    if cref and pin:
                                        pin_refs.append((cref, pin))
                        elem.clear()

                    elif tag == "PhyNetGroup":
                        group_name = elem.attrib.get("name", "")
                        for pnet in elem:
                            if strip_ns(pnet.tag) == "PhyNet":
                                nname_inner = pnet.attrib.get("name", "") or group_name
                                if nname_inner:
                                    pts_inner = active_step.phy_net_points.setdefault(nname_inner, [])
                                    for pnt in pnet:
                                        if strip_ns(pnt.tag) == "PhyNetPoint":
                                            lref = pnt.attrib.get("layerRef", "")
                                            px = parse_float(pnt.attrib.get("x"), 0.0) * cad_scale
                                            py = parse_float(pnt.attrib.get("y"), 0.0) * cad_scale
                                            pts_inner.append((lref, px, py))
                        elem.clear()

                    elif tag == "StepRepeat":
                        sref = elem.attrib.get("stepRef", "").strip()
                        if sref:
                            active_step.step_repeats.append(
                                _StepRepeatSpec(
                                    step_ref=sref,
                                    x_mm=parse_float(elem.attrib.get("x"), 0.0) * cad_scale,
                                    y_mm=parse_float(elem.attrib.get("y"), 0.0) * cad_scale,
                                    nx=int(parse_float(elem.attrib.get("nx"), 1.0)),
                                    ny=int(parse_float(elem.attrib.get("ny"), 1.0)),
                                    dx_mm=parse_float(elem.attrib.get("dx"), 0.0) * cad_scale,
                                    dy_mm=parse_float(elem.attrib.get("dy"), 0.0) * cad_scale,
                                    rotation_deg=parse_float(elem.attrib.get("angle"), 0.0),
                                    mirror=parse_bool(elem.attrib.get("mirror"), False),
                                )
                            )
                        elem.clear()

                    elif tag == "Set":
                        ldef = layer_defs.get(active_layer_ref)
                        default_pol = ldef.polarity if ldef is not None else "POSITIVE"
                        _extract_set_items(
                            elem,
                            layer_ref=active_layer_ref,
                            default_polarity=default_pol,
                            scale_to_mm=cad_scale,
                            line_desc_dict=line_desc_dict,
                            fill_desc_dict=fill_desc_dict,
                            standard_dict=standard_dict,
                            user_dict=user_dict,
                            step=active_step,
                        )
                        elem.clear()

                    elif tag == "LayerFeature":
                        active_layer_ref = ""
                        elem.clear()

                    elif tag == "Step":
                        active_step = None
    except ET.ParseError as exc:
        raise ValueError(f"Malformed IPC-2581 XML in {source_path!r}: {exc}") from exc

    if not steps:
        raise ValueError(f"No <Step> element found in IPC-2581 file {source_path!r}.")

    # Choose primary Step
    primary_name = ""
    for candidate in preferred_step_names:
        if candidate in steps:
            primary_name = candidate
            break
    if not primary_name:
        for sname, sbuf in steps.items():
            if sbuf.step_type.upper() == "BOARD" or sbuf.profile is not None:
                primary_name = sname
                break
    if not primary_name:
        primary_name = max(
            steps.keys(),
            key=lambda k: len(steps[k].raw_pads) + len(steps[k].raw_features),
        )

    step = _expand_step_repeats(primary_name, steps, visited=set())

    # Resolve stackup
    stackup = resolve_stackup(
        stackup_name=stackup_name,
        raw_layers=raw_stackup_layers,
        layer_defs=layer_defs,
        specs=specs,
        overall_thickness_mm=stackup_overall_thick_mm,
        where_measured=stackup_where_measured,
    )
    copper_names = [c.name for c in stackup.copper_layers]
    copper_set = set(copper_names)

    # Resolve any deferred dictionary refs inside packages, padstacks, raw_pads, raw_features
    for pkg in step.packages.values():
        for pin in pkg.pins.values():
            pin.primitive = _resolve_primitive_ref(pin.primitive, standard_dict, user_dict)
    for pdef in step.padstacks.values():
        for ppad in pdef.pads:
            ppad.primitive = _resolve_primitive_ref(ppad.primitive, standard_dict, user_dict)

    # Pin -> net lookup from LogicalNet
    pin_to_net: Dict[Tuple[str, str], str] = {}
    for nname, prefs in step.logical_nets.items():
        for cref, pin in prefs:
            pin_to_net[(cref, pin)] = nname

    # Index holes & slots from DRILL / ROUT layers
    non_via_hole_index: Dict[Tuple[int, int], List[_RawHoleItem]] = {}
    via_hole_items: List[_RawHoleItem] = []
    other_hole_items: List[_RawHoleItem] = []

    for h in step.raw_holes:
        h_net = h.net_name
        if h.plating_status == "VIA":
            via_hole_items.append(h)
        else:
            other_hole_items.append(h)
            key = (int(round(h.x_mm * 200.0)), int(round(h.y_mm * 200.0)))  # 5 um bucket
            non_via_hole_index.setdefault(key, []).append(h)

    def _find_matching_hole(x_mm: float, y_mm: float, padstack_ref: str) -> Optional[_RawHoleItem]:
        bx = int(round(x_mm * 200.0))
        by = int(round(y_mm * 200.0))
        best: Optional[_RawHoleItem] = None
        best_d2 = 0.01 * 0.01
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for cand in non_via_hole_index.get((bx + dx, by + dy), ()):
                    d2 = (cand.x_mm - x_mm) ** 2 + (cand.y_mm - y_mm) ** 2
                    if d2 <= best_d2:
                        if padstack_ref and cand.padstack_def_ref and cand.padstack_def_ref == padstack_ref:
                            return cand
                        best = cand
                        best_d2 = d2
        return best

    def _resolve_hole_layers(h: _RawHoleItem) -> Tuple[Tuple[str, ...], Optional[str], Optional[str]]:
        ld = layer_defs.get(h.layer_ref)
        if ld is not None and (ld.span_from or ld.span_to):
            span = resolve_layer_span(ld.span_from, ld.span_to, copper_names)
            return span, ld.span_from, ld.span_to
        if h.padstack_def_ref and h.padstack_def_ref in step.padstacks:
            pdef = step.padstacks[h.padstack_def_ref]
            cu_layers = [pp.layer_ref for pp in pdef.pads if pp.layer_ref in copper_set]
            if cu_layers:
                # Preserve stackup order
                cu_set = set(cu_layers)
                ordered = tuple(c for c in copper_names if c in cu_set)
                if ordered:
                    return ordered, ordered[0], ordered[-1]
        return tuple(copper_names), (copper_names[0] if copper_names else None), (copper_names[-1] if copper_names else None)

    # Separate conductor pads into via annular pads vs component/standalone pads
    via_pad_map: Dict[Tuple[int, int], List[Tuple[str, float, str]]] = {}
    comp_raw_pads: List[_RawPad] = []

    for rp in step.raw_pads:
        # Filter out non-conductor pads (solder mask, solder paste, silkscreen)
        ld = layer_defs.get(rp.layer_ref)
        if not is_conductor_layer(ld, rp.layer_ref) and rp.layer_ref not in copper_set:
            continue

        rp.primitive = _resolve_primitive_ref(rp.primitive, standard_dict, user_dict)

        # Resolve missing pad location from Component + Package/Pin if needed
        if rp.location is None and rp.component_ref and rp.component_ref in step.components:
            comp = step.components[rp.component_ref]
            pkg = step.packages.get(comp.package_ref)
            if pkg is not None and rp.pin in pkg.pins:
                ppin = pkg.pins[rp.pin]
                comp_xf = Transform2D(
                    x_offset_mm=comp.x_mm,
                    y_offset_mm=comp.y_mm,
                    rotation_deg=comp.rotation_deg,
                    mirror=comp.mirror,
                )
                rp.location = apply_xform_to_point(ppin.location, comp_xf)
                rp.xform = compose_xforms(comp_xf, ppin.xform)
                if rp.primitive is None:
                    rp.primitive = ppin.primitive
            else:
                rp.location = Point2D(comp.x_mm, comp.y_mm)

        if rp.location is None:
            rp.location = Point2D(0.0, 0.0)

        # Fallback primitive from PadStackDef if inline/ref omitted
        if rp.primitive is None and rp.padstack_def_ref in step.padstacks:
            pdef = step.padstacks[rp.padstack_def_ref]
            for pp in pdef.pads:
                if pp.layer_ref == rp.layer_ref and pp.primitive is not None:
                    rp.primitive = pp.primitive
                    break
            if rp.primitive is None and pdef.pads:
                rp.primitive = pdef.pads[0].primitive

        if not rp.net_name and rp.component_ref and rp.pin:
            rp.net_name = pin_to_net.get((rp.component_ref, rp.pin), "")

        if rp.pad_usage == "VIA" and not rp.component_ref and not rp.pin:
            key = (int(round(rp.location.x_mm * 200.0)), int(round(rp.location.y_mm * 200.0)))
            diam = _primitive_outer_diameter_mm(rp.primitive)
            via_pad_map.setdefault(key, []).append((rp.layer_ref, diam, rp.net_name))
        else:
            comp_raw_pads.append(rp)

    # Consolidate component/standalone pads across copper layers (for PTH/multilayer pads)
    grouped_pads: Dict[Tuple[object, ...], List[_RawPad]] = {}
    group_order: List[Tuple[object, ...]] = []

    for idx, rp in enumerate(comp_raw_pads):
        assert rp.location is not None
        pdef = step.padstacks.get(rp.padstack_def_ref)
        matched_hole = _find_matching_hole(rp.location.x_mm, rp.location.y_mm, rp.padstack_def_ref)
        has_hole = matched_hole is not None or (pdef is not None and len(pdef.holes) > 0)

        if has_hole and rp.component_ref and rp.pin:
            gkey: Tuple[object, ...] = (
                "PTH",
                rp.component_ref,
                rp.pin,
                int(round(rp.location.x_mm * 1000.0)),
                int(round(rp.location.y_mm * 1000.0)),
                rp.padstack_def_ref,
            )
        elif has_hole and rp.padstack_def_ref:
            gkey = (
                "HOLE_PAD",
                int(round(rp.location.x_mm * 1000.0)),
                int(round(rp.location.y_mm * 1000.0)),
                rp.padstack_def_ref,
            )
        else:
            gkey = ("SINGLE", idx)

        if gkey not in grouped_pads:
            grouped_pads[gkey] = []
            group_order.append(gkey)
        grouped_pads[gkey].append(rp)

    pads_out: List[IPC2581Pad] = []
    claimed_holes: Set[int] = set()

    copper_rank = {name: i for i, name in enumerate(copper_names)}

    for gkey in group_order:
        items = grouped_pads[gkey]
        rep = items[0]
        assert rep.location is not None
        pdef = step.padstacks.get(rep.padstack_def_ref)
        matched_hole = _find_matching_hole(rep.location.x_mm, rep.location.y_mm, rep.padstack_def_ref)

        drill_x = 0.0
        drill_y = 0.0
        plating = ""
        hole_layers: Tuple[str, ...] = ()
        hole_rot = 0.0

        if matched_hole is not None:
            drill_x = matched_hole.drill_x_mm
            drill_y = matched_hole.drill_y_mm
            plating = matched_hole.plating_status
            hole_layers, _, _ = _resolve_hole_layers(matched_hole)
            hole_rot = matched_hole.rotation_deg
            claimed_holes.add(id(matched_hole))
        elif pdef is not None and pdef.holes:
            h0 = pdef.holes[0]
            drill_x = h0.diameter_mm
            drill_y = h0.drill_y_mm
            plating = h0.plating_status

        per_layer_shapes: Dict[str, PrimitiveShape] = {}
        seen_layers: List[str] = []
        for it in items:
            if it.layer_ref not in seen_layers:
                seen_layers.append(it.layer_ref)
            if it.primitive is not None and it.layer_ref not in per_layer_shapes:
                per_layer_shapes[it.layer_ref] = it.primitive

        if plating == "PLATED" and hole_layers:
            # PTH occupies all layers in its drill span
            layer_refs = hole_layers
        else:
            layer_refs = tuple(sorted(seen_layers, key=lambda n: copper_rank.get(n, 999)))

        prim = rep.primitive
        w_mm, h_mm = _shape_dimensions_mm(prim)
        shape_kind = prim.kind if prim is not None else "RECT_CENTER"
        corner_rad = prim.corner_radius_mm if prim is not None else 0.0
        chamfer_ratio = prim.chamfer_ratio if prim is not None else 0.0
        chamfer_pos = prim.chamfer_positions if prim is not None else 0

        # Apply Center offset (e.g. RectCorner) into board coordinates
        cx_mm = rep.location.x_mm
        cy_mm = rep.location.y_mm
        if prim is not None and (prim.center_offset_mm.x_mm != 0.0 or prim.center_offset_mm.y_mm != 0.0):
            shifted = apply_xform_to_point(prim.center_offset_mm, rep.xform, rep.location)
            cx_mm, cy_mm = shifted.x_mm, shifted.y_mm

        custom_poly: Optional[Polygon2D] = None
        if prim is not None and prim.polygon is not None:
            custom_poly = apply_xform_to_polygon(prim.polygon, rep.xform, rep.location)

        net_name = next((it.net_name for it in items if it.net_name), "")
        if not net_name and matched_hole is not None:
            net_name = matched_hole.net_name

        rot_deg = rep.xform.rotation_deg
        if matched_hole is not None and matched_hole.is_slot and drill_x != drill_y:
            rel_rad = math.radians(hole_rot - rot_deg)
            if abs(math.cos(rel_rad)) < abs(math.sin(rel_rad)):
                drill_x, drill_y = drill_y, drill_x

        pads_out.append(
            IPC2581Pad(
                component_ref=rep.component_ref,
                pin=rep.pin,
                net_name=net_name,
                layer_refs=layer_refs,
                x_mm=cx_mm,
                y_mm=cy_mm,
                rotation_deg=rot_deg,
                mirror=rep.xform.mirror,
                shape=shape_kind,
                width_mm=w_mm,
                height_mm=h_mm,
                corner_radius_mm=corner_rad,
                chamfer_ratio=chamfer_ratio,
                chamfer_positions=chamfer_pos,
                custom_polygon=custom_poly,
                drill_x_mm=drill_x,
                drill_y_mm=drill_y,
                usage=rep.pad_usage,
                plating_status=plating,
                padstack_def_ref=rep.padstack_def_ref,
                polarity=rep.polarity,
                primitive=prim,
                per_layer_shapes=per_layer_shapes,
            )
        )

    # Build consolidated vias
    vias_out: List[IPC2581ViaOrHole] = []
    matched_via_pad_keys: Set[Tuple[int, int]] = set()

    for vh in via_hole_items:
        span_layers, s_from, s_to = _resolve_hole_layers(vh)
        key = (int(round(vh.x_mm * 200.0)), int(round(vh.y_mm * 200.0)))
        per_layer_diams: Dict[str, float] = {}
        net_name = vh.net_name

        # Check PadStackDef pads first
        if vh.padstack_def_ref and vh.padstack_def_ref in step.padstacks:
            for pp in step.padstacks[vh.padstack_def_ref].pads:
                if pp.layer_ref in copper_set:
                    d = _primitive_outer_diameter_mm(pp.primitive)
                    if d > 0.0:
                        per_layer_diams[pp.layer_ref] = d

        # Overlay explicit LayerFeature via pads at the same coordinate
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                cand_key = (key[0] + dx, key[1] + dy)
                if cand_key in via_pad_map:
                    matched_via_pad_keys.add(cand_key)
                    for lref, d, pnet in via_pad_map[cand_key]:
                        if d > 0.0:
                            per_layer_diams[lref] = d
                        if not net_name and pnet:
                            net_name = pnet

        outer_d = max(per_layer_diams.values(), default=0.0)
        if outer_d <= 0.0:
            outer_d = vh.drill_x_mm

        vias_out.append(
            IPC2581ViaOrHole(
                name=vh.name,
                x_mm=vh.x_mm,
                y_mm=vh.y_mm,
                drill_x_mm=vh.drill_x_mm,
                drill_y_mm=vh.drill_y_mm,
                outer_diameter_mm=outer_d,
                plating_status="VIA",
                layer_refs=span_layers,
                span_from=s_from,
                span_to=s_to,
                net_name=net_name,
                rotation_deg=vh.rotation_deg,
                is_slot=vh.is_slot,
                padstack_def_ref=vh.padstack_def_ref,
                per_layer_diameters_mm=per_layer_diams,
            )
        )

    # Synthesize vias from orphan <Pad padUsage="VIA"> if a file omitted <Hole platingStatus="VIA">
    for vkey, entries in via_pad_map.items():
        if vkey in matched_via_pad_keys:
            continue
        x_mm = vkey[0] / 200.0
        y_mm = vkey[1] / 200.0
        per_layer_diams = {lref: d for lref, d, _ in entries if d > 0.0}
        ordered = tuple(c for c in copper_names if c in per_layer_diams) or tuple(lref for lref, _, _ in entries)
        outer_d = max(per_layer_diams.values(), default=0.0)
        net_name = next((n for _, _, n in entries if n), "")
        vias_out.append(
            IPC2581ViaOrHole(
                x_mm=x_mm,
                y_mm=y_mm,
                drill_x_mm=0.5 * outer_d,
                drill_y_mm=0.5 * outer_d,
                outer_diameter_mm=outer_d,
                plating_status="VIA",
                layer_refs=ordered,
                span_from=ordered[0] if ordered else None,
                span_to=ordered[-1] if ordered else None,
                net_name=net_name,
                per_layer_diameters_mm=per_layer_diams,
            )
        )

    # Build non-via holes list (both PLATED and NONPLATED, linked to component_ref/pin if claimed)
    pad_link_by_hole_id: Dict[int, Tuple[str, str, str]] = {}
    for pad in pads_out:
        if pad.drill_x_mm > 0.0:
            mh = _find_matching_hole(pad.x_mm, pad.y_mm, pad.padstack_def_ref)
            if mh is not None:
                pad_link_by_hole_id[id(mh)] = (pad.component_ref, pad.pin, pad.net_name)

    holes_out: List[IPC2581ViaOrHole] = []
    for oh in other_hole_items:
        span_layers, s_from, s_to = _resolve_hole_layers(oh)
        per_layer_diams = {}
        if oh.padstack_def_ref and oh.padstack_def_ref in step.padstacks:
            for pp in step.padstacks[oh.padstack_def_ref].pads:
                if pp.layer_ref in copper_set:
                    d = _primitive_outer_diameter_mm(pp.primitive)
                    if d > 0.0:
                        per_layer_diams[pp.layer_ref] = d
        outer_d = max(per_layer_diams.values(), default=0.0)
        cref, pin, pnet = pad_link_by_hole_id.get(id(oh), ("", "", ""))
        holes_out.append(
            IPC2581ViaOrHole(
                name=oh.name,
                x_mm=oh.x_mm,
                y_mm=oh.y_mm,
                drill_x_mm=oh.drill_x_mm,
                drill_y_mm=oh.drill_y_mm,
                outer_diameter_mm=outer_d,
                plating_status=oh.plating_status,
                layer_refs=span_layers,
                span_from=s_from,
                span_to=s_to,
                net_name=oh.net_name or pnet,
                rotation_deg=oh.rotation_deg,
                is_slot=oh.is_slot,
                padstack_def_ref=oh.padstack_def_ref,
                component_ref=cref,
                pin=pin,
                per_layer_diameters_mm=per_layer_diams,
            )
        )

    # Process Features on conductor vs documentation/Eco1/outline layers
    traces_out: List[IPC2581Trace] = []
    arcs_out: List[IPC2581Arc] = []
    zones_out: List[IPC2581Zone] = []
    doc_shapes_out: List[IPC2581DocumentShape] = []

    for feat in step.raw_features:
        resolved = _resolve_primitive_ref(feat.shape, standard_dict, user_dict)
        if resolved is None:
            continue
        ld = layer_defs.get(feat.layer_ref)
        if is_conductor_layer(ld, feat.layer_ref) or feat.layer_ref in copper_set:
            _emit_conductor_feature(
                resolved,
                feat.location,
                feat.xform,
                layer_ref=feat.layer_ref,
                net_name=feat.net_name,
                polarity=feat.polarity,
                geometry_usage=feat.geometry_usage,
                traces=traces_out,
                arcs=arcs_out,
                zones=zones_out,
            )
        else:
            _emit_document_shapes(
                resolved,
                feat.location,
                feat.xform,
                layer_ref=feat.layer_ref,
                out_shapes=doc_shapes_out,
            )

    eco1_shapes_out = [
        s for s in doc_shapes_out if is_eco1_layer(layer_defs.get(s.layer_ref), s.layer_ref)
    ]

    # Consolidate nets
    all_net_names: List[str] = []
    seen_nets: Set[str] = set()

    def _register_net(n: str) -> None:
        if n and n not in seen_nets:
            seen_nets.add(n)
            all_net_names.append(n)

    for n in step.logical_nets:
        _register_net(n)
    for n in step.phy_net_points:
        _register_net(n)
    for p in pads_out:
        _register_net(p.net_name)
    for t in traces_out:
        _register_net(t.net_name)
    for a in arcs_out:
        _register_net(a.net_name)
    for v in vias_out:
        _register_net(v.net_name)
    for z in zones_out:
        _register_net(z.net_name)

    nets_out: Dict[str, IPC2581Net] = {}
    for code, nname in enumerate(all_net_names, start=1):
        prefs = tuple(step.logical_nets.get(nname, ()))
        ppts = tuple(step.phy_net_points.get(nname, ()))
        nets_out[nname] = IPC2581Net(
            name=nname,
            net_code=code,
            pin_refs=prefs,
            phy_net_points=ppts,
        )

    # Board outline and bounding box
    board_outline = step.profile
    if board_outline is None:
        board_outline = _synthesize_outline_from_doc_shapes(doc_shapes_out, layer_defs)

    board_bbox = board_outline.bbox if board_outline is not None else None
    if board_bbox is None:
        pts_for_bb: List[Point2D] = []
        for p in pads_out:
            pts_for_bb.append(Point2D(p.x_mm - 0.5 * p.width_mm, p.y_mm - 0.5 * p.height_mm))
            pts_for_bb.append(Point2D(p.x_mm + 0.5 * p.width_mm, p.y_mm + 0.5 * p.height_mm))
        for t in traces_out:
            pts_for_bb.extend((t.start, t.end))
        for a in arcs_out:
            pts_for_bb.extend((a.start, a.mid, a.end))
        for v in vias_out:
            pts_for_bb.append(Point2D(v.x_mm, v.y_mm))
        for z in zones_out:
            pts_for_bb.append(Point2D(z.bbox.x_min_mm, z.bbox.y_min_mm))
            pts_for_bb.append(Point2D(z.bbox.x_max_mm, z.bbox.y_max_mm))
        board_bbox = BoundingBox.from_points(pts_for_bb)

    return IPC2581Document(
        source_path=source_path,
        revision=revision,
        units_original=cad_units,
        step_name=step.name,
        datum=step.datum,
        stackup=stackup,
        layers=layer_defs,
        board_outline=board_outline,
        board_bbox=board_bbox,
        components=step.components,
        pads=tuple(pads_out),
        traces=tuple(traces_out),
        arcs=tuple(arcs_out),
        vias=tuple(vias_out),
        holes=tuple(holes_out),
        zones=tuple(zones_out),
        document_shapes=tuple(doc_shapes_out),
        eco1_shapes=tuple(eco1_shapes_out),
        nets=nets_out,
    )
