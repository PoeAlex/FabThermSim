"""Pure-stdlib IPC-2581 (Rev A / B / C) parser for PCB thermal and electrical simulation."""

from .models import (
    BoundingBox,
    IPC2581Arc,
    IPC2581Component,
    IPC2581CopperLayer,
    IPC2581DielectricLayer,
    IPC2581Document,
    IPC2581DocumentShape,
    IPC2581LayerDef,
    IPC2581Net,
    IPC2581Pad,
    IPC2581Stackup,
    IPC2581Trace,
    IPC2581ViaOrHole,
    IPC2581Zone,
    Point2D,
    Polygon2D,
    PrimitiveShape,
    Transform2D,
)
from .parser import parse_ipc2581, parse_ipc2581_bytes
from .primitives import unit_scale_to_mm
from .stackup import resolve_layer_span, resolve_stackup

__all__ = [
    "BoundingBox",
    "IPC2581Arc",
    "IPC2581Component",
    "IPC2581CopperLayer",
    "IPC2581DielectricLayer",
    "IPC2581Document",
    "IPC2581DocumentShape",
    "IPC2581LayerDef",
    "IPC2581Net",
    "IPC2581Pad",
    "IPC2581Stackup",
    "IPC2581Trace",
    "IPC2581ViaOrHole",
    "IPC2581Zone",
    "Point2D",
    "Polygon2D",
    "PrimitiveShape",
    "Transform2D",
    "parse_ipc2581",
    "parse_ipc2581_bytes",
    "resolve_layer_span",
    "resolve_stackup",
    "unit_scale_to_mm",
]
