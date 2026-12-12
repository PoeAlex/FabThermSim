"""Compatibility shim for KiCad's ``pcbnew`` Python API.

Provides the minimal subset of ``pcbnew`` constants, geometry primitives, and
runtime hooks required by ``upstream/KiCad_Thermal_Sim`` when running in a
standalone Python environment without KiCad installed.
"""

from __future__ import annotations

import importlib
import math
from pathlib import Path
import sys
from types import ModuleType
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple


# ---------------------------------------------------------------------------
# Internal unit conversion (KiCad uses 1 nm = 1e-6 mm)
# ---------------------------------------------------------------------------
IU_PER_MM: float = 1_000_000.0
MM_PER_IU: float = 1e-6
ERROR_INSIDE: int = 0


def FromMM(mm: float) -> int:
    """Convert millimeters to KiCad internal units (nanometers).

    Parameters
    ----------
    mm : float
        Value in millimeters.

    Returns
    -------
    int
        Value in nanometers, rounded to nearest integer.
    """
    return int(round(float(mm) * IU_PER_MM))


def ToMM(nm: int) -> float:
    """Convert KiCad internal units (nanometers) to millimeters.

    Parameters
    ----------
    nm : int
        Value in nanometers.

    Returns
    -------
    float
        Value in millimeters.
    """
    return float(nm) * MM_PER_IU


# ---------------------------------------------------------------------------
# Layer constants & helpers
# ---------------------------------------------------------------------------
F_Cu: int = 0
In1_Cu: int = 1
In2_Cu: int = 2
In3_Cu: int = 3
In4_Cu: int = 4
In5_Cu: int = 5
In6_Cu: int = 6
In7_Cu: int = 7
In8_Cu: int = 8
In9_Cu: int = 9
In10_Cu: int = 10
In11_Cu: int = 11
In12_Cu: int = 12
In13_Cu: int = 13
In14_Cu: int = 14
In15_Cu: int = 15
In16_Cu: int = 16
In17_Cu: int = 17
In18_Cu: int = 18
In19_Cu: int = 19
In20_Cu: int = 20
In21_Cu: int = 21
In22_Cu: int = 22
In23_Cu: int = 23
In24_Cu: int = 24
In25_Cu: int = 25
In26_Cu: int = 26
In27_Cu: int = 27
In28_Cu: int = 28
In29_Cu: int = 29
In30_Cu: int = 30
B_Cu: int = 31

F_Adhes: int = 32
B_Adhes: int = 33
F_Paste: int = 34
B_Paste: int = 35
F_SilkS: int = 36
F_Silkscreen: int = 36
B_SilkS: int = 37
B_Silkscreen: int = 37
F_Mask: int = 38
B_Mask: int = 39
Dwgs_User: int = 40
Cmts_User: int = 41
Edge_Cuts: int = 44
Margin: int = 45
Eco1_User: int = 46
Eco2_User: int = 47
F_CrtYd: int = 48
B_CrtYd: int = 49
F_Fab: int = 50
B_Fab: int = 51

STANDARD_LAYER_NAMES: Dict[int, str] = {
    F_Cu: "F.Cu",
    **{i: f"In{i}.Cu" for i in range(1, 31)},
    B_Cu: "B.Cu",
    F_Adhes: "F.Adhesive",
    B_Adhes: "B.Adhesive",
    F_Paste: "F.Paste",
    B_Paste: "B.Paste",
    F_SilkS: "F.Silkscreen",
    B_SilkS: "B.Silkscreen",
    F_Mask: "F.Mask",
    B_Mask: "B.Mask",
    Dwgs_User: "User.Drawings",
    Cmts_User: "User.Comments",
    Edge_Cuts: "Edge.Cuts",
    Margin: "Margin",
    Eco1_User: "User.Eco1",
    Eco2_User: "User.Eco2",
    F_CrtYd: "F.Courtyard",
    B_CrtYd: "B.Courtyard",
    F_Fab: "F.Fab",
    B_Fab: "B.Fab",
}


def IsCopperLayer(layer_id: int) -> bool:
    """Return ``True`` if ``layer_id`` is a KiCad copper layer ID.

    Parameters
    ----------
    layer_id : int
        Layer ID.

    Returns
    -------
    bool
        ``True`` for ``F_Cu`` (0) through ``B_Cu`` (31).
    """
    try:
        lid = int(layer_id)
    except (TypeError, ValueError):
        return False
    return F_Cu <= lid <= B_Cu


