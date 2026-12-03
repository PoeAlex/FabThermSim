"""Data models for parsed IPC-2581 PCB documents.

All coordinates and linear dimensions in these dataclasses are normalized to
**millimeters (mm)** in the native IPC-2581 **Y-up** right-handed coordinate
system (``+X`` right, ``+Y`` up, positive angles counter-clockwise).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


@dataclass(frozen=True)
class Point2D:
    """Two-dimensional point in millimeters (IPC-2581 Y-up).

    Parameters
    ----------
    x_mm : float
        X coordinate in millimeters.
    y_mm : float
        Y coordinate in millimeters.
    """

    x_mm: float
    y_mm: float


@dataclass(frozen=True)
class BoundingBox:
    """Axis-aligned 2D bounding box in millimeters (IPC-2581 Y-up).

    Parameters
    ----------
    x_min_mm : float
        Minimum X coordinate in millimeters.
    y_min_mm : float
        Minimum Y coordinate in millimeters.
    x_max_mm : float
        Maximum X coordinate in millimeters.
    y_max_mm : float
        Maximum Y coordinate in millimeters.
    """

    x_min_mm: float
    y_min_mm: float
    x_max_mm: float
    y_max_mm: float

    @property
    def width_mm(self) -> float:
        """Return box width in millimeters."""
        return max(0.0, self.x_max_mm - self.x_min_mm)

    @property
    def height_mm(self) -> float:
        """Return box height in millimeters."""
        return max(0.0, self.y_max_mm - self.y_min_mm)

    @property
    def center_x_mm(self) -> float:
        """Return box center X coordinate in millimeters."""
        return 0.5 * (self.x_min_mm + self.x_max_mm)

    @property
    def center_y_mm(self) -> float:
        """Return box center Y coordinate in millimeters."""
        return 0.5 * (self.y_min_mm + self.y_max_mm)

    @classmethod
    def from_points(cls, points: Tuple[Point2D, ...] | List[Point2D]) -> Optional["BoundingBox"]:
        """Compute bounding box from a sequence of 2D points.

        Parameters
        ----------
        points : sequence of Point2D
            Input vertices.

        Returns
        -------
        BoundingBox or None
            Bounding box enclosing all points, or ``None`` if empty.
        """
        if not points:
            return None
        xs = [p.x_mm for p in points]
        ys = [p.y_mm for p in points]
        return cls(min(xs), min(ys), max(xs), max(ys))

    def union(self, other: Optional["BoundingBox"]) -> "BoundingBox":
        """Return the bounding box enclosing both ``self`` and ``other``."""
        if other is None:
            return self
        return BoundingBox(
            min(self.x_min_mm, other.x_min_mm),
            min(self.y_min_mm, other.y_min_mm),
            max(self.x_max_mm, other.x_max_mm),
            max(self.y_max_mm, other.y_max_mm),
        )


@dataclass(frozen=True)
class Polygon2D:
    """Closed 2D polygon with optional cutout hole rings in millimeters.

    Parameters
    ----------
    points : tuple of Point2D
        Outer boundary vertices in millimeters.
    cutouts : tuple of tuple of Point2D, optional
        Zero or more inner cutout (hole) polygon rings in millimeters.
    """

    points: Tuple[Point2D, ...]
    cutouts: Tuple[Tuple[Point2D, ...], ...] = ()

    @property
    def bbox(self) -> Optional[BoundingBox]:
        """Return bounding box of the outer polygon ring."""
        return BoundingBox.from_points(self.points)


@dataclass(frozen=True)
class Transform2D:
    """2D affine transform extracted from an IPC-2581 ``<Xform>`` element.

    Parameters
    ----------
    x_offset_mm : float, optional
        Translation along X in millimeters.
    y_offset_mm : float, optional
        Translation along Y in millimeters.
    rotation_deg : float, optional
        Counter-clockwise rotation in degrees (Y-up).
    mirror : bool, optional
        Mirror across the local Y axis (``x -> -x``) prior to rotation.
    scale : float, optional
        Uniform scale factor.
    """

    x_offset_mm: float = 0.0
    y_offset_mm: float = 0.0
    rotation_deg: float = 0.0
    mirror: bool = False
    scale: float = 1.0

    @property
    def is_identity(self) -> bool:
        """Return True if this transform has no translation, rotation, mirror, or scale."""
        return (
            self.x_offset_mm == 0.0
            and self.y_offset_mm == 0.0
            and self.rotation_deg == 0.0
            and not self.mirror
            and self.scale == 1.0
        )


@dataclass(frozen=True)
class PrimitiveShape:
    """Normalized IPC-2581 dictionary or inline primitive geometry in millimeters.

    Parameters
    ----------
    kind : str
        Normalized primitive type (``"CIRCLE"``, ``"RECT_CENTER"``,
        ``"RECT_CORNER"``, ``"RECT_ROUND"``, ``"RECT_CHAMFER"``, ``"OVAL"``,
        ``"DONUT"``, ``"DIAMOND"``, ``"OCTAGON"``, ``"POLYGON"``, ``"CONTOUR"``,
        ``"THERMAL"``, ``"BUTTERFLY"``, ``"LINE"``, ``"ARC"``, ``"POLYLINE"``,
        ``"USER_SPECIAL"``).
    width_mm : float, optional
        Feature width in millimeters.
    height_mm : float, optional
        Feature height in millimeters.
    diameter_mm : float, optional
        Outer diameter in millimeters for circular/donut/thermal primitives.
    inner_diameter_mm : float, optional
        Inner diameter in millimeters for donut/thermal primitives.
    corner_radius_mm : float, optional
        Corner radius in millimeters for ``RECT_ROUND``.
    chamfer_ratio : float, optional
        Normalized chamfer ratio in ``[0.0, 0.5]`` for ``RECT_CHAMFER``.
    chamfer_mm : float, optional
        Absolute chamfer dimension in millimeters for ``RECT_CHAMFER``.
    chamfer_positions : int, optional
        Corner bitmask in Y-up convention: bit 0 (1)=upperLeft,
        bit 1 (2)=upperRight, bit 2 (4)=lowerLeft, bit 3 (8)=lowerRight.
    round_upper_left : bool, optional
        Whether upper-left corner is rounded in ``RECT_ROUND``.
    round_upper_right : bool, optional
        Whether upper-right corner is rounded in ``RECT_ROUND``.
    round_lower_left : bool, optional
        Whether lower-left corner is rounded in ``RECT_ROUND``.
    round_lower_right : bool, optional
        Whether lower-right corner is rounded in ``RECT_ROUND``.
    chamfer_upper_left : bool, optional
        Whether upper-left corner is chamfered in ``RECT_CHAMFER``.
    chamfer_upper_right : bool, optional
        Whether upper-right corner is chamfered in ``RECT_CHAMFER``.
    chamfer_lower_left : bool, optional
        Whether lower-left corner is chamfered in ``RECT_CHAMFER``.
    chamfer_lower_right : bool, optional
        Whether lower-right corner is chamfered in ``RECT_CHAMFER``.
    center_offset_mm : Point2D, optional
        Local center offset (e.g., for off-center ``RectCorner``).
    line_width_mm : float, optional
        Stroke width in millimeters.
    filled : bool, optional
        True if solid/filled; False when ``FillDesc/@fillProperty == "HOLLOW"``.
    polygon : Polygon2D or None, optional
        Polygon geometry when the shape is polygonal or discretized.
    polyline : tuple of Point2D, optional
        Open polyline vertices when ``kind == "POLYLINE"``.
    start : Point2D or None, optional
        Start point for ``LINE`` or ``ARC``.
    end : Point2D or None, optional
        End point for ``LINE`` or ``ARC``.
    center : Point2D or None, optional
        Center point for ``ARC``.
    clockwise : bool, optional
        Arc sweep direction in Y-up coordinates.
    spoke_count : int, optional
        Number of thermal spokes for ``THERMAL``.
    spoke_width_mm : float, optional
        Spoke gap/width in millimeters for ``THERMAL``.
    spoke_angle_deg : float, optional
        Initial spoke angle in degrees for ``THERMAL``.
    sub_shapes : tuple, optional
        Child shapes inside a ``USER_SPECIAL`` composite.
    raw_id : str, optional
        Dictionary entry ID if originating from ``DictionaryStandard`` or
        ``DictionaryUser``.
    """

    kind: str
    width_mm: float = 0.0
    height_mm: float = 0.0
    diameter_mm: float = 0.0
    inner_diameter_mm: float = 0.0
    corner_radius_mm: float = 0.0
    chamfer_ratio: float = 0.0
    chamfer_mm: float = 0.0
    chamfer_positions: int = 0
    round_upper_left: bool = True
    round_upper_right: bool = True
    round_lower_left: bool = True
    round_lower_right: bool = True
    chamfer_upper_left: bool = False
    chamfer_upper_right: bool = False
    chamfer_lower_left: bool = False
    chamfer_lower_right: bool = False
    center_offset_mm: Point2D = field(default_factory=lambda: Point2D(0.0, 0.0))
    line_width_mm: float = 0.0
    filled: bool = True
    polygon: Optional[Polygon2D] = None
    polyline: Tuple[Point2D, ...] = ()
    start: Optional[Point2D] = None
    end: Optional[Point2D] = None
    center: Optional[Point2D] = None
    clockwise: bool = False
    spoke_count: int = 4
    spoke_width_mm: float = 0.0
    spoke_angle_deg: float = 0.0
    sub_shapes: Tuple[Tuple[Point2D, Transform2D, "PrimitiveShape"], ...] = ()
    raw_id: str = ""


@dataclass(frozen=True)
class IPC2581LayerDef:
    """Layer declaration from ``<CadData>/<Layer>``.

    Parameters
    ----------
    name : str
        Layer name (e.g., ``"F.Cu"``, ``"In1.Cu"``, ``"B.Cu"``, ``"User.Eco1"``).
    layer_function : str
        IPC-2581 layer function (e.g., ``"CONDUCTOR"``, ``"DIELPREG"``,
        ``"DIELCORE"``, ``"DRILL"``, ``"ROUT"``, ``"BOARD_OUTLINE"``,
        ``"DOCUMENT"``).
    polarity : str, optional
        ``"POSITIVE"`` or ``"NEGATIVE"``.
    side : str, optional
        ``"TOP"``, ``"BOTTOM"``, ``"INTERNAL"``, ``"ALL"``, or ``"NONE"``.
    span_from : str or None, optional
        Starting layer name from ``<Span fromLayer="...">``.
    span_to : str or None, optional
        Ending layer name from ``<Span toLayer="...">``.
    """

    name: str
    layer_function: str
    polarity: str = "POSITIVE"
    side: str = "NONE"
    span_from: Optional[str] = None
    span_to: Optional[str] = None


@dataclass(frozen=True)
class IPC2581CopperLayer:
    """Ordered copper layer entry in the PCB stackup (top to bottom).

    Parameters
    ----------
    order : int
        Zero-based copper layer index from top (0) to bottom (N-1).
    name : str
        Copper layer name (e.g., ``"F.Cu"``).
    thickness_mm : float or None
        Copper thickness in millimeters, or ``None`` if omitted in the file.
    side : str
        ``"TOP"``, ``"INTERNAL"``, or ``"BOTTOM"``.
    polarity : str, optional
        ``"POSITIVE"`` or ``"NEGATIVE"``.
    sequence : int, optional
        Sequence number within the full stackup.
    spec_ref : str, optional
        Referenced ``<Spec>`` ID, if any.
    """

    order: int
    name: str
    thickness_mm: Optional[float]
    side: str
    polarity: str = "POSITIVE"
    sequence: int = 0
    spec_ref: str = ""


@dataclass(frozen=True)
class IPC2581DielectricLayer:
    """Dielectric layer entry in the PCB stackup.

    Parameters
    ----------
    order : int
        Zero-based dielectric index in stackup order.
    name : str
        Dielectric layer name.
    layer_type : str
        Normalized type (``"prepreg"``, ``"core"``, or ``"dielectric"``).
    thickness_mm : float or None
        Dielectric thickness in millimeters, or ``None`` if omitted.
    epsilon_r : float or None, optional
        Relative permittivity from referenced ``<Spec>``, if available.
    loss_tangent : float or None, optional
        Dielectric loss tangent from referenced ``<Spec>``, if available.
    material : str, optional
        Material description if available.
    sequence : int, optional
        Sequence number within the full stackup.
    """

    order: int
    name: str
    layer_type: str
    thickness_mm: Optional[float]
    epsilon_r: Optional[float] = None
    loss_tangent: Optional[float] = None
    material: str = ""
    sequence: int = 0


@dataclass(frozen=True)
class IPC2581Stackup:
    """Complete PCB stackup model in millimeters.

    Parameters
    ----------
    name : str, optional
        Stackup identifier.
    copper_layers : tuple of IPC2581CopperLayer
        Copper layers ordered top to bottom.
    dielectric_layers : tuple of IPC2581DielectricLayer
        Dielectric layers ordered top to bottom.
    dielectric_gaps_mm : tuple of float
        Total dielectric thickness between adjacent copper layers
        (length ``max(0, len(copper_layers) - 1)``).
    board_thickness_mm : float or None
        Effective PCB laminate/copper thickness in millimeters (solder mask
        excluded when ``where_measured == "MASK"`` and mask thickness is known).
    overall_thickness_mm : float or None
        Raw ``overallThickness`` attribute from ``<Stackup>``, if present.
    where_measured : str, optional
        IPC-2581 ``whereMeasured`` attribute (e.g., ``"MASK"``, ``"METAL"``).
    thickness_fallback_used : bool, optional
        True if any copper or dielectric thickness had to be inferred/defaulted.
    """

    name: str = ""
    copper_layers: Tuple[IPC2581CopperLayer, ...] = ()
    dielectric_layers: Tuple[IPC2581DielectricLayer, ...] = ()
    dielectric_gaps_mm: Tuple[float, ...] = ()
    board_thickness_mm: Optional[float] = None
    overall_thickness_mm: Optional[float] = None
    where_measured: str = ""
    thickness_fallback_used: bool = False

    def to_stackup_dict(self) -> Dict[str, object]:
        """Convert to a dictionary matching upstream ``stackup_parser`` structure."""
        return {
            "board_thickness_mm": self.board_thickness_mm,
            "overall_thickness_mm": self.overall_thickness_mm,
            "copper": [
                {
                    "order": layer.order,
                    "name": layer.name,
                    "thickness_mm": layer.thickness_mm,
                    "side": layer.side,
                    "polarity": layer.polarity,
                }
                for layer in self.copper_layers
            ],
            "dielectrics": [
                {
                    "order": layer.order,
                    "name": layer.name,
                    "type": layer.layer_type,
                    "thickness_mm": layer.thickness_mm,
                }
                for layer in self.dielectric_layers
            ],
            "dielectric_gaps_mm": list(self.dielectric_gaps_mm),
            "thickness_fallback_used": self.thickness_fallback_used,
        }


@dataclass(frozen=True)
class IPC2581Component:
    """Placed PCB component instance.

    Parameters
    ----------
    refdes : str
        Component reference designator (e.g., ``"U1"``).
    value : str, optional
        Component value (e.g., ``"L9960T"``, ``"100nF"``).
    part : str, optional
        Part/footprint identifier from ``@part`` or BOM.
    package_ref : str, optional
        Referenced ``<Package>`` name.
    layer_ref : str, optional
        Mounting copper layer (e.g., ``"F.Cu"`` or ``"B.Cu"``).
    x_mm : float, optional
        Component origin X in millimeters (Y-up).
    y_mm : float, optional
        Component origin Y in millimeters (Y-up).
    rotation_deg : float, optional
        Component rotation in degrees (CCW in Y-up).
    mirror : bool, optional
        True if mirrored.
    mount_type : str, optional
        ``"SMT"``, ``"THMT"``, or ``"OTHER"``.
    populate : bool, optional
        Whether the component is populated in the BOM.
    """

    refdes: str
    value: str = ""
    part: str = ""
    package_ref: str = ""
    layer_ref: str = ""
    x_mm: float = 0.0
    y_mm: float = 0.0
    rotation_deg: float = 0.0
    mirror: bool = False
    mount_type: str = ""
    populate: bool = True


@dataclass(frozen=True)
class IPC2581Pad:
    """Copper pad instance in millimeters (IPC-2581 Y-up).

    Parameters
    ----------
    component_ref : str
        Parent component reference designator (e.g., ``"U1"``), or ``""``.
    pin : str
        Pin identifier (e.g., ``"37"``, ``"A9"``), or ``""``.
    net_name : str, optional
        Electrical net name, or ``""`` if unconnected.
    layer_refs : tuple of str, optional
        Conductor layer names occupied by this pad.
    x_mm : float, optional
        Pad center X coordinate in millimeters (Y-up).
    y_mm : float, optional
        Pad center Y coordinate in millimeters (Y-up).
    rotation_deg : float, optional
        Counter-clockwise pad rotation in degrees (Y-up).
    mirror : bool, optional
        True if pad transform specifies mirroring.
    shape : str, optional
        Normalized shape kind (``"CIRCLE"``, ``"RECT_CENTER"``, ``"RECT_ROUND"``,
        ``"RECT_CHAMFER"``, ``"OVAL"``, ``"POLYGON"``, etc.).
    width_mm : float, optional
        Pad width in millimeters before rotation.
    height_mm : float, optional
        Pad height in millimeters before rotation.
    corner_radius_mm : float, optional
        Corner radius in millimeters for rounded rectangles.
    chamfer_ratio : float, optional
        Normalized chamfer ratio in ``[0.0, 0.5]`` for chamfered rectangles.
    chamfer_positions : int, optional
        Corner bitmask (bit 0=UL, bit 1=UR, bit 2=LL, bit 3=LR in Y-up).
    custom_polygon : Polygon2D or None, optional
        Polygon outline in board coordinates (or local coordinates if noted;
        stored in board coordinates in ``IPC2581Document``).
    drill_x_mm : float, optional
        Finished drill X/diameter in millimeters (0.0 for SMD).
    drill_y_mm : float, optional
        Finished drill Y in millimeters (equals ``drill_x_mm`` for round drills).
    usage : str, optional
        IPC-2581 ``padUsage`` (``"TOEPRINT"``, ``"VIA"``, ``"NONE"``).
    plating_status : str, optional
        ``"PLATED"``, ``"NONPLATED"``, ``"VIA"``, or ``""`` for SMD.
    padstack_def_ref : str, optional
        Referenced ``<PadStackDef>`` name.
    polarity : str, optional
        ``"POSITIVE"`` or ``"NEGATIVE"``.
    primitive : PrimitiveShape or None, optional
        Full resolved primitive geometry.
    per_layer_shapes : dict of str to PrimitiveShape, optional
        Optional per-layer shape overrides from ``PadStackDef`` or multi-layer pads.
    """

    component_ref: str = ""
    pin: str = ""
    net_name: str = ""
    layer_refs: Tuple[str, ...] = ()
    x_mm: float = 0.0
    y_mm: float = 0.0
    rotation_deg: float = 0.0
    mirror: bool = False
    shape: str = "RECT_CENTER"
    width_mm: float = 0.0
    height_mm: float = 0.0
    corner_radius_mm: float = 0.0
    chamfer_ratio: float = 0.0
    chamfer_positions: int = 0
    custom_polygon: Optional[Polygon2D] = None
    drill_x_mm: float = 0.0
    drill_y_mm: float = 0.0
    usage: str = "NONE"
    plating_status: str = ""
    padstack_def_ref: str = ""
    polarity: str = "POSITIVE"
    primitive: Optional[PrimitiveShape] = None
    per_layer_shapes: Dict[str, PrimitiveShape] = field(default_factory=dict)

    @property
    def full_name(self) -> str:
        """Return ``'<component_ref>.<pin>'`` when both are set."""
        if self.component_ref and self.pin:
            return f"{self.component_ref}.{self.pin}"
        return self.component_ref or self.pin


@dataclass(frozen=True)
class IPC2581Trace:
    """Straight copper trace segment in millimeters (IPC-2581 Y-up).

    Parameters
    ----------
    layer_ref : str
        Conductor layer name.
    net_name : str, optional
        Net name.
    polarity : str, optional
        ``"POSITIVE"`` or ``"NEGATIVE"``.
    width_mm : float, optional
        Trace width in millimeters.
    start : Point2D
        Start coordinate in millimeters.
    end : Point2D
        End coordinate in millimeters.
    line_end : str, optional
        Cap style (``"ROUND"``, ``"SQUARE"``, ``"NONE"``).
    """

    layer_ref: str
    start: Point2D
    end: Point2D
    width_mm: float = 0.0
    net_name: str = ""
    polarity: str = "POSITIVE"
    line_end: str = "ROUND"


@dataclass(frozen=True)
class IPC2581Arc:
    """Circular copper arc segment in millimeters (IPC-2581 Y-up).

    Parameters
    ----------
    layer_ref : str
        Conductor layer name.
    start : Point2D
        Arc start coordinate in millimeters.
    end : Point2D
        Arc end coordinate in millimeters.
    center : Point2D
        Arc circle center in millimeters.
    mid : Point2D
        Exact geometric midpoint along the arc sweep in millimeters.
    clockwise : bool, optional
        True if swept clockwise in Y-up coordinates, False if counter-clockwise.
    width_mm : float, optional
        Arc trace width in millimeters.
    net_name : str, optional
        Net name.
    polarity : str, optional
        ``"POSITIVE"`` or ``"NEGATIVE"``.
    """

    layer_ref: str
    start: Point2D
    end: Point2D
    center: Point2D
    mid: Point2D
    clockwise: bool = False
    width_mm: float = 0.0
    net_name: str = ""
    polarity: str = "POSITIVE"


@dataclass(frozen=True)
class IPC2581ViaOrHole:
    """Drilled via, plated hole, non-plated hole, or slot cavity in millimeters.

    Parameters
    ----------
    name : str, optional
        Hole or slot identifier.
    x_mm : float, optional
        Center X coordinate in millimeters (Y-up).
    y_mm : float, optional
        Center Y coordinate in millimeters (Y-up).
    drill_x_mm : float, optional
        Finished hole diameter (or slot width) in millimeters.
    drill_y_mm : float, optional
        Finished hole Y size (equals ``drill_x_mm`` for circular holes).
    outer_diameter_mm : float, optional
        Copper pad outer diameter in millimeters (0.0 for NPTH without pad).
    plating_status : str, optional
        ``"VIA"``, ``"PLATED"``, or ``"NONPLATED"``.
    layer_refs : tuple of str, optional
        Ordered copper layer names spanned by this hole/via (supports through,
        blind, and buried spans).
    span_from : str or None, optional
        Starting layer name of the drill span.
    span_to : str or None, optional
        Ending layer name of the drill span.
    net_name : str, optional
        Net name.
    rotation_deg : float, optional
        Orientation angle in degrees for slotted holes.
    is_slot : bool, optional
        True if originating from ``<SlotCavity>`` or slotted drill.
    padstack_def_ref : str, optional
        Referenced ``<PadStackDef>`` name.
    component_ref : str, optional
        Linked component RefDes if this hole belongs to a component pad.
    pin : str, optional
        Linked component pin if this hole belongs to a component pad.
    per_layer_diameters_mm : dict of str to float, optional
        Per-layer annular copper diameter in millimeters when available.
    """

    name: str = ""
    x_mm: float = 0.0
    y_mm: float = 0.0
    drill_x_mm: float = 0.0
    drill_y_mm: float = 0.0
    outer_diameter_mm: float = 0.0
    plating_status: str = "VIA"
    layer_refs: Tuple[str, ...] = ()
    span_from: Optional[str] = None
    span_to: Optional[str] = None
    net_name: str = ""
    rotation_deg: float = 0.0
    is_slot: bool = False
    padstack_def_ref: str = ""
    component_ref: str = ""
    pin: str = ""
    per_layer_diameters_mm: Dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class IPC2581Zone:
    """Filled copper polygon or contour region in millimeters (IPC-2581 Y-up).

    Parameters
    ----------
    layer_ref : str
        Conductor layer name.
    polygon : Polygon2D
        Outer boundary polygon and zero or more cutout hole rings.
    bbox : BoundingBox
        Axis-aligned bounding box of the polygon.
    net_name : str, optional
        Net name.
    polarity : str, optional
        ``"POSITIVE"`` or ``"NEGATIVE"``.
    geometry_usage : str, optional
        IPC-2581 ``geometryUsage`` attribute if present.
    """

    layer_ref: str
    polygon: Polygon2D
    bbox: BoundingBox
    net_name: str = ""
    polarity: str = "POSITIVE"
    geometry_usage: str = ""


@dataclass(frozen=True)
class IPC2581DocumentShape:
    """Non-conductor or documentation feature (e.g., ``User.Eco1`` heatsink or ``Edge.Cuts``).

    Parameters
    ----------
    layer_ref : str
        Layer name (e.g., ``"User.Eco1"``, ``"Edge.Cuts"``).
    kind : str
        Normalized shape kind (``"RECT"``, ``"CIRCLE"``, ``"POLYGON"``,
        ``"LINE"``, ``"ARC"``, ``"POLYLINE"``).
    bbox : BoundingBox
        Axis-aligned bounding box in millimeters (Y-up).
    polygon : Polygon2D or None, optional
        Polygon vertices in board coordinates (Y-up mm).
    filled : bool, optional
        Whether the shape is solid-filled rather than hollow outline.
    line_width_mm : float, optional
        Stroke line width in millimeters.
    start : Point2D or None, optional
        Start coordinate for ``LINE`` / ``ARC``.
    end : Point2D or None, optional
        End coordinate for ``LINE`` / ``ARC``.
    center : Point2D or None, optional
        Center coordinate for ``CIRCLE`` / ``ARC``.
    diameter_mm : float, optional
        Diameter in millimeters for ``CIRCLE``.
    rotation_deg : float, optional
        Rotation in degrees (Y-up).
    """

    layer_ref: str
    kind: str
    bbox: BoundingBox
    polygon: Optional[Polygon2D] = None
    filled: bool = True
    line_width_mm: float = 0.0
    start: Optional[Point2D] = None
    end: Optional[Point2D] = None
    center: Optional[Point2D] = None
    diameter_mm: float = 0.0
    rotation_deg: float = 0.0


@dataclass(frozen=True)
class IPC2581Net:
    """Electrical net extracted from ``LogicalNet``, ``PhyNetGroup``, and ``Set/@net``.

    Parameters
    ----------
    name : str
        Net name.
    net_code : int
        Deterministic 1-based integer net code.
    pin_refs : tuple of (str, str), optional
        Connected ``(component_ref, pin)`` pairs.
    phy_net_points : tuple of (str, float, float), optional
        Physical net coordinates ``(layer_ref, x_mm, y_mm)`` from ``PhyNetGroup``.
    """

    name: str
    net_code: int
    pin_refs: Tuple[Tuple[str, str], ...] = ()
    phy_net_points: Tuple[Tuple[str, float, float], ...] = ()


@dataclass
class IPC2581Document:
    """Complete parsed IPC-2581 PCB document in Y-up millimeters.

    Parameters
    ----------
    source_path : str
        Path to the source ``.xml``, ``.cvg``, or ``.zip`` file.
    revision : str
        IPC-2581 revision string (e.g., ``"A"``, ``"B"``, ``"C"``).
    units_original : str
        Original ``CadHeader/@units`` value before normalization to mm.
    step_name : str
        Primary ``<Step>`` name.
    datum : Point2D
        Primary step datum in millimeters.
    stackup : IPC2581Stackup
        Ordered copper and dielectric stackup.
    layers : dict of str to IPC2581LayerDef
        Declared layers keyed by layer name.
    board_outline : Polygon2D or None
        Board outline polygon (plus cutouts) from ``<Profile>`` or ``Edge.Cuts``.
    board_bbox : BoundingBox or None
        Board bounding box in millimeters (Y-up).
    components : dict of str to IPC2581Component
        Components keyed by ``refdes``.
    pads : tuple of IPC2581Pad
        All copper pads (consolidated across layers for PTH/multilayer pads).
    traces : tuple of IPC2581Trace
        All copper trace segments.
    arcs : tuple of IPC2581Arc
        All copper circular arc segments.
    vias : tuple of IPC2581ViaOrHole
        All vias (``plating_status == "VIA"``).
    holes : tuple of IPC2581ViaOrHole
        All non-via drills and slot cavities (``PLATED`` and ``NONPLATED``).
    zones : tuple of IPC2581Zone
        All filled copper polygons/contours on conductor layers.
    document_shapes : tuple of IPC2581DocumentShape
        Shapes extracted from document/outline/heatsink layers.
    eco1_shapes : tuple of IPC2581DocumentShape
        Shapes recognized as heatsink / thermal-pad regions (e.g., ``User.Eco1``).
    nets : dict of str to IPC2581Net
        Electrical nets keyed by net name.
    """

    source_path: str = ""
    revision: str = ""
    units_original: str = "MILLIMETER"
    step_name: str = ""
    datum: Point2D = field(default_factory=lambda: Point2D(0.0, 0.0))
    stackup: IPC2581Stackup = field(default_factory=IPC2581Stackup)
    layers: Dict[str, IPC2581LayerDef] = field(default_factory=dict)
    board_outline: Optional[Polygon2D] = None
    board_bbox: Optional[BoundingBox] = None
    components: Dict[str, IPC2581Component] = field(default_factory=dict)
    pads: Tuple[IPC2581Pad, ...] = ()
    traces: Tuple[IPC2581Trace, ...] = ()
    arcs: Tuple[IPC2581Arc, ...] = ()
    vias: Tuple[IPC2581ViaOrHole, ...] = ()
    holes: Tuple[IPC2581ViaOrHole, ...] = ()
    zones: Tuple[IPC2581Zone, ...] = ()
    document_shapes: Tuple[IPC2581DocumentShape, ...] = ()
    eco1_shapes: Tuple[IPC2581DocumentShape, ...] = ()
    nets: Dict[str, IPC2581Net] = field(default_factory=dict)

    def copper_layer_names(self) -> List[str]:
        """Return ordered copper layer names from top to bottom."""
        return [layer.name for layer in self.stackup.copper_layers]

    def find_pad(self, designator: str) -> List[IPC2581Pad]:
        """Find all pads matching ``'<RefDes>.<Pin>'`` (e.g., ``'U1.37'``).

        Parameters
        ----------
        designator : str
            Pad designator formatted as ``'REF.PIN'``.

        Returns
        -------
        list of IPC2581Pad
            Matching pads in document order.
        """
        if "." not in designator:
            return []
        comp_ref, pin = designator.split(".", 1)
        comp_ref = comp_ref.strip()
        pin = pin.strip()
        return [
            pad
            for pad in self.pads
            if pad.component_ref == comp_ref and pad.pin == pin
        ]