def CopperLayerToOrdinal(layer_id: int) -> int:
    """Return top-to-bottom ordinal for a copper layer ID.

    Parameters
    ----------
    layer_id : int
        Copper layer ID (0..31).

    Returns
    -------
    int
        Ordinal index where ``F_Cu == 0``, ``In1_Cu == 1``, ..., ``B_Cu == 31``.
    """
    lid = int(layer_id)
    if lid < F_Cu or lid > B_Cu:
        return lid
    return lid


# ---------------------------------------------------------------------------
# Pad constants
# ---------------------------------------------------------------------------
PAD_ATTRIB_PTH: int = 0
PAD_ATTRIB_SMD: int = 1
PAD_ATTRIB_CONN: int = 2
PAD_ATTRIB_NPTH: int = 3

PAD_SHAPE_CIRCLE: int = 0
PAD_SHAPE_RECT: int = 1
PAD_SHAPE_RECTANGLE: int = 1
PAD_SHAPE_OVAL: int = 2
PAD_SHAPE_TRAPEZOID: int = 3
PAD_SHAPE_ROUNDRECT: int = 4
PAD_SHAPE_CHAMFERED_RECT: int = 5
PAD_SHAPE_CUSTOM: int = 6

# Angle unit constants
DEGREES_T: int = 0
RADIANS_T: int = 1
TENTHS_OF_A_DEGREE_T: int = 2


# ---------------------------------------------------------------------------
# Geometry primitives
# ---------------------------------------------------------------------------
class VECTOR2I:
    """2D integer vector in KiCad internal units (nanometers).

    Parameters
    ----------
    x : int, optional
        X coordinate in nanometers.
    y : int, optional
        Y coordinate in nanometers.
    """

    __slots__ = ("x", "y")

    def __init__(self, x: int = 0, y: int = 0) -> None:
        self.x = int(x)
        self.y = int(y)

    def Set(self, x: int, y: int) -> None:
        """Update coordinates in place."""
        self.x = int(x)
        self.y = int(y)

    def __iter__(self):
        yield self.x
        yield self.y

    def __getitem__(self, idx: int) -> int:
        if idx == 0:
            return self.x
        if idx == 1:
            return self.y
        raise IndexError(idx)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, VECTOR2I) or (hasattr(other, "x") and hasattr(other, "y")):
            return int(self.x) == int(other.x) and int(self.y) == int(other.y)
        return False

    def __repr__(self) -> str:
        return f"VECTOR2I({self.x}, {self.y})"


class EDA_ANGLE:
    """Angle wrapper compatible with KiCad's ``EDA_ANGLE``.

    Parameters
    ----------
    value : float, optional
        Numeric angle value.
    unit : int, optional
        Unit constant (``DEGREES_T``, ``RADIANS_T``, or ``TENTHS_OF_A_DEGREE_T``).
    """

    def __init__(self, value: float = 0.0, unit: int = DEGREES_T) -> None:
        val = float(value)
        if unit == RADIANS_T:
            self._deg = math.degrees(val)
        elif unit == TENTHS_OF_A_DEGREE_T:
            self._deg = val / 10.0
        else:
            self._deg = val

    def AsDegrees(self) -> float:
        """Return angle in degrees."""
        return self._deg

    def AsRadians(self) -> float:
        """Return angle in radians."""
        return math.radians(self._deg)

    def AsTenthsOfADegree(self) -> float:
        """Return angle in tenths of a degree."""
        return self._deg * 10.0

    def __float__(self) -> float:
        return self._deg * 10.0

    def __repr__(self) -> str:
        return f"EDA_ANGLE({self._deg}, DEGREES_T)"


class EDA_RECT:
    """Axis-aligned integer rectangle in KiCad internal units (nanometers).

    Parameters
    ----------
    x : int, optional
        Left X coordinate in nanometers.
    y : int, optional
        Top Y coordinate in nanometers (KiCad Y-down convention).
    width : int, optional
        Width in nanometers.
    height : int, optional
        Height in nanometers.
    """

    __slots__ = ("_x", "_y", "_width", "_height")

    def __init__(
        self,
        x: int = 0,
        y: int = 0,
        width: int = 0,
        height: int = 0,
    ) -> None:
        self._x = int(x)
        self._y = int(y)
        self._width = int(width)
        self._height = int(height)

    def GetX(self) -> int:
        """Return left X coordinate in nanometers."""
        return self._x

    def GetY(self) -> int:
        """Return top Y coordinate in nanometers."""
        return self._y

    def GetWidth(self) -> int:
        """Return width in nanometers."""
        return self._width

    def GetHeight(self) -> int:
        """Return height in nanometers."""
        return self._height

    def GetLeft(self) -> int:
        """Return left edge X coordinate in nanometers."""
        return self._x

    def GetRight(self) -> int:
        """Return right edge X coordinate in nanometers."""
        return self._x + self._width

    def GetTop(self) -> int:
        """Return top edge Y coordinate in nanometers."""
        return self._y

    def GetBottom(self) -> int:
        """Return bottom edge Y coordinate in nanometers."""
        return self._y + self._height

    def GetOrigin(self) -> VECTOR2I:
        """Return origin ``(x, y)`` as ``VECTOR2I``."""
        return VECTOR2I(self._x, self._y)

    def GetSize(self) -> VECTOR2I:
        """Return size ``(width, height)`` as ``VECTOR2I``."""
        return VECTOR2I(self._width, self._height)

    def GetCenter(self) -> VECTOR2I:
        """Return rectangle center as ``VECTOR2I``."""
        return VECTOR2I(self._x + self._width // 2, self._y + self._height // 2)

    def SetX(self, x: int) -> None:
        self._x = int(x)

    def SetY(self, y: int) -> None:
        self._y = int(y)

    def SetWidth(self, w: int) -> None:
        self._width = int(w)

    def SetHeight(self, h: int) -> None:
        self._height = int(h)

    def Contains(self, point: VECTOR2I) -> bool:
        """Return ``True`` if ``point`` lies inside or on the rectangle border."""
        return (
            self._x <= int(point.x) <= self._x + self._width
            and self._y <= int(point.y) <= self._y + self._height
        )

    def Inflate(self, dx: int, dy: Optional[int] = None) -> "EDA_RECT":
        """Expand rectangle by ``dx`` and ``dy`` on each side in place."""
        dy_val = dx if dy is None else dy
        self._x -= int(dx)
        self._y -= int(dy_val)
        self._width += 2 * int(dx)
        self._height += 2 * int(dy_val)
        return self

    def Merge(self, other: "EDA_RECT") -> "EDA_RECT":
        """Expand rectangle to enclose ``other`` in place."""
        x0 = min(self._x, other.GetX())
        y0 = min(self._y, other.GetY())
        x1 = max(self._x + self._width, other.GetX() + other.GetWidth())
        y1 = max(self._y + self._height, other.GetY() + other.GetHeight())
        self._x = x0
        self._y = y0
        self._width = max(0, x1 - x0)
        self._height = max(0, y1 - y0)
        return self

    def __eq__(self, other: object) -> bool:
        if isinstance(other, EDA_RECT):
            return (
                self._x == other._x
                and self._y == other._y
                and self._width == other._width
                and self._height == other._height
            )
        return False

    def __repr__(self) -> str:
        return f"EDA_RECT({self._x}, {self._y}, {self._width}, {self._height})"


BOX2I = EDA_RECT


class LSET:
    """Layer set compatible with KiCad's ``LSET``.

    Parameters
    ----------
    layers : iterable of int, optional
        Initial layer IDs.
    """

    def __init__(self, layers: Optional[Iterable[int]] = None) -> None:
        self._layers: List[int] = []
        self._layer_set = set()
        if layers is not None:
            for lid in layers:
                self.AddLayer(int(lid))

    def AddLayer(self, layer_id: int) -> None:
        """Add ``layer_id`` to the set."""
        lid = int(layer_id)
        if lid not in self._layer_set:
            self._layer_set.add(lid)
            self._layers.append(lid)

    def RemoveLayer(self, layer_id: int) -> None:
        """Remove ``layer_id`` from the set if present."""
        lid = int(layer_id)
        if lid in self._layer_set:
            self._layer_set.remove(lid)
            self._layers = [x for x in self._layers if x != lid]

    def Contains(self, layer_id: int) -> bool:
        """Return ``True`` if ``layer_id`` is in the set."""
        return int(layer_id) in self._layer_set

    def IntSeq(self) -> List[int]:
        """Return layer IDs in insertion/sorted order."""
        return list(self._layers)

    def CuStack(self) -> List[int]:
        """Return copper layer IDs sorted from top (``F_Cu``) to bottom (``B_Cu``)."""
        return sorted(
            (lid for lid in self._layers if IsCopperLayer(lid)),
            key=CopperLayerToOrdinal,
        )

    def __len__(self) -> int:
        return len(self._layers)

    def __iter__(self):
        return iter(self._layers)

    def __repr__(self) -> str:
        return f"LSET({self._layers!r})"


class SHAPE_LINE_CHAIN:
    """Polygon vertex chain compatible with KiCad's ``SHAPE_LINE_CHAIN``.

    Parameters
    ----------
    points : sequence of VECTOR2I or (int, int), optional
        Vertices in nanometers.
    closed : bool, optional
        Whether the chain represents a closed polygon.
    """

    def __init__(
        self,
        points: Optional[Sequence[Any]] = None,
        closed: bool = True,
    ) -> None:
        self._points: List[VECTOR2I] = []
        self._closed = bool(closed)
        if points is not None:
            for pt in points:
                if isinstance(pt, VECTOR2I):
                    self._points.append(VECTOR2I(pt.x, pt.y))
                elif hasattr(pt, "x") and hasattr(pt, "y"):
                    self._points.append(VECTOR2I(int(pt.x), int(pt.y)))
                else:
                    self._points.append(VECTOR2I(int(pt[0]), int(pt[1])))

    def Append(self, x_or_pt: Any, y: Optional[int] = None) -> None:
        """Append a vertex to the chain."""
        if y is not None:
            self._points.append(VECTOR2I(int(x_or_pt), int(y)))
        elif isinstance(x_or_pt, VECTOR2I):
            self._points.append(VECTOR2I(x_or_pt.x, x_or_pt.y))
        else:
            self._points.append(VECTOR2I(int(x_or_pt[0]), int(x_or_pt[1])))

    def PointCount(self) -> int:
        """Return number of vertices in the chain."""
        return len(self._points)

    def CPoint(self, idx: int) -> VECTOR2I:
        """Return vertex at index ``idx``."""
        return self._points[int(idx)]

    def Point(self, idx: int) -> VECTOR2I:
        """Return vertex at index ``idx``."""
        return self._points[int(idx)]

    def IsClosed(self) -> bool:
        """Return whether the chain is closed."""
        return self._closed

    def __len__(self) -> int:
        return len(self._points)

    def __repr__(self) -> str:
        return f"SHAPE_LINE_CHAIN(points={len(self._points)})"


class SHAPE_POLY_SET:
    """Polygon set with outer contours and holes compatible with KiCad's ``SHAPE_POLY_SET``."""

    def __init__(self) -> None:
        self._outlines: List[SHAPE_LINE_CHAIN] = []
        self._holes: List[List[SHAPE_LINE_CHAIN]] = []

    def AddOutline(
        self,
        outline: SHAPE_LINE_CHAIN,
        holes: Optional[Sequence[SHAPE_LINE_CHAIN]] = None,
    ) -> int:
        """Add an outer polygon outline and optional hole chains.

        Parameters
        ----------
        outline : SHAPE_LINE_CHAIN
            Outer boundary chain.
        holes : sequence of SHAPE_LINE_CHAIN, optional
            Cutout chains belonging to this outline.

        Returns
        -------
        int
            Index of the newly added outline.
        """
        self._outlines.append(outline)
        self._holes.append(list(holes) if holes else [])
        return len(self._outlines) - 1

    def NewOutline(self) -> int:
        """Append an empty outline and return its index."""
        self._outlines.append(SHAPE_LINE_CHAIN())
        self._holes.append([])
        return len(self._outlines) - 1

    def AddHole(self, hole: SHAPE_LINE_CHAIN, outline_idx: int = -1) -> int:
        """Attach a cutout hole chain to an existing outline."""
        idx = len(self._holes) - 1 if outline_idx < 0 else int(outline_idx)
        self._holes[idx].append(hole)
        return len(self._holes[idx]) - 1

    def Append(self, x: int, y: int, outline_idx: int = -1, hole_idx: int = -1) -> None:
        """Append a vertex to an outline or hole chain."""
        if not self._outlines:
            self.NewOutline()
        o_idx = len(self._outlines) - 1 if outline_idx < 0 else int(outline_idx)
        if hole_idx < 0:
            self._outlines[o_idx].Append(x, y)
        else:
            self._holes[o_idx][int(hole_idx)].Append(x, y)

    def OutlineCount(self) -> int:
        """Return number of outer outlines."""
        return len(self._outlines)

    def Outline(self, outline_idx: int) -> SHAPE_LINE_CHAIN:
        """Return outer polygon chain at ``outline_idx``."""
        return self._outlines[int(outline_idx)]

    def HoleCount(self, outline_idx: int) -> int:
        """Return number of cutout holes for ``outline_idx``."""
        return len(self._holes[int(outline_idx)])

    def Hole(self, outline_idx: int, hole_idx: int) -> SHAPE_LINE_CHAIN:
        """Return hole polygon chain ``hole_idx`` for ``outline_idx``."""
        return self._holes[int(outline_idx)][int(hole_idx)]

    def IsEmpty(self) -> bool:
        """Return ``True`` if no outlines exist."""
        return len(self._outlines) == 0

    def __repr__(self) -> str:
        return f"SHAPE_POLY_SET(outlines={len(self._outlines)})"


class LIB_ID:
    """Footprint library identifier compatible with KiCad's ``LIB_ID``."""

    def __init__(self, lib: str = "", name: str = "") -> None:
        if not name and ":" in lib:
            self._lib, self._name = lib.split(":", 1)
        else:
            self._lib = str(lib or "")
            self._name = str(name or "")

    def GetLibNickname(self) -> str:
        """Return library nickname."""
        return self._lib

    def GetLibItemName(self) -> str:
        """Return item name."""
        return self._name

    def GetUniStringLibItemName(self) -> str:
        """Return item name as Unicode string."""
        return self._name

    def __repr__(self) -> str:
        return f"LIB_ID({self._lib!r}, {self._name!r})"


class NETINFO_ITEM:
    """Net descriptor compatible with KiCad's ``NETINFO_ITEM``."""

    def __init__(self, net_name: str = "", net_code: int = 0) -> None:
        self._net_name = str(net_name or "")
        self._net_code = int(net_code)

    def GetNetname(self) -> str:
        """Return net name."""
        return self._net_name

    def GetNetCode(self) -> int:
        """Return integer net code."""
        return self._net_code

    def __repr__(self) -> str:
        return f"NETINFO_ITEM({self._net_name!r}, {self._net_code})"


class ZONE_FILLER:
    """Stub zone filler compatible with ``pcbnew.ZONE_FILLER``."""

    def __init__(self, board: Any) -> None:
        self._board = board

    def Fill(self, zones: Iterable[Any]) -> bool:
        """No-op fill for pre-filled IPC-2581 zones."""
        _ = zones
        return True


class ActionPlugin:
    """Stub ``pcbnew.ActionPlugin`` base class for standalone imports."""

    def __init__(self) -> None:
        self.name = ""
        self.category = ""
        self.description = ""
        self.show_toolbar_button = False
        self.icon_file_name = ""

    def defaults(self) -> None:
        pass

    def Run(self) -> None:
        pass

    def register(self) -> None:
        pass


# ---------------------------------------------------------------------------
# Board loading & runtime shim installation
# ---------------------------------------------------------------------------
_BOARD_LOADERS: List[Tuple[Callable[[Path], bool], Callable[[str], Any]]] = []
_ORIGINAL_PCBNEW: Optional[ModuleType] = None
_ACTIVE_BOARD: Optional[Any] = None
_SHIM_MODULE: Optional[ModuleType] = None


def register_board_loader(
    predicate: Callable[[Path], bool],
    loader: Callable[[str], Any],
) -> None:
    """Register a custom ``LoadBoard`` handler for matching file paths.

    Parameters
    ----------
    predicate : callable
        Function receiving a ``Path`` and returning ``True`` if ``loader`` handles it.
    loader : callable
        Function receiving ``path: str`` and returning a board object.
    """
    _BOARD_LOADERS.insert(0, (predicate, loader))


def clear_board_loaders() -> None:
    """Clear all registered custom board loaders."""
    _BOARD_LOADERS.clear()


def GetBuildVersion() -> str:
    """Return version string for the compatibility shim."""
    return "IPC2581-Shim (KiCad-compat)"


def GetBoard() -> Optional[Any]:
    """Return the active board registered with the shim, if any."""
    return _ACTIVE_BOARD


def set_active_board(board: Optional[Any]) -> None:
    """Set or clear the board returned by ``pcbnew.GetBoard()``."""
    global _ACTIVE_BOARD
    _ACTIVE_BOARD = board


def LoadBoard(filename: str) -> Any:
    """Load a board via registered loaders or delegate to real ``pcbnew`` if available.

    Parameters
    ----------
    filename : str
        Path to a PCB file (e.g., IPC-2581 ``.xml``/``.cvg``/``.zip``).

    Returns
    -------
    object
        Loaded board object.

    Raises
    ------
    RuntimeError
        If no registered loader handles ``filename`` and native ``pcbnew`` is absent.
    """
    path = Path(str(filename))
    for predicate, loader in _BOARD_LOADERS:
        if predicate(path):
            return loader(str(filename))

    if _ORIGINAL_PCBNEW is not None and hasattr(_ORIGINAL_PCBNEW, "LoadBoard"):
        orig_loader = getattr(_ORIGINAL_PCBNEW, "_fabthermsim_orig_LoadBoard", _ORIGINAL_PCBNEW.LoadBoard)
        return orig_loader(str(filename))

    raise RuntimeError(
        f"Cannot load '{filename}': no registered IPC-2581 loader matched and KiCad pcbnew is not installed."
    )


def _create_shim_module() -> ModuleType:
    """Create the ``pcbnew`` compatibility module object."""
    mod = ModuleType("pcbnew")
    mod.__doc__ = __doc__
    mod.__file__ = __file__
    mod._is_fabthermsim_shim = True  # type: ignore[attr-defined]

    # Constants
    for name, val in globals().items():
        if (
            name.endswith("_Cu")
            or name.startswith("PAD_")
            or name in {
                "F_Adhes", "B_Adhes", "F_Paste", "B_Paste",
                "F_SilkS", "F_Silkscreen", "B_SilkS", "B_Silkscreen",
                "F_Mask", "B_Mask", "Dwgs_User", "Cmts_User",
                "Edge_Cuts", "Margin", "Eco1_User", "Eco2_User",
                "F_CrtYd", "B_CrtYd", "F_Fab", "B_Fab",
                "DEGREES_T", "RADIANS_T", "TENTHS_OF_A_DEGREE_T",
            }
        ):
            setattr(mod, name, val)

    # Functions and classes
    for symbol in (
        FromMM,
        ToMM,
        IsCopperLayer,
        CopperLayerToOrdinal,
        GetBuildVersion,
        GetBoard,
        LoadBoard,
        VECTOR2I,
        EDA_ANGLE,
        EDA_RECT,
        BOX2I,
        LSET,
        SHAPE_LINE_CHAIN,
        SHAPE_POLY_SET,
        LIB_ID,
        NETINFO_ITEM,
        ZONE_FILLER,
        ActionPlugin,
    ):
        setattr(mod, symbol.__name__, symbol)
    setattr(mod, "BOX2I", BOX2I)
    setattr(mod, "ERROR_INSIDE", ERROR_INSIDE)
    return mod


def _wrap_real_pcbnew_load_board(real_mod: ModuleType) -> None:
    """Wrap ``real_mod.LoadBoard`` in memory so IPC-2581 paths dispatch cleanly."""
    if getattr(real_mod, "_fabthermsim_wrapped", False):
        return
    orig_load_board = getattr(real_mod, "LoadBoard", None)
    if orig_load_board is None:
        return
    setattr(real_mod, "_fabthermsim_orig_LoadBoard", orig_load_board)

    def _dispatching_load_board(filename: str) -> Any:
        path = Path(str(filename))
        for predicate, loader in _BOARD_LOADERS:
            if predicate(path):
                return loader(str(filename))
        return orig_load_board(filename)

    setattr(real_mod, "LoadBoard", _dispatching_load_board)
    setattr(real_mod, "_fabthermsim_wrapped", True)


def ensure_pcbnew_shim(force: bool = False) -> ModuleType:
    """Ensure ``sys.modules['pcbnew']`` is available and dispatches IPC-2581 files.

    If real KiCad ``pcbnew`` is importable and ``force`` is ``False``, the real
    module is preserved and its ``LoadBoard`` is wrapped in memory to delegate
    IPC-2581 paths to registered loaders. Otherwise, the compatibility shim is
    installed into ``sys.modules['pcbnew']``.

    Parameters
    ----------
    force : bool, optional
        If ``True``, install the compatibility shim even if KiCad's real
        ``pcbnew`` is available in the Python environment.

    Returns
    -------
    types.ModuleType
        The active ``pcbnew`` module (either real or shim).
    """
    global _ORIGINAL_PCBNEW, _SHIM_MODULE

    existing = sys.modules.get("pcbnew")
    if existing is not None:
        if getattr(existing, "_is_fabthermsim_shim", False):
            return existing
        if not force:
            _ORIGINAL_PCBNEW = existing
            _wrap_real_pcbnew_load_board(existing)
            return existing
        _ORIGINAL_PCBNEW = existing

    if not force:
        try:
            real_mod = importlib.import_module("pcbnew")
            if not getattr(real_mod, "_is_fabthermsim_shim", False):
                _ORIGINAL_PCBNEW = real_mod
                _wrap_real_pcbnew_load_board(real_mod)
                return real_mod
        except ImportError:
            pass

    if _SHIM_MODULE is None:
        _SHIM_MODULE = _create_shim_module()
    sys.modules["pcbnew"] = _SHIM_MODULE
    return _SHIM_MODULE


def install_pcbnew_shim() -> ModuleType:
    """Install the compatibility shim unconditionally into ``sys.modules['pcbnew']``."""
    return ensure_pcbnew_shim(force=True)


def uninstall_pcbnew_shim() -> None:
    """Restore any pre-existing ``pcbnew`` module in ``sys.modules``."""
    global _ORIGINAL_PCBNEW
    current = sys.modules.get("pcbnew")
    if getattr(current, "_is_fabthermsim_shim", False):
        if _ORIGINAL_PCBNEW is not None:
            sys.modules["pcbnew"] = _ORIGINAL_PCBNEW
        else:
            sys.modules.pop("pcbnew", None)
    _ORIGINAL_PCBNEW = None


def is_shim_active() -> bool:
    """Return ``True`` if ``sys.modules['pcbnew']`` is currently the shim."""
    mod = sys.modules.get("pcbnew")
    return bool(mod is not None and getattr(mod, "_is_fabthermsim_shim", False))


__all__ = [
    "IU_PER_MM",
    "MM_PER_IU",
    "ERROR_INSIDE",
    "FromMM",
    "ToMM",
    "IsCopperLayer",
    "CopperLayerToOrdinal",
    "GetBuildVersion",
    "GetBoard",
    "set_active_board",
    "LoadBoard",
    "VECTOR2I",
    "EDA_ANGLE",
    "EDA_RECT",
    "BOX2I",
    "LSET",
    "SHAPE_LINE_CHAIN",
    "SHAPE_POLY_SET",
    "LIB_ID",
    "NETINFO_ITEM",
    "ZONE_FILLER",
    "ActionPlugin",
    "F_Cu",
    "B_Cu",
    "Eco1_User",
    "Eco2_User",
    "PAD_ATTRIB_PTH",
    "PAD_ATTRIB_SMD",
    "PAD_ATTRIB_CONN",
    "PAD_ATTRIB_NPTH",
    "PAD_SHAPE_CIRCLE",
    "PAD_SHAPE_RECT",
    "PAD_SHAPE_RECTANGLE",
    "PAD_SHAPE_OVAL",
    "PAD_SHAPE_TRAPEZOID",
    "PAD_SHAPE_ROUNDRECT",
    "PAD_SHAPE_CHAMFERED_RECT",
    "PAD_SHAPE_CUSTOM",
    "DEGREES_T",
    "RADIANS_T",
    "TENTHS_OF_A_DEGREE_T",
    "STANDARD_LAYER_NAMES",
    "register_board_loader",
    "clear_board_loaders",
    "ensure_pcbnew_shim",
    "install_pcbnew_shim",
    "uninstall_pcbnew_shim",
    "is_shim_active",
]
