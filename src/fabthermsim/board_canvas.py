"""Interactive wxPython 2D PCB canvas, viewer widget, and visual pad picker.

This module implements the wxPython rendering and interaction layer over the
pure-Python :mod:`fabthermsim.board_view_model` engine:

- ``BoardCanvasPanel``: double-buffered 2D PCB renderer with cursor-anchored
  zoom, middle/right-drag pan, click and marquee-box pad selection, net
  highlighting, hover inspection, and interactive heatsink rectangle & polygon
  drawing.
- ``BoardViewerWidget``: composite panel combining ``BoardCanvasPanel`` with a
  compact toolbar (interaction mode, fit/zoom, layer visibility checkboxes,
  net filter, search box) and live coordinate/hover status bar.
- ``VisualPadPickerDialog``: drop-in replacement for upstream
  ``PadPickerDialog`` pairing an interactive 2D PCB canvas on the left with a
  bidirectionally synchronized pad table and net/search filters on the right.

``wxPython`` is an optional dependency; importing this module succeeds cleanly
in CLI-only environments without ``wx`` installed.
"""

from __future__ import annotations

import copy
import math
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .board_view_model import (
    BoardSelectionState,
    BoardViewModel,
    BoardViewport,
    PadHitItem,
    _bboxes_intersect,
    _track_bbox,
    decimate_screen_points,
    heatsink_region_bbox_mm,
    heatsink_region_outline_mm,
    project_and_decimate_points,
)


def _is_polygon_region(reg: Dict[str, Any]) -> bool:
    """Return ``True`` if ``reg`` represents a polygon heatsink region."""
    kind = str(reg.get("kind") or "").strip().lower()
    return kind in ("polygon", "poly") or (
        not kind and ("points_mm" in reg or "points" in reg)
    )


WX_INSTALL_MESSAGE = (
    "wxPython is required for the FabThermSim 2D PCB canvas.\n"
    "Install it with:\n"
    "  pip install 'fabthermsim[gui]'\n"
    "or:\n"
    "  pip install wxPython"
)


def _import_wx(wx_module: Optional[Any] = None) -> Optional[Any]:
    """Return the active ``wx`` module or ``None`` if ``wxPython`` is unavailable."""
    if wx_module is not None:
        return wx_module
    try:
        import wx  # type: ignore[import-not-found]

        return wx
    except ImportError:
        return None


def _read_client_size(win: Any, fallback: Tuple[int, int] = (800, 600)) -> Tuple[int, int]:
    """Extract ``(width, height)`` safely from ``win.GetClientSize()``."""
    try:
        sz = win.GetClientSize()
        if hasattr(sz, "GetWidth") and hasattr(sz, "GetHeight"):
            w, h = int(sz.GetWidth()), int(sz.GetHeight())
        elif hasattr(sz, "width") and hasattr(sz, "height"):
            w, h = int(sz.width), int(sz.height)
        else:
            w, h = int(sz[0]), int(sz[1])
        return max(1, w), max(1, h)
    except Exception:
        return fallback


def _get_event_pos(event: Any) -> Tuple[float, float]:
    """Extract ``(px, py)`` coordinates safely from a wx mouse event."""
    if hasattr(event, "GetPosition"):
        pos = event.GetPosition()
        if hasattr(pos, "x") and hasattr(pos, "y"):
            return float(pos.x), float(pos.y)
        if isinstance(pos, (tuple, list)) and len(pos) >= 2:
            return float(pos[0]), float(pos[1])
    if hasattr(event, "GetX") and hasattr(event, "GetY"):
        return float(event.GetX()), float(event.GetY())
    return 0.0, 0.0


def _normalize_pad_desc(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize a pad descriptor dictionary matching upstream ``PadPickerDialog``."""
    pad = dict(raw or {})
    try:
        net_code = int(float(pad.get("net_code", 0) or 0))
    except (TypeError, ValueError):
        net_code = 0
    try:
        current_a = abs(float(pad.get("current_a", pad.get("current", 0.0)) or 0.0))
    except (TypeError, ValueError):
        current_a = 0.0
    desc = {
        "pad_key": str(pad.get("pad_key", pad.get("key", ""))),
        "name": str(pad.get("name", "")),
        "net_name": str(pad.get("net_name", pad.get("net", ""))),
        "net_code": net_code,
        "layer": str(pad.get("layer", "")),
        "current_a": current_a,
    }
    if "ref" in pad:
        desc["ref"] = str(pad["ref"])
    if "pad" in pad:
        desc["pad"] = str(pad["pad"])
    if "net" in pad:
        desc["net"] = str(pad["net"])
    return desc


def _pad_match_ident(pad_dict: Dict[str, Any]) -> str:
    """Return a stable identifier for matching table descriptors to ``PadHitItem``."""
    pk = str(pad_dict.get("pad_key", "") or "")
    if pk:
        return pk
    return f"{pad_dict.get('name', '')}|{pad_dict.get('net_name', '')}|{pad_dict.get('layer', '')}"


def _make_colour(wx: Any, r: int, g: int, b: int, a: int = 255) -> Any:
    """Construct a ``wx.Colour`` (or tuple fallback for lightweight mocks)."""
    if hasattr(wx, "Colour"):
        try:
            return wx.Colour(int(r), int(g), int(b), int(a))
        except TypeError:
            return wx.Colour(int(r), int(g), int(b))
    return (int(r), int(g), int(b), int(a))


def _make_pen(
    wx: Any,
    r: int,
    g: int,
    b: int,
    a: int = 255,
    width: int = 1,
    dashed: bool = False,
) -> Any:
    """Construct a ``wx.Pen`` safely across real wxPython and test mocks."""
    if not hasattr(wx, "Pen"):
        return None
    col = _make_colour(wx, r, g, b, a)
    style = (
        getattr(wx, "PENSTYLE_SHORT_DASH", 101)
        if dashed
        else getattr(wx, "PENSTYLE_SOLID", 100)
    )
    try:
        return wx.Pen(col, max(1, int(round(width))), style)
    except TypeError:
        return wx.Pen(col, max(1, int(round(width))))


def _make_brush(
    wx: Any,
    r: int,
    g: int,
    b: int,
    a: int = 255,
    transparent: bool = False,
) -> Any:
    """Construct a ``wx.Brush`` safely across real wxPython and test mocks."""
    if not hasattr(wx, "Brush"):
        return None
    if transparent and hasattr(wx, "TRANSPARENT_BRUSH"):
        return wx.TRANSPARENT_BRUSH
    col = _make_colour(wx, r, g, b, a)
    style = (
        getattr(wx, "BRUSHSTYLE_TRANSPARENT", 106)
        if transparent
        else getattr(wx, "BRUSHSTYLE_SOLID", 100)
    )
    try:
        return wx.Brush(col, style)
    except TypeError:
        return wx.Brush(col)


class _GdiResourceCache:
    """Per-panel cache of ``wx.Colour``, ``wx.Pen``, ``wx.GraphicsPen``, ``wx.Brush``, and ``wx.Font``."""

    def __init__(self, wx: Any) -> None:
        self.wx = wx
        self.colours: Dict[Tuple[int, int, int, int], Any] = {}
        self.pens: Dict[Tuple[int, int, int, int, int, bool], Any] = {}
        self.gc_pens: Dict[Tuple[int, int, int, int, float, bool], Any] = {}
        self.brushes: Dict[Tuple[int, int, int, int], Any] = {}
        self.fonts: Dict[Tuple[int, bool], Any] = {}

    def get_colour(self, r: int, g: int, b: int, a: int = 255) -> Any:
        key = (int(r), int(g), int(b), int(a))
        col = self.colours.get(key)
        if col is None:
            col = _make_colour(self.wx, *key)
            self.colours[key] = col
        return col

    def get_pen(
        self, r: int, g: int, b: int, a: int = 255, width: float = 1.0, dashed: bool = False
    ) -> Any:
        w_int = max(1, int(round(width)))
        key = (int(r), int(g), int(b), int(a), w_int, bool(dashed))
        pen = self.pens.get(key)
        if pen is None:
            if not hasattr(self.wx, "Pen"):
                return None
            col = self.get_colour(r, g, b, a)
            style = (
                getattr(self.wx, "PENSTYLE_SHORT_DASH", 101)
                if dashed
                else getattr(self.wx, "PENSTYLE_SOLID", 100)
            )
            try:
                pen = self.wx.Pen(col, w_int, style)
            except TypeError:
                pen = self.wx.Pen(col, w_int)
            self.pens[key] = pen
        return pen

    def get_gc_pen(
        self,
        gc: Any,
        r: int,
        g: int,
        b: int,
        a: int = 255,
        width: float = 1.0,
        dashed: bool = False,
    ) -> Any:
        w_bucket = round(max(0.75, float(width)) * 4.0) * 0.25
        key = (int(r), int(g), int(b), int(a), w_bucket, bool(dashed))
        pen = self.gc_pens.get(key)
        if pen is None:
            gpi_cls = getattr(self.wx, "GraphicsPenInfo", None)
            if gpi_cls is not None and hasattr(gc, "CreatePen"):
                col = self.get_colour(r, g, b, a)
                style = (
                    getattr(self.wx, "PENSTYLE_SHORT_DASH", 101)
                    if dashed
                    else getattr(self.wx, "PENSTYLE_SOLID", 100)
                )
                pen_info = gpi_cls(col).Width(w_bucket).Style(style)
                pen = gc.CreatePen(pen_info)
                self.gc_pens[key] = pen
            else:
                pen = self.get_pen(r, g, b, a, w_bucket, dashed)
        return pen

    def get_brush(self, r: int, g: int, b: int, a: int = 255) -> Any:
        key = (int(r), int(g), int(b), int(a))
        brush = self.brushes.get(key)
        if brush is None:
            if not hasattr(self.wx, "Brush"):
                return None
            col = self.get_colour(r, g, b, a)
            style = getattr(self.wx, "BRUSHSTYLE_SOLID", 100)
            try:
                brush = self.wx.Brush(col, style)
            except TypeError:
                brush = self.wx.Brush(col)
            self.brushes[key] = brush
        return brush

    def get_font(self, point_size: int, bold: bool = False) -> Any:
        key = (int(point_size), bool(bold))
        font = self.fonts.get(key)
        if font is None and hasattr(self.wx, "Font"):
            try:
                weight = (
                    getattr(self.wx, "FONTWEIGHT_BOLD", 92)
                    if bold
                    else getattr(self.wx, "FONTWEIGHT_NORMAL", 90)
                )
                family = getattr(self.wx, "FONTFAMILY_SWISS", 74)
                style = getattr(self.wx, "FONTSTYLE_NORMAL", 90)
                font = self.wx.Font(int(point_size), family, style, weight)
            except Exception:
                font = None
            self.fonts[key] = font
        return font


class _CanvasPainter:
    """Thin rendering adapter supporting both ``wx.GraphicsContext`` and plain ``wx.DC``."""

    def __init__(
        self,
        wx: Any,
        dc: Any,
        cache: Optional[_GdiResourceCache] = None,
    ) -> None:
        self.wx = wx
        self.dc = dc
        self.cache = cache if cache is not None else _GdiResourceCache(wx)
        self.gc = None
        gc_cls = getattr(wx, "GraphicsContext", None)
        if gc_cls is not None and hasattr(gc_cls, "Create"):
            try:
                self.gc = gc_cls.Create(dc)
            except Exception:
                self.gc = None
        self._last_stroke_key: Optional[Any] = None
        self._last_fill_key: Optional[Any] = None

    def clear(self, r: int, g: int, b: int) -> None:
        """Fill the entire canvas with a solid background color."""
        brush = self.cache.get_brush(r, g, b, 255)
        if brush is not None and hasattr(self.dc, "SetBackground"):
            try:
                self.dc.SetBackground(brush)
            except Exception:
                pass
        if hasattr(self.dc, "Clear"):
            try:
                self.dc.Clear()
            except Exception:
                pass

    def _set_style(
        self,
        stroke: Optional[Tuple[int, int, int, int]] = None,
        fill: Optional[Tuple[int, int, int, int]] = None,
        width: float = 1.0,
        dashed: bool = False,
    ) -> None:
        """Apply cached pen and brush styles to the active graphics context or DC."""
        if self.gc is not None:
            if stroke is not None:
                sr, sg, sb, sa = stroke
                w_bucket = round(max(0.75, float(width)) * 4.0) * 0.25
                s_key = (sr, sg, sb, sa, w_bucket, bool(dashed))
                if s_key != self._last_stroke_key:
                    self.gc.SetPen(self.cache.get_gc_pen(self.gc, sr, sg, sb, sa, w_bucket, dashed))
                    self._last_stroke_key = s_key
            elif self._last_stroke_key != "NONE" and hasattr(self.wx, "TRANSPARENT_PEN"):
                self.gc.SetPen(self.wx.TRANSPARENT_PEN)
                self._last_stroke_key = "NONE"

            if fill is not None:
                if fill != self._last_fill_key:
                    fr, fg, fb, fa = fill
                    self.gc.SetBrush(self.cache.get_brush(fr, fg, fb, fa))
                    self._last_fill_key = fill
            elif self._last_fill_key != "NONE" and hasattr(self.wx, "TRANSPARENT_BRUSH"):
                self.gc.SetBrush(self.wx.TRANSPARENT_BRUSH)
                self._last_fill_key = "NONE"
            return

        if stroke is not None:
            sr, sg, sb, sa = stroke
            w_int = max(1, int(round(width)))
            s_key = (sr, sg, sb, sa, w_int, bool(dashed))
            if s_key != self._last_stroke_key:
                pen = self.cache.get_pen(sr, sg, sb, sa, w_int, dashed)
                if pen is not None and hasattr(self.dc, "SetPen"):
                    self.dc.SetPen(pen)
                self._last_stroke_key = s_key
        elif (
            self._last_stroke_key != "NONE"
            and hasattr(self.wx, "TRANSPARENT_PEN")
            and hasattr(self.dc, "SetPen")
        ):
            self.dc.SetPen(self.wx.TRANSPARENT_PEN)
            self._last_stroke_key = "NONE"

        if fill is not None:
            if fill != self._last_fill_key:
                fr, fg, fb, fa = fill
                brush = self.cache.get_brush(fr, fg, fb, fa)
                if brush is not None and hasattr(self.dc, "SetBrush"):
                    self.dc.SetBrush(brush)
                self._last_fill_key = fill
        elif (
            self._last_fill_key != "NONE"
            and hasattr(self.wx, "TRANSPARENT_BRUSH")
            and hasattr(self.dc, "SetBrush")
        ):
            self.dc.SetBrush(self.wx.TRANSPARENT_BRUSH)
            self._last_fill_key = "NONE"

    def draw_rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        *,
        stroke: Optional[Tuple[int, int, int, int]] = None,
        fill: Optional[Tuple[int, int, int, int]] = None,
        width: float = 1.0,
        dashed: bool = False,
    ) -> None:
        """Draw a rectangle in screen pixel coordinates."""
        self._set_style(stroke=stroke, fill=fill, width=width, dashed=dashed)
        if self.gc is not None:
            self.gc.DrawRectangle(float(x), float(y), float(w), float(h))
        elif hasattr(self.dc, "DrawRectangle"):
            self.dc.DrawRectangle(int(round(x)), int(round(y)), max(1, int(round(w))), max(1, int(round(h))))

    def draw_line(
        self,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        *,
        stroke: Tuple[int, int, int, int],
        width: float = 1.0,
        dashed: bool = False,
    ) -> None:
        """Draw a single line segment in screen pixel coordinates."""
        self._set_style(stroke=stroke, fill=None, width=width, dashed=dashed)
        if self.gc is not None:
            self.gc.StrokeLines([(float(x0), float(y0)), (float(x1), float(y1))])
        elif hasattr(self.dc, "DrawLine"):
            self.dc.DrawLine(int(round(x0)), int(round(y0)), int(round(x1)), int(round(y1)))

    def draw_line_batches(
        self,
        batches: Dict[Tuple[Tuple[int, int, int, int], float], List[Tuple[float, float, float, float]]],
    ) -> None:
        """Draw pre-bucketed line segments using a single batched path/list per style."""
        if not batches:
            return
        if self.gc is not None:
            for (stroke_rgba, width_px), segments in batches.items():
                if not segments:
                    continue
                self._set_style(stroke=stroke_rgba, fill=None, width=width_px, dashed=False)
                path = self.gc.CreatePath()
                move = path.MoveToPoint
                line = path.AddLineToPoint
                for sx0, sy0, sx1, sy1 in segments:
                    move(float(sx0), float(sy0))
                    line(float(sx1), float(sy1))
                self.gc.StrokePath(path)
            return

        has_line_list = hasattr(self.dc, "DrawLineList")
        draw_line = getattr(self.dc, "DrawLine", None)
        for (stroke_rgba, width_px), segments in batches.items():
            if not segments:
                continue
            self._set_style(stroke=stroke_rgba, fill=None, width=width_px, dashed=False)
            if has_line_list:
                pen = self.cache.get_pen(*stroke_rgba, width_px, False)
                int_segs = [
                    (int(round(x0)), int(round(y0)), int(round(x1)), int(round(y1)))
                    for x0, y0, x1, y1 in segments
                ]
                if pen is not None:
                    self.dc.DrawLineList(int_segs, pen)
                else:
                    self.dc.DrawLineList(int_segs)
            elif draw_line is not None:
                for x0, y0, x1, y1 in segments:
                    draw_line(int(round(x0)), int(round(y0)), int(round(x1)), int(round(y1)))

    def draw_polyline(
        self,
        pts: Sequence[Tuple[float, float]],
        *,
        stroke: Tuple[int, int, int, int],
        width: float = 1.0,
        dashed: bool = False,
    ) -> None:
        """Draw an open polyline in screen pixel coordinates."""
        if len(pts) < 2:
            return
        self._set_style(stroke=stroke, fill=None, width=width, dashed=dashed)
        if self.gc is not None:
            self.gc.StrokeLines([(float(x), float(y)) for x, y in pts])
        elif hasattr(self.dc, "DrawLines"):
            self.dc.DrawLines([(int(round(x)), int(round(y))) for x, y in pts])

    def draw_polyline_batches(
        self,
        batches: Dict[Tuple[Tuple[int, int, int, int], float], List[List[Tuple[float, float]]]],
    ) -> None:
        """Draw open polylines grouped by ``(stroke_rgba, width_px)`` in batched paths."""
        if not batches:
            return
        if self.gc is not None:
            for (stroke_rgba, width_px), polys in batches.items():
                if not polys:
                    continue
                self._set_style(stroke=stroke_rgba, fill=None, width=width_px, dashed=False)
                path = self.gc.CreatePath()
                move = path.MoveToPoint
                line = path.AddLineToPoint
                for pts in polys:
                    if len(pts) < 2:
                        continue
                    move(float(pts[0][0]), float(pts[0][1]))
                    for px, py in pts[1:]:
                        line(float(px), float(py))
                self.gc.StrokePath(path)
            return

        draw_lines = getattr(self.dc, "DrawLines", None)
        if draw_lines is None:
            return
        for (stroke_rgba, width_px), polys in batches.items():
            if not polys:
                continue
            self._set_style(stroke=stroke_rgba, fill=None, width=width_px, dashed=False)
            for pts in polys:
                if len(pts) >= 2:
                    draw_lines([(int(round(x)), int(round(y))) for x, y in pts])

    def draw_circle(
        self,
        cx: float,
        cy: float,
        radius_px: float,
        *,
        stroke: Optional[Tuple[int, int, int, int]] = None,
        fill: Optional[Tuple[int, int, int, int]] = None,
        width: float = 1.0,
    ) -> None:
        """Draw a circle centered at ``(cx, cy)`` in screen pixel coordinates."""
        r = max(0.5, float(radius_px))
        self._set_style(stroke=stroke, fill=fill, width=width, dashed=False)
        if self.gc is not None:
            self.gc.DrawEllipse(float(cx) - r, float(cy) - r, 2.0 * r, 2.0 * r)
        elif hasattr(self.dc, "DrawCircle"):
            self.dc.DrawCircle(int(round(cx)), int(round(cy)), max(1, int(round(r))))

    def draw_polygon_with_holes(
        self,
        outer_pts: Sequence[Tuple[float, float]],
        holes_pts: Sequence[Sequence[Tuple[float, float]]] = (),
        *,
        stroke: Optional[Tuple[int, int, int, int]] = None,
        fill: Optional[Tuple[int, int, int, int]] = None,
        width: float = 1.0,
        dashed: bool = False,
    ) -> None:
        """Draw a polygon with optional cutout holes in screen pixel coordinates."""
        if len(outer_pts) < 3:
            return
        self._set_style(stroke=stroke, fill=fill, width=width, dashed=dashed)
        if self.gc is not None:
            path = self.gc.CreatePath()
            move = path.MoveToPoint
            line = path.AddLineToPoint
            close = path.CloseSubpath
            move(float(outer_pts[0][0]), float(outer_pts[0][1]))
            for px, py in outer_pts[1:]:
                line(float(px), float(py))
            close()
            for hole in holes_pts:
                if len(hole) < 3:
                    continue
                move(float(hole[0][0]), float(hole[0][1]))
                for hx, hy in hole[1:]:
                    line(float(hx), float(hy))
                close()
            if fill is not None:
                odd_even = getattr(self.wx, "ODDEVEN_RULE", 1)
                self.gc.FillPath(path, odd_even)
            if stroke is not None:
                self.gc.StrokePath(path)
            return

        if hasattr(self.dc, "DrawPolygon"):
            self.dc.DrawPolygon([(int(round(px)), int(round(py))) for px, py in outer_pts])

    def draw_text(
        self,
        text: str,
        x: float,
        y: float,
        *,
        colour: Tuple[int, int, int, int] = (226, 232, 240, 255),
        point_size: int = 9,
        bold: bool = False,
        center: bool = False,
    ) -> None:
        """Draw text at ``(x, y)`` in screen pixel coordinates."""
        if not text:
            return
        r, g, b, a = colour
        col = self.cache.get_colour(r, g, b, a)
        font = self.cache.get_font(point_size, bold=bold)

        if self.gc is not None:
            if font is not None:
                self.gc.SetFont(font, col)
            tx, ty = float(x), float(y)
            if center and hasattr(self.gc, "GetTextExtent"):
                try:
                    tw, th = self.gc.GetTextExtent(text)[:2]
                    tx -= 0.5 * float(tw)
                    ty -= 0.5 * float(th)
                except Exception:
                    pass
            self.gc.DrawText(str(text), tx, ty)
            return

        if hasattr(self.dc, "SetTextForeground"):
            self.dc.SetTextForeground(col)
        if font is not None and hasattr(self.dc, "SetFont"):
            self.dc.SetFont(font)
        if hasattr(self.dc, "DrawText"):
            self.dc.DrawText(str(text), int(round(x)), int(round(y)))


def create_board_canvas_panel_class(wx: Any) -> type:
    """Create the ``BoardCanvasPanel`` subclass bound to ``wx``."""

    class BoardCanvasPanel(wx.Panel):
        """Interactive double-buffered 2D PCB layout canvas."""

        def __init__(
            self,
            parent: Any,
            view_model: Optional[BoardViewModel] = None,
            selection_state: Optional[BoardSelectionState] = None,
            *,
            allow_heatsink_draw: bool = True,
            on_selection_changed: Optional[Callable[[List[PadHitItem]], None]] = None,
            on_hover_changed: Optional[Callable[[Optional[PadHitItem], float, float], None]] = None,
            on_heatsink_added: Optional[Callable[[Dict[str, Any]], None]] = None,
            on_status_text: Optional[Callable[[str], None]] = None,
        ) -> None:
            style = getattr(wx, "WANTS_CHARS", 0) | getattr(wx, "FULL_REPAINT_ON_RESIZE", 0)
            super().__init__(parent, style=style)

            if hasattr(self, "SetBackgroundStyle") and hasattr(wx, "BG_STYLE_PAINT"):
                try:
                    self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
                except Exception:
                    pass
            if hasattr(self, "SetMinSize"):
                self.SetMinSize((320, 260))

            self.view_model: Optional[BoardViewModel] = view_model
            self.selection_state: BoardSelectionState = (
                selection_state
                if selection_state is not None
                else (
                    BoardSelectionState.from_view_model(view_model)
                    if view_model is not None
                    else BoardSelectionState()
                )
            )
            cw, ch = _read_client_size(self, (640, 480))
            self.viewport = BoardViewport(canvas_w=cw, canvas_h=ch)
            self.allow_heatsink_draw = bool(allow_heatsink_draw)
            self.on_selection_changed = on_selection_changed
            self.on_hover_changed = on_hover_changed
            self.on_heatsink_added = on_heatsink_added
            self.on_status_text = on_status_text

            self._needs_fit = view_model is not None
            self._panning = False
            self._pan_last_px: Tuple[float, float] = (0.0, 0.0)
            self._pan_start_px: Tuple[float, float] = (0.0, 0.0)
            self._pan_button: str = "middle"
            self._pan_force_rebuild = False
            self._zoom_preview_active = False
            self._left_dragging = False
            self._left_down_px: Tuple[float, float] = (0.0, 0.0)
            self._left_drag_cur_px: Tuple[float, float] = (0.0, 0.0)
            self._last_cursor_mm: Tuple[float, float] = (0.0, 0.0)

            self._gdi_cache = _GdiResourceCache(wx)
            self._base_bitmap: Optional[Any] = None
            self._base_cache_key: Optional[Tuple[Any, ...]] = None
            self._base_bitmap_vp: Optional[Tuple[float, float, float, int, int]] = None
            self._base_render_count: int = 0
            self._overlay_render_count: int = 0

            self._pan_timer: Optional[Any] = None
            self._zoom_timer: Optional[Any] = None
            timer_cls = getattr(wx, "Timer", None)
            evt_timer = getattr(wx, "EVT_TIMER", None)
            if timer_cls is not None and evt_timer is not None:
                try:
                    self._pan_timer = timer_cls(self)
                    self._zoom_timer = timer_cls(self)
                    self.Bind(evt_timer, self._on_pan_timer, self._pan_timer)
                    self.Bind(evt_timer, self._on_zoom_timer, self._zoom_timer)
                except Exception:
                    self._pan_timer = None
                    self._zoom_timer = None

            self._bind_events()
            if self.view_model is not None:
                self.fit_board()

        @property
        def base_render_count(self) -> int:
            """Number of full base-layer renders executed."""
            return self._base_render_count

        @property
        def overlay_render_count(self) -> int:
            """Number of dynamic overlay renders executed."""
            return self._overlay_render_count

        def _bind_events(self) -> None:
            """Bind paint, resize, mouse, and keyboard handlers safely."""
            bindings = [
                ("EVT_PAINT", self._on_paint),
                ("EVT_ERASE_BACKGROUND", self._on_erase_background),
                ("EVT_SIZE", self._on_size),
                ("EVT_MOUSEWHEEL", self._on_mouse_wheel),
                ("EVT_LEFT_DOWN", self._on_left_down),
                ("EVT_LEFT_UP", self._on_left_up),
                ("EVT_LEFT_DCLICK", self._on_left_dclick),
                ("EVT_MIDDLE_DOWN", self._on_pan_down),
                ("EVT_MIDDLE_UP", self._on_pan_up),
                ("EVT_RIGHT_DOWN", self._on_right_down),
                ("EVT_RIGHT_UP", self._on_right_up),
                ("EVT_MOTION", self._on_motion),
                ("EVT_LEAVE_WINDOW", self._on_leave_window),
                ("EVT_KEY_DOWN", self._on_key_down),
                ("EVT_CHAR_HOOK", self._on_char_hook),
                ("EVT_MOUSE_CAPTURE_LOST", self._on_capture_lost),
            ]
            for evt_name, handler in bindings:
                evt = getattr(wx, evt_name, None)
                if evt is not None:
                    self.Bind(evt, handler)

        def _safe_refresh(self) -> None:
            """Trigger a repaint without erasing the background."""
            if hasattr(self, "Refresh"):
                try:
                    self.Refresh(False)
                except TypeError:
                    self.Refresh()

        def _safe_release_mouse(self) -> None:
            """Release mouse capture if currently held by this panel."""
            try:
                if hasattr(self, "HasCapture") and self.HasCapture() and hasattr(self, "ReleaseMouse"):
                    self.ReleaseMouse()
            except Exception:
                pass

        def _emit_status(self, text: str) -> None:
            """Forward a formatted status message to ``on_status_text`` if set."""
            if self.on_status_text is not None:
                try:
                    self.on_status_text(text)
                except Exception:
                    pass

        def _invalidate_base_cache(self) -> None:
            """Invalidate the cached offscreen base bitmap."""
            self._base_cache_key = None
            self._zoom_preview_active = False

        def set_view_model(
            self,
            view_model: Optional[BoardViewModel],
            selection_state: Optional[BoardSelectionState] = None,
            fit: bool = True,
        ) -> None:
            """Attach a new :class:`BoardViewModel` and optionally fit the viewport."""
            self.view_model = view_model
            self._invalidate_base_cache()
            if selection_state is not None:
                self.selection_state = selection_state
            elif view_model is not None:
                self.selection_state.sync_with_view_model(view_model)
            if view_model is not None and fit:
                self.fit_board()
            else:
                self._needs_fit = bool(view_model is not None and fit)
                self._safe_refresh()

        def set_selection_state(self, selection_state: BoardSelectionState) -> None:
            """Replace the active selection state and repaint."""
            self.selection_state = selection_state
            self._safe_refresh()

        def fit_board(self) -> None:
            """Fit the full loaded board bounding box into the canvas."""
            if self.view_model is None:
                return
            cw, ch = _read_client_size(self, (self.viewport.canvas_w, self.viewport.canvas_h))
            self.viewport.set_canvas_size(cw, ch)
            bx, by, bw, bh = self.view_model.board_bbox_mm
            if bw <= 0.0 or bh <= 0.0:
                bx, by, bw, bh = -10.0, -10.0, 20.0, 20.0
            self.viewport.fit_bounds(bx, by, bw, bh, padding_frac=0.06)
            self._needs_fit = False
            self._safe_refresh()

        def zoom_in(self, factor: float = 1.25) -> None:
            """Zoom in centered on the canvas."""
            self.viewport.zoom_at(
                0.5 * self.viewport.canvas_w,
                0.5 * self.viewport.canvas_h,
                float(factor),
            )
            self._safe_refresh()

        def zoom_out(self, factor: float = 1.25) -> None:
            """Zoom out centered on the canvas."""
            f = 1.0 / max(1e-3, float(factor))
            self.viewport.zoom_at(
                0.5 * self.viewport.canvas_w,
                0.5 * self.viewport.canvas_h,
                f,
            )
            self._safe_refresh()

        def zoom_to_pad(self, pad_key_or_name: str) -> Optional[PadHitItem]:
            """Zoom and center the viewport on a pad identified by key or display name."""
            if self.view_model is None:
                return None
            pad = self.view_model.find_pad_by_key(pad_key_or_name)
            if pad is None:
                pad = self.view_model.find_pad_by_name(pad_key_or_name)
            if pad is None:
                return None
            bx0, by0, bx1, by1 = pad.bbox_mm
            self.viewport.zoom_to_rect(bx0, by0, bx1, by1, padding_frac=0.35)
            self._safe_refresh()
            return pad

        def zoom_to_net(self, net_name: str) -> bool:
            """Zoom and center the viewport on all copper belonging to ``net_name``."""
            if self.view_model is None or not net_name:
                return False
            bounds = self.view_model.net_bounds_mm(net_name)
            if bounds is None:
                return False
            self.viewport.zoom_to_rect(*bounds, padding_frac=0.15)
            self._safe_refresh()
            return True

        # --------------------------------------------------------------
        # Mouse & Keyboard Handlers
        # --------------------------------------------------------------

        def _on_erase_background(self, event: Any) -> None:
            _ = event

        def _on_size(self, event: Any) -> None:
            cw, ch = _read_client_size(self, (self.viewport.canvas_w, self.viewport.canvas_h))
            self.viewport.set_canvas_size(cw, ch)
            if self._needs_fit and self.view_model is not None:
                self.fit_board()
            else:
                self._safe_refresh()
            if hasattr(event, "Skip"):
                event.Skip()

        def _on_mouse_wheel(self, event: Any) -> None:
            rot = float(getattr(event, "GetWheelRotation", lambda: 0)())
            if rot == 0.0:
                return
            px, py = _get_event_pos(event)
            factor = 1.18 if rot > 0.0 else (1.0 / 1.18)
            self.viewport.zoom_at(px, py, factor)
            self._needs_fit = False
            cw, ch = self.viewport.canvas_w, self.viewport.canvas_h
            if (
                self._supports_bitmap_cache()
                and self._base_bitmap is not None
                and self._zoom_timer is not None
                and self._can_reuse_bitmap_for_zoom(cw, ch)
            ):
                self._zoom_preview_active = True
                try:
                    self._zoom_timer.StartOnce(50)
                except Exception:
                    self._zoom_preview_active = False
            else:
                self._zoom_preview_active = False
            self._safe_refresh()

        def _on_zoom_timer(self, event: Any) -> None:
            _ = event
            self._zoom_preview_active = False
            self._safe_refresh()

        def _on_pan_down(self, event: Any) -> None:
            self._panning = True
            self._pan_force_rebuild = False
            self._zoom_preview_active = False
            pos = _get_event_pos(event)
            self._pan_last_px = pos
            self._pan_start_px = pos
            self._pan_button = "right" if getattr(event, "RightDown", lambda: False)() else "middle"
            if hasattr(self, "CaptureMouse"):
                try:
                    if not (hasattr(self, "HasCapture") and self.HasCapture()):
                        self.CaptureMouse()
                except Exception:
                    pass

        def _on_right_down(self, event: Any) -> None:
            self._on_pan_down(event)
            self._pan_button = "right"

        def _finish_pan(self, event: Any, *, is_right: bool) -> None:
            if self._pan_timer is not None:
                try:
                    self._pan_timer.Stop()
                except Exception:
                    pass
            px, py = _get_event_pos(event)
            drag_px = math.hypot(px - self._pan_start_px[0], py - self._pan_start_px[1])
            self._panning = False
            self._pan_force_rebuild = False
            self._pan_button = "middle"
            self._safe_release_mouse()
            if (
                is_right
                and drag_px <= 4.0
                and self.selection_state.mode == "draw_heatsink_poly"
                and self.allow_heatsink_draw
                and self.selection_state.heatsink_poly_draft
            ):
                self._undo_heatsink_poly_draft()
                return
            self._safe_refresh()

        def _on_pan_up(self, event: Any) -> None:
            is_right = (self._pan_button == "right") or bool(
                getattr(event, "RightUp", lambda: False)()
            )
            self._finish_pan(event, is_right=is_right)

        def _on_right_up(self, event: Any) -> None:
            self._finish_pan(event, is_right=True)

        def _on_pan_timer(self, event: Any) -> None:
            _ = event
            if self._panning:
                self._pan_force_rebuild = True
                self._safe_refresh()

        def _on_left_down(self, event: Any) -> None:
            if hasattr(self, "SetFocus"):
                try:
                    self.SetFocus()
                except Exception:
                    pass
            pos = _get_event_pos(event)
            self._left_dragging = True
            self._left_down_px = pos
            self._left_drag_cur_px = pos
            if hasattr(self, "CaptureMouse"):
                try:
                    if not (hasattr(self, "HasCapture") and self.HasCapture()):
                        self.CaptureMouse()
                except Exception:
                    pass

        def _on_left_up(self, event: Any) -> None:
            self._safe_release_mouse()
            if not self._left_dragging:
                return
            self._left_dragging = False
            px, py = _get_event_pos(event)
            self._left_drag_cur_px = (px, py)
            if self.view_model is None:
                self._safe_refresh()
                return

            down_x, down_y = self._left_down_px
            drag_px = math.hypot(px - down_x, py - down_y)
            x0_mm, y0_mm = self.viewport.screen_to_world(down_x, down_y)
            x1_mm, y1_mm = self.viewport.screen_to_world(px, py)

            additive = bool(
                getattr(event, "ShiftDown", lambda: False)()
                or getattr(event, "ControlDown", lambda: False)()
                or getattr(event, "CmdDown", lambda: False)()
            )

            if self.selection_state.mode == "draw_heatsink" and self.allow_heatsink_draw:
                if drag_px >= 4.0:
                    rect = self.selection_state.normalize_drag_rect(
                        x0_mm, y0_mm, x1_mm, y1_mm, min_size_mm=0.2
                    )
                    if rect is not None:
                        self.view_model.heatsink_regions.append(dict(rect))
                        self.view_model.heatsink_version += 1
                        self.selection_state.selected_heatsink_idx = (
                            len(self.view_model.heatsink_regions) - 1
                        )
                        if self.on_heatsink_added is not None:
                            self.on_heatsink_added(dict(rect))
                        self._emit_status(
                            f"Added heatsink region: X={rect['x_mm']:.2f}, Y={rect['y_mm']:.2f}, "
                            f"{rect['width_mm']:.2f} x {rect['height_mm']:.2f} mm"
                        )
                else:
                    hs_idx = self.selection_state.hit_test_heatsink(
                        self.view_model, x1_mm, y1_mm
                    )
                    self.selection_state.selected_heatsink_idx = hs_idx
                self._safe_refresh()
                return

            if self.selection_state.mode == "draw_heatsink_poly" and self.allow_heatsink_draw:
                if drag_px <= 6.0:
                    if self.selection_state.is_near_heatsink_poly_start(
                        x1_mm, y1_mm, viewport=self.viewport, snap_px=10.0
                    ):
                        self._finish_heatsink_poly_draft()
                        return
                    self.selection_state.add_heatsink_poly_point(x1_mm, y1_mm)
                    self._update_poly_status(x1_mm, y1_mm)
                self._safe_refresh()
                return

            # Pad selection mode
            if drag_px >= 5.0:
                self.selection_state.box_select_pads(
                    self.view_model, x0_mm, y0_mm, x1_mm, y1_mm, additive=additive
                )
            else:
                hit = self.selection_state.hit_test_pad(
                    self.view_model, x1_mm, y1_mm, viewport=self.viewport
                )
                if hit is not None:
                    self.selection_state.toggle_pad(hit.pad_key, additive=additive)
                elif not additive:
                    self.selection_state.toggle_pad("", additive=False)

            selected = self.selection_state.get_selected_pads(self.view_model)
            if self.on_selection_changed is not None:
                self.on_selection_changed(selected)
            self._update_status_for_cursor(x1_mm, y1_mm)
            self._safe_refresh()

        def _on_left_dclick(self, event: Any) -> None:
            if self.view_model is None:
                return
            if self.selection_state.mode == "draw_heatsink_poly" and self.allow_heatsink_draw:
                self._left_dragging = False
                self._safe_release_mouse()
                if len(self.selection_state.heatsink_poly_draft) >= 3:
                    self._finish_heatsink_poly_draft()
                return
            px, py = _get_event_pos(event)
            wx_mm, wy_mm = self.viewport.screen_to_world(px, py)
            hit = self.selection_state.hit_test_pad(
                self.view_model, wx_mm, wy_mm, viewport=self.viewport
            )
            if hit is None:
                self.fit_board()

        def _on_motion(self, event: Any) -> None:
            px, py = _get_event_pos(event)
            if self._panning:
                lx, ly = self._pan_last_px
                dx = px - lx
                dy = py - ly
                if dx == 0.0 and dy == 0.0:
                    return
                self.viewport.pan_by_px(dx, dy)
                self._pan_last_px = (px, py)
                self._needs_fit = False
                self._pan_force_rebuild = False
                if self._pan_timer is not None:
                    try:
                        self._pan_timer.StartOnce(60)
                    except Exception:
                        pass
                self._safe_refresh()
                return

            wx_mm, wy_mm = self.viewport.screen_to_world(px, py)
            self._last_cursor_mm = (wx_mm, wy_mm)

            if self._left_dragging:
                self._left_drag_cur_px = (px, py)
                if self.selection_state.mode == "draw_heatsink" and self.allow_heatsink_draw:
                    x0_mm, y0_mm = self.viewport.screen_to_world(*self._left_down_px)
                    rect = self.selection_state.normalize_drag_rect(
                        x0_mm, y0_mm, wx_mm, wy_mm, min_size_mm=0.0
                    )
                    if rect is not None:
                        self._emit_status(
                            f"Drawing heatsink: X={rect['x_mm']:.2f}, Y={rect['y_mm']:.2f}, "
                            f"W={rect['width_mm']:.2f}, H={rect['height_mm']:.2f} mm"
                        )
                elif self.selection_state.mode == "draw_heatsink_poly" and self.allow_heatsink_draw:
                    self._update_poly_status(wx_mm, wy_mm)
                self._safe_refresh()
                return

            if self.selection_state.mode == "draw_heatsink_poly" and self.allow_heatsink_draw:
                if self.selection_state.hovered_pad_key is not None:
                    self.selection_state.hovered_pad_key = None
                    if self.on_hover_changed is not None:
                        self.on_hover_changed(None, wx_mm, wy_mm)
                self._update_poly_status(wx_mm, wy_mm)
                if self.selection_state.heatsink_poly_draft:
                    self._safe_refresh()
                return

            prev_hover = self.selection_state.hovered_pad_key
            hit = None
            if self.view_model is not None:
                hit = self.selection_state.hit_test_pad(
                    self.view_model, wx_mm, wy_mm, viewport=self.viewport
                )
            self.selection_state.hovered_pad_key = hit.pad_key if hit is not None else None
            if self.on_hover_changed is not None:
                self.on_hover_changed(hit, wx_mm, wy_mm)
            self._update_status_for_cursor(wx_mm, wy_mm, hovered=hit)
            if self.selection_state.hovered_pad_key != prev_hover:
                self._safe_refresh()

        def _on_leave_window(self, event: Any) -> None:
            _ = event
            if self.selection_state.hovered_pad_key is not None:
                self.selection_state.hovered_pad_key = None
                if self.on_hover_changed is not None:
                    self.on_hover_changed(None, *self._last_cursor_mm)
                self._safe_refresh()

        def _on_capture_lost(self, event: Any) -> None:
            _ = event
            self._panning = False
            self._left_dragging = False

        def _finish_heatsink_poly_draft(self) -> Optional[Dict[str, Any]]:
            """Finalize the active polygon heatsink draft and emit ``on_heatsink_added``."""
            if self.view_model is None:
                self.selection_state.clear_heatsink_poly_draft()
                self._safe_refresh()
                return None
            region = self.selection_state.finish_heatsink_poly()
            if region is None:
                self._emit_status(
                    "Polygon heatsink ignored (needs >= 3 non-collinear points with area >= 0.05 mm^2)."
                )
                self._safe_refresh()
                return None
            region_copy = copy.deepcopy(region)
            self.view_model.heatsink_regions.append(region_copy)
            self.view_model.heatsink_version += 1
            self.selection_state.selected_heatsink_idx = (
                len(self.view_model.heatsink_regions) - 1
            )
            if self.on_heatsink_added is not None:
                self.on_heatsink_added(copy.deepcopy(region_copy))
            n_pts = len(region_copy["points_mm"])
            bx0, by0, bx1, by1 = heatsink_region_bbox_mm(region_copy)
            self._emit_status(
                f"Added polygon heatsink ({n_pts} pts, bbox {bx1 - bx0:.2f} x {by1 - by0:.2f} mm)"
            )
            self._safe_refresh()
            return region_copy

        def _undo_heatsink_poly_draft(self) -> Optional[Tuple[float, float]]:
            """Remove the most recently placed polygon draft vertex and refresh overlay."""
            removed = self.selection_state.undo_heatsink_poly_point()
            if removed is not None:
                self._update_poly_status(*self._last_cursor_mm)
                self._safe_refresh()
            return removed

        def _handle_poly_key(self, event: Any) -> bool:
            """Handle Enter/Backspace/Delete/Escape while in ``draw_heatsink_poly`` mode."""
            if not (self.selection_state.mode == "draw_heatsink_poly" and self.allow_heatsink_draw):
                return False
            key = getattr(event, "GetKeyCode", lambda: 0)()
            esc_code = getattr(wx, "WXK_ESCAPE", 27)
            enter_codes = (
                getattr(wx, "WXK_RETURN", 13),
                getattr(wx, "WXK_NUMPAD_ENTER", 370),
            )
            undo_codes = (
                getattr(wx, "WXK_BACK", 8),
                getattr(wx, "WXK_DELETE", 127),
                getattr(wx, "WXK_NUMPAD_DELETE", 391),
            )
            if key == esc_code:
                self._left_dragging = False
                self._panning = False
                self._safe_release_mouse()
                if self.selection_state.heatsink_poly_draft:
                    self.selection_state.clear_heatsink_poly_draft()
                    self._emit_status("Polygon heatsink draft cancelled.")
                    self._safe_refresh()
                return True
            if key in enter_codes:
                if len(self.selection_state.heatsink_poly_draft) >= 3:
                    self._finish_heatsink_poly_draft()
                elif self.selection_state.heatsink_poly_draft:
                    n_pts = len(self.selection_state.heatsink_poly_draft)
                    self._emit_status(
                        f"Heatsink Poly needs at least 3 points to close (currently {n_pts})."
                    )
                return True
            if key in undo_codes:
                self._undo_heatsink_poly_draft()
                return True
            return False

        def _on_char_hook(self, event: Any) -> None:
            find_focus = getattr(wx.Window, "FindFocus", None) if hasattr(wx, "Window") else None
            if callable(find_focus):
                try:
                    focused = find_focus()
                    if focused is not None and focused is not self:
                        if hasattr(event, "Skip"):
                            event.Skip()
                        return
                except Exception:
                    pass
            if self._handle_poly_key(event):
                return
            if hasattr(event, "Skip"):
                event.Skip()

        def _on_key_down(self, event: Any) -> None:
            if self._handle_poly_key(event):
                return
            key = getattr(event, "GetKeyCode", lambda: 0)()
            esc_code = getattr(wx, "WXK_ESCAPE", 27)
            if key == esc_code:
                self._left_dragging = False
                self._panning = False
                self._safe_release_mouse()
                if self.selection_state.selected_pad_keys:
                    self.selection_state.clear_selection()
                    if self.view_model is not None and self.on_selection_changed is not None:
                        self.on_selection_changed([])
                self._safe_refresh()
                return
            if key in (ord("f"), ord("F")):
                self.fit_board()
                return
            if hasattr(event, "Skip"):
                event.Skip()

        def _update_poly_status(self, wx_mm: float, wy_mm: float) -> None:
            """Update status bar text for interactive connected-points polygon drawing."""
            n_pts = len(self.selection_state.heatsink_poly_draft)
            if n_pts == 0:
                self._emit_status(
                    f"Heatsink Poly — click to place first vertex | X={wx_mm:.2f} mm, Y={wy_mm:.2f} mm"
                )
            elif n_pts < 3:
                self._emit_status(
                    f"Heatsink Poly ({n_pts} pts) — click to add ({3 - n_pts} more needed), "
                    f"Backspace/Right-click to undo, Esc to cancel | X={wx_mm:.2f}, Y={wy_mm:.2f} mm"
                )
            else:
                near = self.selection_state.is_near_heatsink_poly_start(
                    wx_mm, wy_mm, viewport=self.viewport, snap_px=10.0
                )
                snap_hint = "CLICK START TO CLOSE | " if near else ""
                self._emit_status(
                    f"Heatsink Poly ({n_pts} pts) — {snap_hint}click to add, click start / "
                    f"double-click / Enter to close, Backspace/Right-click to undo, Esc to cancel"
                )

        def _update_status_for_cursor(
            self,
            wx_mm: float,
            wy_mm: float,
            hovered: Optional[PadHitItem] = None,
        ) -> None:
            """Format status text with cursor coordinates, hovered pad, and selection count."""
            parts = [f"X={wx_mm:.2f} mm, Y={wy_mm:.2f} mm"]
            if hovered is not None:
                net_lbl = hovered.net_name or "(no net)"
                layer_lbl = ", ".join(hovered.layer_names) if hovered.layer_names else "-"
                parts.append(f"Pad: {hovered.name}")
                parts.append(f"Net: {net_lbl}")
                parts.append(f"Layer: {layer_lbl}")
            n_sel = len(self.selection_state.selected_pad_keys)
            if n_sel:
                parts.append(f"Selected: {n_sel}")
            self._emit_status(" | ".join(parts))

        # --------------------------------------------------------------
        # 2D PCB Rendering
        # --------------------------------------------------------------

        def _supports_bitmap_cache(self) -> bool:
            """Return ``True`` when real or mock ``wx.Bitmap`` + ``wx.MemoryDC`` exist."""
            bmp_cls = getattr(wx, "Bitmap", None)
            mdc_cls = getattr(wx, "MemoryDC", None)
            null_bmp = getattr(wx, "NullBitmap", None)
            return (
                bmp_cls is not None
                and mdc_cls is not None
                and null_bmp is not None
                and hasattr(mdc_cls, "SelectObject")
            )

        def _make_base_cache_key(self, cw: int, ch: int) -> Tuple[Any, ...]:
            """Build cache key covering all static base-layer rendering inputs."""
            vm = self.view_model
            st = self.selection_state
            if st._all_layers_implicit and not st._visible_layers and vm is not None:
                vis_layers = frozenset(layer.index for layer in vm.layers)
            else:
                vis_layers = frozenset(st.visible_layers)
            if vm is not None:
                hs_entries = []
                for r in vm.heatsink_regions:
                    if _is_polygon_region(r):
                        hs_entries.append(("poly", heatsink_region_outline_mm(r)))
                    else:
                        hs_entries.append(
                            (
                                "rect",
                                float(r.get("x_mm", 0.0)),
                                float(r.get("y_mm", 0.0)),
                                float(r.get("width_mm", 0.0)),
                                float(r.get("height_mm", 0.0)),
                            )
                        )
                hs_side = str(getattr(vm, "heatsink_side", "bottom") or "bottom").strip().lower()
                hs_sig = (
                    vm.heatsink_version,
                    len(vm.heatsink_regions),
                    hs_side,
                    tuple(hs_entries),
                )
                board_ver = (id(vm), vm.board_version)
            else:
                hs_sig = (0, 0, "bottom", ())
                board_ver = (0, 0)
            return (
                int(cw),
                int(ch),
                round(self.viewport.center_x_mm, 9),
                round(self.viewport.center_y_mm, 9),
                round(self.viewport.scale_px_per_mm, 9),
                vis_layers,
                bool(st.show_vias),
                bool(st.show_labels),
                bool(st.show_heatsink),
                str(st.net_filter or ""),
                hs_sig,
                board_ver,
            )

        def _can_reuse_bitmap_for_pan(self, cw: int, ch: int) -> bool:
            """Return ``True`` if ``_base_bitmap`` matches everything except pan center."""
            if self._base_cache_key is None or self._base_bitmap_vp is None:
                return False
            cur_key = self._make_base_cache_key(cw, ch)
            # Indices 2, 3 are center_x_mm, center_y_mm
            return (
                cur_key[0] == self._base_cache_key[0]
                and cur_key[1] == self._base_cache_key[1]
                and cur_key[4:] == self._base_cache_key[4:]
            )

        def _can_reuse_bitmap_for_zoom(self, cw: int, ch: int) -> bool:
            """Return ``True`` if ``_base_bitmap`` matches everything except pan/zoom."""
            if self._base_cache_key is None or self._base_bitmap_vp is None:
                return False
            cur_key = self._make_base_cache_key(cw, ch)
            # Indices 2, 3, 4 are center_x_mm, center_y_mm, scale_px_per_mm
            return (
                cur_key[0] == self._base_cache_key[0]
                and cur_key[1] == self._base_cache_key[1]
                and cur_key[5:] == self._base_cache_key[5:]
            )

        def _rebuild_base_bitmap(self, cw: int, ch: int, cache_key: Tuple[Any, ...]) -> None:
            """Render the static base layer into a fresh offscreen ``wx.Bitmap``."""
            bmp = wx.Bitmap(max(1, int(cw)), max(1, int(ch)))
            mem_dc = wx.MemoryDC(bmp)
            try:
                self._render_base_to_dc(mem_dc, cw, ch)
            finally:
                mem_dc.SelectObject(wx.NullBitmap)
            self._base_bitmap = bmp
            self._base_cache_key = cache_key
            self._base_bitmap_vp = (
                self.viewport.center_x_mm,
                self.viewport.center_y_mm,
                self.viewport.scale_px_per_mm,
                int(cw),
                int(ch),
            )

        def _on_paint(self, event: Any) -> None:
            _ = event
            dc_cls = (
                getattr(wx, "AutoBufferedPaintDC", None)
                or getattr(wx, "BufferedPaintDC", None)
                or getattr(wx, "PaintDC", None)
            )
            if dc_cls is None:
                return
            dc = dc_cls(self)
            cw, ch = _read_client_size(self, (self.viewport.canvas_w, self.viewport.canvas_h))
            self.viewport.set_canvas_size(cw, ch)
            if self._needs_fit and self.view_model is not None:
                bx, by, bw, bh = self.view_model.board_bbox_mm
                if bw > 0.0 and bh > 0.0:
                    self.viewport.fit_bounds(bx, by, bw, bh, padding_frac=0.06)
                self._needs_fit = False
            self.render_to_dc(dc, cw, ch)

        def render_to_dc(
            self,
            dc: Any,
            width: Optional[int] = None,
            height: Optional[int] = None,
        ) -> None:
            """Render the 2D PCB scene onto ``dc`` using cached base bitmap + dynamic overlay."""
            if width is not None and height is not None:
                self.viewport.set_canvas_size(int(width), int(height))
            cw = self.viewport.canvas_w
            ch = self.viewport.canvas_h

            if self._supports_bitmap_cache():
                # Fast-path 1: instant pan preview by shifting cached base bitmap
                if (
                    self._panning
                    and not self._pan_force_rebuild
                    and self._base_bitmap is not None
                    and self._can_reuse_bitmap_for_pan(cw, ch)
                ):
                    cx0, cy0, scale0, _, _ = self._base_bitmap_vp  # type: ignore[misc]
                    pan_dx_px = int(round((cx0 - self.viewport.center_x_mm) * scale0))
                    pan_dy_px = int(round((cy0 - self.viewport.center_y_mm) * scale0))
                    clear_painter = _CanvasPainter(wx, dc, self._gdi_cache)
                    clear_painter.clear(20, 25, 32)
                    clear_painter.gc = None
                    del clear_painter
                    dc.DrawBitmap(self._base_bitmap, pan_dx_px, pan_dy_px, False)
                    self._render_overlay_to_dc(dc, cw, ch)
                    return

                # Fast-path 2: responsive wheel-zoom preview by scaling cached base bitmap
                if (
                    self._zoom_preview_active
                    and self._base_bitmap is not None
                    and self._can_reuse_bitmap_for_zoom(cw, ch)
                ):
                    cx0, cy0, scale0, _, _ = self._base_bitmap_vp  # type: ignore[misc]
                    ratio = self.viewport.scale_px_per_mm / max(1e-9, scale0)
                    if 0.2 <= ratio <= 5.0:
                        painter = _CanvasPainter(wx, dc, self._gdi_cache)
                        painter.clear(20, 25, 32)
                        if painter.gc is not None and hasattr(painter.gc, "DrawBitmap"):
                            wx0 = cx0 - 0.5 * cw / scale0
                            wy0 = cy0 - 0.5 * ch / scale0
                            sx0, sy0 = self.viewport.world_to_screen(wx0, wy0)
                            painter.gc.DrawBitmap(
                                self._base_bitmap,
                                float(sx0),
                                float(sy0),
                                float(cw) * ratio,
                                float(ch) * ratio,
                            )
                            self._render_overlay_to_dc(dc, cw, ch, painter=painter)
                            return
                        painter.gc = None
                        del painter

                cache_key = self._make_base_cache_key(cw, ch)
                if self._base_bitmap is None or self._base_cache_key != cache_key:
                    self._rebuild_base_bitmap(cw, ch, cache_key)
                self._pan_force_rebuild = False
                dc.DrawBitmap(self._base_bitmap, 0, 0, False)
                self._render_overlay_to_dc(dc, cw, ch)
                return

            # Graceful fallback when running with mock wx lacking Bitmap/MemoryDC
            self._render_base_to_dc(dc, cw, ch)
            self._render_overlay_to_dc(dc, cw, ch)

        def _render_base_to_dc(
            self,
            dc: Any,
            width: Optional[int] = None,
            height: Optional[int] = None,
        ) -> None:
            """Pass 1: Render static board geometry (copper, vias, normal pads, labels, heatsinks)."""
            if width is not None and height is not None:
                self.viewport.set_canvas_size(int(width), int(height))

            self._base_render_count += 1
            painter = _CanvasPainter(wx, dc, self._gdi_cache)
            painter.clear(20, 25, 32)
            painter.draw_rect(
                0, 0, self.viewport.canvas_w, self.viewport.canvas_h,
                fill=(20, 25, 32, 255),
            )

            vm = self.view_model
            if vm is None:
                painter.draw_text(
                    "Open an IPC-2581 PCB file to preview its 2D layout.",
                    0.5 * self.viewport.canvas_w,
                    0.5 * self.viewport.canvas_h,
                    colour=(148, 163, 184, 255),
                    point_size=11,
                    center=True,
                )
                painter.gc = None
                return

            vis_bounds = self.viewport.visible_world_bounds()
            self._draw_board_outline(painter, vm)
            self._draw_copper_layers(painter, vm, vis_bounds)
            self._draw_base_pads(painter, vm, vis_bounds)
            if self.selection_state.show_vias:
                self._draw_vias(painter, vm, vis_bounds)
            if self.selection_state.show_labels and self.viewport.scale_px_per_mm >= 2.5:
                self._draw_component_labels(painter, vm, vis_bounds)
            if self.selection_state.show_heatsink:
                self._draw_heatsinks(painter, vm, vis_bounds)
            painter.gc = None

        def _render_overlay_to_dc(
            self,
            dc: Any,
            width: Optional[int] = None,
            height: Optional[int] = None,
            *,
            painter: Optional[_CanvasPainter] = None,
        ) -> None:
            """Pass 2: Render dynamic overlays (net/selection/hover pad highlights, active drag)."""
            if width is not None and height is not None:
                self.viewport.set_canvas_size(int(width), int(height))

            self._overlay_render_count += 1
            if painter is None:
                painter = _CanvasPainter(wx, dc, self._gdi_cache)

            vm = self.view_model
            if vm is not None:
                vis_bounds = self.viewport.visible_world_bounds()
                self._draw_overlay_pads(painter, vm, vis_bounds)
                self._draw_overlay_heatsink_selection(painter, vm)
            self._draw_heatsink_poly_draft(painter)
            self._draw_active_drag(painter)
            painter.gc = None

        def _world_poly_to_screen(
            self, pts_mm: Sequence[Tuple[float, float]]
        ) -> List[Tuple[float, float]]:
            """Transform a sequence of world mm points to screen pixel tuples."""
            scale = self.viewport.scale_px_per_mm
            cx_mm = self.viewport.center_x_mm
            cy_mm = self.viewport.center_y_mm
            half_w = 0.5 * float(self.viewport.canvas_w)
            half_h = 0.5 * float(self.viewport.canvas_h)
            return [
                ((x - cx_mm) * scale + half_w, (y - cy_mm) * scale + half_h)
                for x, y in pts_mm
            ]

        def _draw_board_outline(self, painter: _CanvasPainter, vm: BoardViewModel) -> None:
            """Draw the board substrate fill and crisp outline."""
            if vm.board_outline_mm and len(vm.board_outline_mm) >= 3:
                outer = self.viewport.project_poly_decimated(
                    vm.board_outline_mm, min_dist_px=1.5, closed=True
                )
                holes = [
                    self.viewport.project_poly_decimated(h, min_dist_px=1.5, closed=True)
                    for h in vm.board_outline_holes_mm
                ]
                painter.draw_polygon_with_holes(
                    outer,
                    holes,
                    stroke=(216, 222, 233, 220),
                    fill=(29, 37, 48, 255),
                    width=1.5,
                )
                return

            bx, by, bw, bh = vm.board_bbox_mm
            if bw > 0.0 and bh > 0.0:
                x0, y0 = self.viewport.world_to_screen(bx, by)
                x1, y1 = self.viewport.world_to_screen(bx + bw, by + bh)
                painter.draw_rect(
                    x0,
                    y0,
                    x1 - x0,
                    y1 - y0,
                    stroke=(216, 222, 233, 220),
                    fill=(29, 37, 48, 255),
                    width=1.5,
                )

        def _draw_copper_layers(
            self,
            painter: _CanvasPainter,
            vm: BoardViewModel,
            vis_bounds: Tuple[float, float, float, float],
        ) -> None:
            """Draw zones, batched tracks, and batched arcs from bottom-most to top-most visible layer."""
            scale = self.viewport.scale_px_per_mm
            cx_mm = self.viewport.center_x_mm
            cy_mm = self.viewport.center_y_mm
            half_w = 0.5 * float(self.viewport.canvas_w)
            half_h = 0.5 * float(self.viewport.canvas_h)
            vx0, vy0, vx1, vy1 = vis_bounds
            net_filter = self.selection_state.net_filter
            active_filter = bool(net_filter and net_filter != "(no net)")

            for layer in reversed(vm.layers):
                if not self.selection_state.is_layer_visible(layer.index):
                    continue
                r, g, b = layer.color_rgb

                # Zones (frustum-culled + screen-space polygon decimation)
                for zone in layer.zones:
                    zb0, zb1, zb2, zb3 = zone.bbox_mm
                    if zb2 < vx0 or zb0 > vx1 or zb3 < vy0 or zb1 > vy1:
                        continue
                    is_hl = active_filter and zone.net_name == net_filter
                    alpha_fill = 110 if is_hl else (28 if active_filter else 62)
                    alpha_edge = 215 if is_hl else (70 if active_filter else 135)
                    outer_px = project_and_decimate_points(
                        zone.outer_mm, cx_mm, cy_mm, scale, half_w, half_h,
                        min_dist_px=1.5, closed=True,
                    )
                    holes_px = [
                        project_and_decimate_points(
                            h, cx_mm, cy_mm, scale, half_w, half_h,
                            min_dist_px=1.5, closed=True,
                        )
                        for h in zone.holes_mm
                    ]
                    painter.draw_polygon_with_holes(
                        outer_px,
                        holes_px,
                        stroke=(r, g, b, alpha_edge),
                        fill=(r, g, b, alpha_fill),
                        width=1.5 if is_hl else 0.9,
                    )

                # Tracks (frustum-culled via precomputed track_bboxes + batched by width/color)
                track_batches: Dict[
                    Tuple[Tuple[int, int, int, int], float], List[Tuple[float, float, float, float]]
                ] = {}
                tracks = layer.tracks
                t_bboxes = layer.track_bboxes
                has_bboxes = len(t_bboxes) == len(tracks)
                for idx, track in enumerate(tracks):
                    x0, y0, x1, y1, w_mm, tnet = track
                    if has_bboxes:
                        tb0, tb1, tb2, tb3 = t_bboxes[idx]
                    else:
                        tb0, tb1, tb2, tb3 = _track_bbox(x0, y0, x1, y1, w_mm)
                    if tb2 < vx0 or tb0 > vx1 or tb3 < vy0 or tb1 > vy1:
                        continue
                    is_hl = active_filter and tnet == net_filter
                    alpha = 235 if is_hl else (68 if active_filter else 190)
                    stroke_rgb = (
                        min(255, r + 55),
                        min(255, g + 55),
                        min(255, b + 55),
                        alpha,
                    ) if is_hl else (r, g, b, alpha)
                    w_bucket = round((max(1.0, w_mm * scale) + (1.0 if is_hl else 0.0)) * 2.0) * 0.5
                    b_key = (stroke_rgb, w_bucket)
                    bucket = track_batches.get(b_key)
                    sx0 = (x0 - cx_mm) * scale + half_w
                    sy0 = (y0 - cy_mm) * scale + half_h
                    sx1 = (x1 - cx_mm) * scale + half_w
                    sy1 = (y1 - cy_mm) * scale + half_h
                    if bucket is None:
                        track_batches[b_key] = [(sx0, sy0, sx1, sy1)]
                    else:
                        bucket.append((sx0, sy0, sx1, sy1))
                painter.draw_line_batches(track_batches)

                # Arcs (frustum-culled + decimated + batched)
                arc_batches: Dict[
                    Tuple[Tuple[int, int, int, int], float], List[List[Tuple[float, float]]]
                ] = {}
                for arc in layer.arcs:
                    ab0, ab1, ab2, ab3 = arc.bbox_mm
                    if ab2 < vx0 or ab0 > vx1 or ab3 < vy0 or ab1 > vy1:
                        continue
                    is_hl = active_filter and arc.net_name == net_filter
                    alpha = 235 if is_hl else (68 if active_filter else 190)
                    pts_px = project_and_decimate_points(
                        arc.points_mm, cx_mm, cy_mm, scale, half_w, half_h,
                        min_dist_px=1.5, closed=False,
                    )
                    w_bucket = round((max(1.0, arc.width_mm * scale) + (1.0 if is_hl else 0.0)) * 2.0) * 0.5
                    b_key = ((r, g, b, alpha), w_bucket)
                    bucket_a = arc_batches.get(b_key)
                    if bucket_a is None:
                        arc_batches[b_key] = [pts_px]
                    else:
                        bucket_a.append(pts_px)
                painter.draw_polyline_batches(arc_batches)

        def _pad_base_rgb(
            self, pad: PadHitItem, vm: BoardViewModel, vis_layers: List[int]
        ) -> Tuple[int, int, int]:
            """Resolve base RGB color for ``pad``."""
            if pad.is_pth and len(pad.layer_indices) > 1:
                return (212, 175, 55)
            l_idx = (
                pad.primary_layer_idx
                if pad.primary_layer_idx in vis_layers
                else vis_layers[0]
            )
            if 0 <= l_idx < len(vm.layers):
                return vm.layers[l_idx].color_rgb
            return (200, 160, 80)

        def _draw_base_pads(
            self,
            painter: _CanvasPainter,
            vm: BoardViewModel,
            vis_bounds: Tuple[float, float, float, float],
        ) -> None:
            """Draw static base pads and drill holes (frustum-culled with LOD)."""
            scale = self.viewport.scale_px_per_mm
            cx_mm = self.viewport.center_x_mm
            cy_mm = self.viewport.center_y_mm
            half_w = 0.5 * float(self.viewport.canvas_w)
            half_h = 0.5 * float(self.viewport.canvas_h)
            vx0, vy0, vx1, vy1 = vis_bounds
            has_filter = bool(self.selection_state.net_filter)

            for pad in vm.pads:
                pb0, pb1, pb2, pb3 = pad.bbox_mm
                if pb2 < vx0 or pb0 > vx1 or pb3 < vy0 or pb1 > vy1:
                    continue
                vis_layers = self.selection_state._pad_visible_layer_indices(pad)
                if not vis_layers:
                    continue

                matches_filter = (not has_filter) or self.selection_state._matches_net_filter(pad)
                r, g, b = self._pad_base_rgb(pad, vm, vis_layers)
                alpha = 230 if matches_filter else 48

                if len(pad.outline_mm) >= 3:
                    outer_px = project_and_decimate_points(
                        pad.outline_mm, cx_mm, cy_mm, scale, half_w, half_h,
                        min_dist_px=1.5, closed=True,
                    )
                    holes_px = [
                        project_and_decimate_points(
                            h, cx_mm, cy_mm, scale, half_w, half_h,
                            min_dist_px=1.5, closed=True,
                        )
                        for h in pad.holes_mm
                    ]
                    painter.draw_polygon_with_holes(
                        outer_px,
                        holes_px,
                        stroke=(r, g, b, min(255, alpha + 25)),
                        fill=(r, g, b, alpha),
                        width=0.9,
                    )
                else:
                    cx_px = (pad.x_mm - cx_mm) * scale + half_w
                    cy_px = (pad.y_mm - cy_mm) * scale + half_h
                    rad_px = max(2.0, 0.25 * (pad.width_mm + pad.height_mm) * scale)
                    painter.draw_circle(
                        cx_px,
                        cy_px,
                        rad_px,
                        stroke=(r, g, b, 230),
                        fill=(r, g, b, alpha),
                        width=1.0,
                    )

                if pad.drill_x_mm > 0.0 and pad.drill_x_mm * scale >= 1.5:
                    cx_px = (pad.x_mm - cx_mm) * scale + half_w
                    cy_px = (pad.y_mm - cy_mm) * scale + half_h
                    drill_r_px = max(1.0, 0.5 * pad.drill_x_mm * scale)
                    painter.draw_circle(cx_px, cy_px, drill_r_px, fill=(20, 25, 32, 255))

        def _draw_overlay_pads(
            self,
            painter: _CanvasPainter,
            vm: BoardViewModel,
            vis_bounds: Tuple[float, float, float, float],
        ) -> None:
            """Draw highlighted same-net, selected, and hovered pads in the dynamic overlay."""
            hl_net = self.selection_state.effective_highlight_net(vm)
            selected_keys = set(self.selection_state.selected_pad_keys)
            hovered_key = self.selection_state.hovered_pad_key
            if not hl_net and not selected_keys and not hovered_key:
                return

            scale = self.viewport.scale_px_per_mm
            cx_mm = self.viewport.center_x_mm
            cy_mm = self.viewport.center_y_mm
            half_w = 0.5 * float(self.viewport.canvas_w)
            half_h = 0.5 * float(self.viewport.canvas_h)
            vx0, vy0, vx1, vy1 = vis_bounds

            candidates = vm.query_pads_in_bounds(vx0, vy0, vx1, vy1)
            for pad in candidates:
                is_selected = pad.pad_key in selected_keys
                is_hovered = pad.pad_key == hovered_key
                is_net_hl = bool(hl_net and pad.net_name == hl_net)
                if not (is_selected or is_hovered or is_net_hl):
                    continue
                pb0, pb1, pb2, pb3 = pad.bbox_mm
                if pb2 < vx0 or pb0 > vx1 or pb3 < vy0 or pb1 > vy1:
                    continue
                vis_layers = self.selection_state._pad_visible_layer_indices(pad)
                if not vis_layers:
                    continue

                r, g, b = self._pad_base_rgb(pad, vm, vis_layers)
                if is_hovered:
                    stroke_col = (248, 250, 252, 245)
                    fill_col = (r, g, b, 235)
                    stroke_w = 2.5
                elif is_selected:
                    stroke_col = (250, 204, 21, 255)
                    fill_col = (r, g, b, 235)
                    stroke_w = 2.5
                else:
                    stroke_col = (56, 189, 248, 240)
                    fill_col = (r, g, b, 230)
                    stroke_w = 1.8

                if len(pad.outline_mm) >= 3:
                    outer_px = project_and_decimate_points(
                        pad.outline_mm, cx_mm, cy_mm, scale, half_w, half_h,
                        min_dist_px=1.5, closed=True,
                    )
                    holes_px = [
                        project_and_decimate_points(
                            h, cx_mm, cy_mm, scale, half_w, half_h,
                            min_dist_px=1.5, closed=True,
                        )
                        for h in pad.holes_mm
                    ]
                    painter.draw_polygon_with_holes(
                        outer_px,
                        holes_px,
                        stroke=stroke_col,
                        fill=fill_col,
                        width=stroke_w,
                    )
                else:
                    cx_px = (pad.x_mm - cx_mm) * scale + half_w
                    cy_px = (pad.y_mm - cy_mm) * scale + half_h
                    rad_px = max(2.0, 0.25 * (pad.width_mm + pad.height_mm) * scale)
                    painter.draw_circle(
                        cx_px,
                        cy_px,
                        rad_px,
                        stroke=stroke_col,
                        fill=fill_col,
                        width=stroke_w,
                    )

                if pad.drill_x_mm > 0.0 and pad.drill_x_mm * scale >= 1.5:
                    cx_px = (pad.x_mm - cx_mm) * scale + half_w
                    cy_px = (pad.y_mm - cy_mm) * scale + half_h
                    drill_r_px = max(1.0, 0.5 * pad.drill_x_mm * scale)
                    painter.draw_circle(cx_px, cy_px, drill_r_px, fill=(20, 25, 32, 255))

        def _draw_vias(
            self,
            painter: _CanvasPainter,
            vm: BoardViewModel,
            vis_bounds: Tuple[float, float, float, float],
        ) -> None:
            """Draw conductive vias with copper ring and LOD-culled drill center."""
            scale = self.viewport.scale_px_per_mm
            cx_mm = self.viewport.center_x_mm
            cy_mm = self.viewport.center_y_mm
            half_w = 0.5 * float(self.viewport.canvas_w)
            half_h = 0.5 * float(self.viewport.canvas_h)
            vx0, vy0, vx1, vy1 = vis_bounds
            net_filter = self.selection_state.net_filter
            active_filter = bool(net_filter and net_filter != "(no net)")

            for via in vm.vias:
                vb0, vb1, vb2, vb3 = via.bbox_mm
                if vb2 < vx0 or vb0 > vx1 or vb3 < vy0 or vb1 > vy1:
                    continue
                if via.layer_indices and not any(
                    self.selection_state.is_layer_visible(idx) for idx in via.layer_indices
                ):
                    continue
                cx_px = (via.x_mm - cx_mm) * scale + half_w
                cy_px = (via.y_mm - cy_mm) * scale + half_h
                outer_px = max(1.5, 0.5 * via.outer_d_mm * scale)
                is_hl = active_filter and via.net_name == net_filter
                ring_col = (56, 189, 248, 245) if is_hl else (203, 213, 225, 210)
                painter.draw_circle(cx_px, cy_px, outer_px, fill=ring_col)
                drill_d_px = via.drill_mm * scale
                if via.drill_mm > 0.0 and drill_d_px >= 1.5 and outer_px >= 2.2:
                    drill_px = min(outer_px * 0.75, 0.5 * drill_d_px)
                    painter.draw_circle(cx_px, cy_px, drill_px, fill=(20, 25, 32, 255))

        def _draw_component_labels(
            self,
            painter: _CanvasPainter,
            vm: BoardViewModel,
            vis_bounds: Tuple[float, float, float, float],
        ) -> None:
            """Draw optional component reference designator labels with density LOD."""
            scale = self.viewport.scale_px_per_mm
            cx_mm = self.viewport.center_x_mm
            cy_mm = self.viewport.center_y_mm
            half_w = 0.5 * float(self.viewport.canvas_w)
            half_h = 0.5 * float(self.viewport.canvas_h)
            vx0, vy0, vx1, vy1 = vis_bounds

            visible_comps = []
            for comp in vm.components:
                cb0, cb1, cb2, cb3 = comp.bbox_mm
                if cb2 < vx0 or cb0 > vx1 or cb3 < vy0 or cb1 > vy1:
                    continue
                if not self.selection_state.is_layer_visible(comp.layer_idx):
                    continue
                visible_comps.append(comp)

            if len(visible_comps) > 60:
                filtered_comps = [
                    c for c in visible_comps
                    if max((c.bbox_mm[2] - c.bbox_mm[0]) * scale, (c.bbox_mm[3] - c.bbox_mm[1]) * scale) >= 14.0
                ]
                if filtered_comps:
                    visible_comps = filtered_comps
                if len(visible_comps) > 120:
                    visible_comps.sort(
                        key=lambda c: (c.bbox_mm[2] - c.bbox_mm[0]) * (c.bbox_mm[3] - c.bbox_mm[1]),
                        reverse=True,
                    )
                    visible_comps = visible_comps[:120]

            for comp in visible_comps:
                cb0, cb1, cb2, cb3 = comp.bbox_mm
                sx = (0.5 * (cb0 + cb2) - cx_mm) * scale + half_w
                sy = (0.5 * (cb1 + cb3) - cy_mm) * scale + half_h
                painter.draw_text(
                    comp.ref,
                    sx,
                    sy,
                    colour=(226, 232, 240, 200),
                    point_size=8,
                    bold=True,
                    center=True,
                )

        def _draw_heatsinks(
            self,
            painter: _CanvasPainter,
            vm: BoardViewModel,
            vis_bounds: Tuple[float, float, float, float],
        ) -> None:
            """Draw native ``Eco1`` and custom user heatsink boundary shapes."""
            scale = self.viewport.scale_px_per_mm
            cx_mm = self.viewport.center_x_mm
            cy_mm = self.viewport.center_y_mm
            half_w = 0.5 * float(self.viewport.canvas_w)
            half_h = 0.5 * float(self.viewport.canvas_h)
            vx0, vy0, vx1, vy1 = vis_bounds

            hs_side = str(getattr(vm, "heatsink_side", "bottom") or "bottom").strip().lower()
            is_top = hs_side == "top"
            side_tag = "Top" if is_top else "Bottom"
            eco_stroke = (251, 146, 60, 220) if is_top else (45, 212, 191, 220)
            eco_fill = (249, 115, 22, 55) if is_top else (20, 184, 166, 55)
            hs_stroke = (251, 146, 60, 245) if is_top else (52, 211, 153, 245)
            hs_fill = (249, 115, 22, 78) if is_top else (16, 185, 129, 78)
            lbl_col = (254, 215, 170, 245) if is_top else (167, 243, 208, 240)

            for eco in vm.native_eco1_rects:
                eb0, eb1, eb2, eb3 = eco.bbox_mm
                if eb2 < vx0 or eb0 > vx1 or eb3 < vy0 or eb1 > vy1:
                    continue
                if len(eco.outline_mm) >= 3:
                    pts_px = project_and_decimate_points(
                        eco.outline_mm, cx_mm, cy_mm, scale, half_w, half_h,
                        min_dist_px=1.5, closed=True,
                    )
                    painter.draw_polygon_with_holes(
                        pts_px,
                        stroke=eco_stroke,
                        fill=eco_fill,
                        width=1.5,
                        dashed=True,
                    )

            for idx, reg in enumerate(vm.heatsink_regions):
                if _is_polygon_region(reg):
                    outline = heatsink_region_outline_mm(reg)
                    if len(outline) < 3:
                        continue
                    bx0, by0, bx1, by1 = heatsink_region_bbox_mm(reg)
                    if bx1 < vx0 or bx0 > vx1 or by1 < vy0 or by0 > vy1:
                        continue
                    pts_px = project_and_decimate_points(
                        outline, cx_mm, cy_mm, scale, half_w, half_h,
                        min_dist_px=1.5, closed=True,
                    )
                    painter.draw_polygon_with_holes(
                        pts_px,
                        stroke=hs_stroke,
                        fill=hs_fill,
                        width=1.5,
                        dashed=True,
                    )
                    lx = pts_px[0][0] + 4.0
                    ly = pts_px[0][1] + 3.0
                    painter.draw_text(
                        f"HS #{idx + 1} ({side_tag})",
                        lx,
                        ly,
                        colour=lbl_col,
                        point_size=8,
                        bold=True,
                    )
                    continue

                x_mm = float(reg["x_mm"])
                y_mm = float(reg["y_mm"])
                w_mm = float(reg["width_mm"])
                h_mm = float(reg["height_mm"])
                if x_mm + w_mm < vx0 or x_mm > vx1 or y_mm + h_mm < vy0 or y_mm > vy1:
                    continue
                x0 = (x_mm - cx_mm) * scale + half_w
                y0 = (y_mm - cy_mm) * scale + half_h
                x1 = (x_mm + w_mm - cx_mm) * scale + half_w
                y1 = (y_mm + h_mm - cy_mm) * scale + half_h
                painter.draw_rect(
                    x0, y0, x1 - x0, y1 - y0,
                    stroke=hs_stroke,
                    fill=hs_fill,
                    width=1.5,
                    dashed=True,
                )
                painter.draw_text(
                    f"HS #{idx + 1} ({side_tag})",
                    x0 + 4.0,
                    y0 + 3.0,
                    colour=lbl_col,
                    point_size=8,
                    bold=True,
                )

        def _draw_overlay_heatsink_selection(
            self,
            painter: _CanvasPainter,
            vm: BoardViewModel,
        ) -> None:
            """Draw active heatsink selection highlight in the dynamic overlay."""
            if not self.selection_state.show_heatsink:
                return
            idx = self.selection_state.selected_heatsink_idx
            if idx is None or not (0 <= idx < len(vm.heatsink_regions)):
                return
            reg = vm.heatsink_regions[idx]
            if _is_polygon_region(reg):
                outline = heatsink_region_outline_mm(reg)
                if len(outline) >= 3:
                    pts_px = self.viewport.project_poly_decimated(
                        outline, min_dist_px=1.5, closed=True
                    )
                    painter.draw_polygon_with_holes(
                        pts_px,
                        stroke=(250, 204, 21, 255),
                        fill=None,
                        width=2.2,
                        dashed=True,
                    )
                return
            x_mm = float(reg["x_mm"])
            y_mm = float(reg["y_mm"])
            w_mm = float(reg["width_mm"])
            h_mm = float(reg["height_mm"])
            x0, y0 = self.viewport.world_to_screen(x_mm, y_mm)
            x1, y1 = self.viewport.world_to_screen(x_mm + w_mm, y_mm + h_mm)
            painter.draw_rect(
                x0, y0, x1 - x0, y1 - y0,
                stroke=(250, 204, 21, 255),
                fill=None,
                width=2.2,
                dashed=True,
            )

        def _draw_heatsink_poly_draft(self, painter: _CanvasPainter) -> None:
            """Draw the in-progress connected-points polygon heatsink in the overlay."""
            if not (self.selection_state.mode == "draw_heatsink_poly" and self.allow_heatsink_draw):
                return
            draft = self.selection_state.heatsink_poly_draft
            if not draft:
                return

            pts_px = self._world_poly_to_screen(draft)
            cur_x_mm, cur_y_mm = self._last_cursor_mm
            cur_px, cur_py = self.viewport.world_to_screen(cur_x_mm, cur_y_mm)
            near_start = self.selection_state.is_near_heatsink_poly_start(
                cur_x_mm, cur_y_mm, viewport=self.viewport, snap_px=10.0
            )

            # Translucent polygon fill preview once >= 3 vertices are placed
            if len(pts_px) >= 3:
                painter.draw_polygon_with_holes(
                    pts_px,
                    stroke=None,
                    fill=(20, 184, 166, 65),
                )

            # Crisp connected polygon edges
            if len(pts_px) >= 2:
                painter.draw_polyline(
                    pts_px,
                    stroke=(45, 212, 191, 255),
                    width=2.0,
                    dashed=False,
                )

            # Live rubber-band segment from last placed vertex to cursor (or start snap point)
            last_px, last_py = pts_px[-1]
            start_px, start_py = pts_px[0]
            target_px, target_py = (start_px, start_py) if near_start else (cur_px, cur_py)
            painter.draw_line(
                last_px,
                last_py,
                target_px,
                target_py,
                stroke=(153, 246, 228, 240),
                width=1.6,
                dashed=True,
            )
            if len(pts_px) >= 3 and not near_start:
                painter.draw_line(
                    cur_px,
                    cur_py,
                    start_px,
                    start_py,
                    stroke=(45, 212, 191, 140),
                    width=1.2,
                    dashed=True,
                )

            # Vertex dots
            for idx, (vx_px, vy_px) in enumerate(pts_px):
                rad = 5.0 if idx == 0 else 4.0
                painter.draw_circle(
                    vx_px,
                    vy_px,
                    rad,
                    stroke=(15, 23, 42, 255),
                    fill=(45, 212, 191, 255),
                    width=1.2,
                )

            # Start-vertex close indicator / glowing snap ring
            if near_start:
                painter.draw_circle(
                    start_px,
                    start_py,
                    10.0,
                    stroke=(250, 204, 21, 255),
                    fill=(250, 204, 21, 65),
                    width=2.2,
                )
                painter.draw_circle(
                    start_px,
                    start_py,
                    4.5,
                    stroke=(255, 255, 255, 255),
                    fill=(250, 204, 21, 255),
                    width=1.4,
                )
            elif len(pts_px) >= 3:
                painter.draw_circle(
                    start_px,
                    start_py,
                    7.5,
                    stroke=(153, 246, 228, 190),
                    fill=None,
                    width=1.3,
                )

        def _draw_active_drag(self, painter: _CanvasPainter) -> None:
            """Draw live marquee selection box or heatsink rubber-band rectangle."""
            if not self._left_dragging:
                return
            dx0, dy0 = self._left_down_px
            dx1, dy1 = self._left_drag_cur_px
            if math.hypot(dx1 - dx0, dy1 - dy0) < 4.0:
                return
            rx = min(dx0, dx1)
            ry = min(dy0, dy1)
            rw = abs(dx1 - dx0)
            rh = abs(dy1 - dy0)

            if self.selection_state.mode == "draw_heatsink" and self.allow_heatsink_draw:
                painter.draw_rect(
                    rx, ry, rw, rh,
                    stroke=(45, 212, 191, 255),
                    fill=(20, 184, 166, 70),
                    width=2.0,
                    dashed=True,
                )
                x0_mm, y0_mm = self.viewport.screen_to_world(dx0, dy0)
                x1_mm, y1_mm = self.viewport.screen_to_world(dx1, dy1)
                wx0 = min(x0_mm, x1_mm)
                wy0 = min(y0_mm, y1_mm)
                ww = abs(x1_mm - x0_mm)
                wh = abs(y1_mm - y0_mm)
                painter.draw_text(
                    f"({wx0:.1f}, {wy0:.1f}) {ww:.1f} x {wh:.1f} mm",
                    rx + 6.0,
                    max(4.0, ry - 18.0),
                    colour=(153, 246, 228, 255),
                    point_size=9,
                    bold=True,
                )
            else:
                painter.draw_rect(
                    rx, ry, rw, rh,
                    stroke=(56, 189, 248, 240),
                    fill=(56, 189, 248, 45),
                    width=1.5,
                    dashed=True,
                )

    return BoardCanvasPanel


def create_board_viewer_widget_class(wx: Any) -> type:
    """Create the ``BoardViewerWidget`` composite panel bound to ``wx``."""
    BoardCanvasPanel = create_board_canvas_panel_class(wx)

    class BoardViewerWidget(wx.Panel):
        """Reusable 2D PCB viewer combining ``BoardCanvasPanel``, toolbar, and status bar."""

        def __init__(
            self,
            parent: Any,
            view_model: Optional[BoardViewModel] = None,
            selection_state: Optional[BoardSelectionState] = None,
            *,
            allow_heatsink_draw: bool = True,
            show_heatsink_controls: bool = True,
            on_selection_changed: Optional[Callable[[List[PadHitItem]], None]] = None,
            on_heatsink_added: Optional[Callable[[Dict[str, Any]], None]] = None,
            on_heatsink_changed: Optional[Callable[[List[Dict[str, Any]]], None]] = None,
            on_filter_changed: Optional[Callable[[], None]] = None,
        ) -> None:
            super().__init__(parent)
            self._allow_heatsink_draw = bool(allow_heatsink_draw)
            self._show_heatsink_controls = bool(show_heatsink_controls)
            self._on_selection_changed_cb = on_selection_changed
            self._on_heatsink_added_cb = on_heatsink_added
            self._on_heatsink_changed_cb = on_heatsink_changed
            self._on_filter_changed_cb = on_filter_changed
            self._syncing_controls = False
            self._net_choices: List[str] = ["All Nets"]

            root = wx.BoxSizer(wx.VERTICAL)

            # Toolbar Row 1: Mode + View + Selection actions
            row1 = wx.BoxSizer(wx.HORIZONTAL)
            if self._allow_heatsink_draw:
                btn_cls = getattr(wx, "ToggleButton", wx.Button)
                self.btn_mode_select = btn_cls(self, label="Select Pads")
                self.btn_mode_heatsink = btn_cls(self, label="Heatsink Rect")
                self.btn_mode_heatsink_poly = btn_cls(self, label="Heatsink Poly")
                evt_toggle = getattr(wx, "EVT_TOGGLEBUTTON", wx.EVT_BUTTON)
                self.btn_mode_select.Bind(evt_toggle, lambda e: self.set_mode("select_pads"))
                self.btn_mode_heatsink.Bind(evt_toggle, lambda e: self.set_mode("draw_heatsink"))
                self.btn_mode_heatsink_poly.Bind(
                    evt_toggle, lambda e: self.set_mode("draw_heatsink_poly")
                )
                if hasattr(self.btn_mode_select, "SetValue"):
                    self.btn_mode_select.SetValue(True)
                row1.Add(self.btn_mode_select, 0, wx.RIGHT, 4)
                row1.Add(self.btn_mode_heatsink, 0, wx.RIGHT, 4)
                row1.Add(self.btn_mode_heatsink_poly, 0, wx.RIGHT, 8)
            else:
                self.btn_mode_select = None
                self.btn_mode_heatsink = None
                self.btn_mode_heatsink_poly = None

            self.btn_fit = wx.Button(self, label="Fit View")
            self.btn_fit.Bind(wx.EVT_BUTTON, lambda e: self.fit_board())
            self.btn_zoom_in = wx.Button(self, label="+")
            self.btn_zoom_in.Bind(wx.EVT_BUTTON, lambda e: self.canvas.zoom_in())
            self.btn_zoom_out = wx.Button(self, label="-")
            self.btn_zoom_out.Bind(wx.EVT_BUTTON, lambda e: self.canvas.zoom_out())
            self.btn_clear_sel = wx.Button(self, label="Clear Sel")
            self.btn_clear_sel.Bind(wx.EVT_BUTTON, lambda e: self.clear_selection())
            for btn in (self.btn_fit, self.btn_zoom_in, self.btn_zoom_out, self.btn_clear_sel):
                row1.Add(btn, 0, wx.RIGHT, 4)

            if self._show_heatsink_controls:
                self.btn_clear_hs = wx.Button(self, label="Clear HS")
                self.btn_clear_hs.Bind(wx.EVT_BUTTON, self._on_clear_heatsinks)
                row1.Add(self.btn_clear_hs, 0, wx.RIGHT, 4)
            else:
                self.btn_clear_hs = None

            root.Add(row1, 0, wx.EXPAND | wx.ALL, 4)

            # Toolbar Row 2: Net Filter + Search + Layer/Overlay Checkboxes
            row2 = wx.BoxSizer(wx.HORIZONTAL)
            row2.Add(
                wx.StaticText(self, label="Net:"),
                0,
                wx.ALIGN_CENTER_VERTICAL | wx.RIGHT,
                4,
            )
            self.net_choice = wx.Choice(self, choices=self._net_choices)
            self.net_choice.SetSelection(0)
            self.net_choice.Bind(wx.EVT_CHOICE, self._on_net_choice_changed)
            row2.Add(self.net_choice, 1, wx.EXPAND | wx.RIGHT, 6)

            row2.Add(
                wx.StaticText(self, label="Find:"),
                0,
                wx.ALIGN_CENTER_VERTICAL | wx.RIGHT,
                4,
            )
            self.search_input = wx.TextCtrl(self, value="")
            if getattr(wx, "EVT_TEXT", None) is not None:
                self.search_input.Bind(wx.EVT_TEXT, self._on_search_changed)
            row2.Add(self.search_input, 1, wx.EXPAND | wx.RIGHT, 4)

            self.btn_find = wx.Button(self, label="Zoom")
            self.btn_find.Bind(wx.EVT_BUTTON, self._on_find_clicked)
            row2.Add(self.btn_find, 0)
            root.Add(row2, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 4)

            # Toolbar Row 3: Layer and overlay toggles
            row3 = wx.BoxSizer(wx.HORIZONTAL)
            self.chk_top = wx.CheckBox(self, label="F.Cu")
            self.chk_inner = wx.CheckBox(self, label="In*")
            self.chk_bottom = wx.CheckBox(self, label="B.Cu")
            self.chk_vias = wx.CheckBox(self, label="Vias")
            self.chk_labels = wx.CheckBox(self, label="Labels")
            self.chk_heatsink = wx.CheckBox(self, label="Heatsink")
            for chk in (
                self.chk_top,
                self.chk_inner,
                self.chk_bottom,
                self.chk_vias,
                self.chk_labels,
                self.chk_heatsink,
            ):
                chk.SetValue(True)
                chk.Bind(wx.EVT_CHECKBOX, self._on_visibility_changed)
                row3.Add(chk, 0, wx.RIGHT, 8)
            row3.AddStretchSpacer()
            self.lbl_heatsink_legend = wx.StaticText(self, label="Heatsink (Bottom)")
            row3.Add(self.lbl_heatsink_legend, 0, wx.ALIGN_CENTER_VERTICAL)
            root.Add(row3, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 4)

            # 2D Canvas
            self.canvas = BoardCanvasPanel(
                self,
                view_model=view_model,
                selection_state=selection_state,
                allow_heatsink_draw=self._allow_heatsink_draw,
                on_selection_changed=self._handle_canvas_selection,
                on_heatsink_added=self._handle_canvas_heatsink_added,
                on_status_text=self._set_status_text,
            )
            root.Add(self.canvas, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 4)

            # Bottom status bar
            self.lbl_status = wx.StaticText(
                self, label="Drag middle/right button to pan, wheel to zoom, click/drag to select."
            )
            root.Add(self.lbl_status, 0, wx.EXPAND | wx.ALL, 4)

            self.SetSizer(root)
            self.set_view_model(view_model, fit=True)

        @property
        def view_model(self) -> Optional[BoardViewModel]:
            """Currently displayed :class:`BoardViewModel`."""
            return self.canvas.view_model

        @property
        def selection_state(self) -> BoardSelectionState:
            """Active :class:`BoardSelectionState`."""
            return self.canvas.selection_state

        def _set_status_text(self, text: str) -> None:
            if hasattr(self, "lbl_status"):
                self.lbl_status.SetLabel(str(text))

        def _sync_layer_checkbox_enablement(self) -> None:
            vm = self.view_model
            n_layers = len(vm.layers) if vm is not None else 0
            self.chk_inner.Enable(n_layers > 2)
            self.chk_bottom.Enable(n_layers >= 2)
            if not self._show_heatsink_controls:
                self.chk_heatsink.SetValue(self.selection_state.show_heatsink)

        def _rebuild_net_choices(self) -> None:
            vm = self.view_model
            nets = list(vm.nets) if vm is not None else []
            if vm is not None and any(not p.net_name for p in vm.pads):
                nets.append("(no net)")
            self._net_choices = ["All Nets"] + nets
            self._syncing_controls = True
            try:
                if hasattr(self.net_choice, "Set"):
                    self.net_choice.Set(self._net_choices)
                else:
                    self.net_choice._choices = list(self._net_choices)
                active_net = self.selection_state.net_filter
                if active_net and active_net in self._net_choices:
                    self.net_choice.SetSelection(self._net_choices.index(active_net))
                else:
                    self.net_choice.SetSelection(0)
            finally:
                self._syncing_controls = False

        def _sync_heatsink_legend(self) -> None:
            vm = self.view_model
            side = str(getattr(vm, "heatsink_side", "bottom") or "bottom").strip().lower()
            label = "Heatsink (Top)" if side == "top" else "Heatsink (Bottom)"
            if hasattr(self, "lbl_heatsink_legend"):
                self.lbl_heatsink_legend.SetLabel(label)
            if hasattr(self, "chk_heatsink") and hasattr(self.chk_heatsink, "SetLabel"):
                self.chk_heatsink.SetLabel(label)

        def update_heatsink_side(self, side: Optional[str] = None) -> None:
            """Update the displayed heatsink side badge and repaint the canvas."""
            vm = self.view_model
            if vm is not None and side is not None:
                norm = str(side or "bottom").strip().lower()
                if hasattr(vm, "update_heatsink_side"):
                    vm.update_heatsink_side(norm)
                else:
                    vm.heatsink_side = norm
                    vm.heatsink_version += 1
            self._sync_heatsink_legend()
            self.canvas._invalidate_base_cache()
            self.canvas._safe_refresh()

        def set_view_model(
            self,
            view_model: Optional[BoardViewModel],
            fit: bool = True,
            selection_state: Optional[BoardSelectionState] = None,
        ) -> None:
            """Update the displayed board model and synchronize toolbar state."""
            self.canvas.set_view_model(
                view_model, selection_state=selection_state, fit=fit
            )
            self._rebuild_net_choices()
            self._sync_layer_checkbox_enablement()
            self._sync_heatsink_legend()
            self._apply_visibility_from_checkboxes(repaint=False)
            self.canvas._safe_refresh()

        def set_mode(self, mode: str) -> None:
            """Switch between ``'select_pads'``, ``'draw_heatsink'``, and ``'draw_heatsink_poly'`` modes."""
            if mode in ("draw_heatsink", "draw_heatsink_poly") and not self._allow_heatsink_draw:
                mode = "select_pads"
            self.selection_state.set_mode(mode)
            self.canvas._left_dragging = False
            if self.btn_mode_select is not None and hasattr(self.btn_mode_select, "SetValue"):
                self.btn_mode_select.SetValue(mode == "select_pads")
            if self.btn_mode_heatsink is not None and hasattr(self.btn_mode_heatsink, "SetValue"):
                self.btn_mode_heatsink.SetValue(mode == "draw_heatsink")
            if (
                self.btn_mode_heatsink_poly is not None
                and hasattr(self.btn_mode_heatsink_poly, "SetValue")
            ):
                self.btn_mode_heatsink_poly.SetValue(mode == "draw_heatsink_poly")
            if mode == "draw_heatsink":
                self._set_status_text("Heatsink Rect mode: drag a rectangle on the PCB.")
            elif mode == "draw_heatsink_poly":
                self._set_status_text(
                    "Heatsink Poly mode: click to add vertices, click start / double-click / "
                    "Enter to close, Backspace/Right-click to undo, Esc to cancel."
                )
            else:
                self._set_status_text("Select Pads mode: click or drag-box pads.")
            self.canvas._safe_refresh()

        def set_net_filter(self, net_name: str) -> None:
            """Filter and highlight pads belonging to ``net_name`` (or all nets when empty)."""
            target = str(net_name or "")
            self.selection_state.net_filter = target
            self.selection_state.highlight_net = target if target != "(no net)" else ""
            self._syncing_controls = True
            try:
                if target and target in self._net_choices:
                    self.net_choice.SetSelection(self._net_choices.index(target))
                else:
                    self.net_choice.SetSelection(0)
            finally:
                self._syncing_controls = False
            self.canvas._safe_refresh()

        def set_search_text(self, text: str, zoom_to_match: bool = False) -> None:
            """Update pad search text and optionally highlight/zoom to the best match."""
            query = str(text or "")
            self.selection_state.search_text = query
            self._syncing_controls = True
            try:
                if self.search_input.GetValue() != query:
                    self.search_input.SetValue(query)
            finally:
                self._syncing_controls = False

            if self.view_model is not None:
                q_low = query.strip().lower()
                if q_low:
                    matches = self.selection_state.filter_pads(self.view_model)
                    exact = next(
                        (
                            p
                            for p in matches
                            if p.name.lower() == q_low or p.pad_key.lower() == q_low
                        ),
                        None,
                    )
                    target = exact or (matches[0] if len(matches) == 1 or zoom_to_match else None)
                    if target is not None:
                        self.selection_state.hovered_pad_key = target.pad_key
                        if zoom_to_match:
                            self.canvas.zoom_to_pad(target.pad_key)
                            self._set_status_text(
                                f"Focused {target.name} ({target.net_name or '(no net)'})"
                            )
                else:
                    self.selection_state.hovered_pad_key = None
            self.canvas._safe_refresh()

        def set_selected_pad_keys(self, pad_keys: Sequence[str]) -> None:
            """Set selected pad keys programmatically and repaint."""
            self.selection_state.set_selected_pads(pad_keys)
            self.canvas._safe_refresh()

        def clear_selection(self) -> None:
            """Clear selected pads and notify listeners."""
            self.selection_state.clear_selection()
            self.canvas._safe_refresh()
            if self._on_selection_changed_cb is not None:
                self._on_selection_changed_cb([])

        def fit_board(self) -> None:
            """Fit the full PCB into the canvas."""
            self.canvas.fit_board()

        def zoom_to_pad(self, pad_key_or_name: str) -> Optional[PadHitItem]:
            """Zoom to a pad by key or display name."""
            return self.canvas.zoom_to_pad(pad_key_or_name)

        def get_selected_descriptors(self) -> List[Dict[str, Any]]:
            """Return upstream-compatible pad descriptors for all selected pads."""
            if self.view_model is None:
                return []
            return self.selection_state.get_selected_descriptors(self.view_model)

        def refresh(self) -> None:
            """Repaint the 2D canvas."""
            self.canvas._safe_refresh()

        def _apply_visibility_from_checkboxes(self, repaint: bool = True) -> None:
            vm = self.view_model
            if vm is not None and vm.layers:
                n = len(vm.layers)
                vis = set()
                if self.chk_top.GetValue():
                    vis.add(0)
                if n >= 2 and self.chk_bottom.GetValue():
                    vis.add(n - 1)
                if n > 2 and self.chk_inner.GetValue():
                    for idx in range(1, n - 1):
                        vis.add(idx)
                self.selection_state.visible_layers = vis
            self.selection_state.show_vias = bool(self.chk_vias.GetValue())
            self.selection_state.show_labels = bool(self.chk_labels.GetValue())
            self.selection_state.show_heatsink = bool(self.chk_heatsink.GetValue())
            if repaint:
                self.canvas._safe_refresh()

        def _on_visibility_changed(self, event: Any) -> None:
            _ = event
            self._apply_visibility_from_checkboxes(repaint=True)

        def _on_net_choice_changed(self, event: Any) -> None:
            _ = event
            if self._syncing_controls:
                return
            idx = self.net_choice.GetSelection()
            net = "" if idx <= 0 or idx >= len(self._net_choices) else self._net_choices[idx]
            self.set_net_filter(net)
            if self._on_filter_changed_cb is not None:
                self._on_filter_changed_cb()

        def _on_search_changed(self, event: Any) -> None:
            _ = event
            if self._syncing_controls:
                return
            self.set_search_text(self.search_input.GetValue(), zoom_to_match=False)
            if self._on_filter_changed_cb is not None:
                self._on_filter_changed_cb()

        def _on_find_clicked(self, event: Any) -> None:
            _ = event
            self.set_search_text(self.search_input.GetValue(), zoom_to_match=True)

        def _handle_canvas_selection(self, pads: List[PadHitItem]) -> None:
            if self._on_selection_changed_cb is not None:
                self._on_selection_changed_cb(pads)

        def _handle_canvas_heatsink_added(self, region: Dict[str, Any]) -> None:
            if self._on_heatsink_added_cb is not None:
                self._on_heatsink_added_cb(region)
            if self._on_heatsink_changed_cb is not None and self.view_model is not None:
                self._on_heatsink_changed_cb(
                    [copy.deepcopy(r) for r in self.view_model.heatsink_regions]
                )

        def _on_clear_heatsinks(self, event: Any) -> None:
            _ = event
            if self.view_model is None:
                return
            self.view_model.update_heatsink_regions([])
            self.selection_state.selected_heatsink_idx = None
            self.canvas._safe_refresh()
            if self._on_heatsink_changed_cb is not None:
                self._on_heatsink_changed_cb([])

    return BoardViewerWidget


def create_visual_pad_picker_dialog_class(
    wx: Any,
    view_model_provider: Optional[Callable[[], Optional[BoardViewModel]]] = None,
) -> type:
    """Create the ``VisualPadPickerDialog`` class bound to ``wx``.

    Exposes the exact same modal API (``ShowModal()``, ``get_selected_pads()``,
    ``get_selected_net()``, ``set_net_filter()``, ``set_search_text()``,
    ``Destroy()``) as upstream ``PadPickerDialog`` while pairing the interactive
    2D PCB viewer on the left with a synchronized pad table on the right.
    """
    BoardViewerWidget = create_board_viewer_widget_class(wx)

    class VisualPadPickerDialog(wx.Dialog):
        """Split 2D PCB + searchable table modal dialog for picking pads."""

        def __init__(
            self,
            parent: Any,
            board_pads: Sequence[Dict[str, Any]],
            initial_net: str = "",
            title: str = "Pick Pads from Board",
            *,
            view_model: Optional[BoardViewModel] = None,
            initial_selected_keys: Optional[Sequence[str]] = None,
        ) -> None:
            dialog_style = (
                getattr(wx, "DEFAULT_DIALOG_STYLE", 0)
                | getattr(wx, "RESIZE_BORDER", 0)
            )
            super().__init__(parent, title=title, style=dialog_style)

            if view_model is None and view_model_provider is not None:
                try:
                    view_model = view_model_provider()
                except Exception:
                    view_model = None
            self._view_model: Optional[BoardViewModel] = view_model

            seen_keys = set()
            self.all_pads: List[Dict[str, Any]] = []
            for raw in (board_pads or ()):
                desc = _normalize_pad_desc(raw)
                ident = desc["pad_key"] or (desc["name"], desc["net_name"], desc["layer"])
                if ident in seen_keys:
                    continue
                seen_keys.add(ident)
                self.all_pads.append(desc)
            self.all_pads.sort(key=lambda p: (p.get("net_name", ""), p.get("name", "")))
            self.filtered_pads: List[Dict[str, Any]] = []

            nets = sorted({p.get("net_name") or "(no net)" for p in self.all_pads})
            self._net_choices: List[str] = ["All Nets"] + nets
            self._selected_idents: List[str] = [
                str(k) for k in (initial_selected_keys or ()) if str(k)
            ]
            self._syncing = False

            root = wx.BoxSizer(wx.VERTICAL)
            split = wx.BoxSizer(wx.HORIZONTAL)

            # Left: Interactive 2D PCB Viewer (when BoardViewModel is available)
            if self._view_model is not None:
                init_state = BoardSelectionState.from_view_model(self._view_model)
                if initial_net and initial_net in nets:
                    init_state.net_filter = initial_net
                    if initial_net != "(no net)":
                        init_state.highlight_net = initial_net
                if self._selected_idents:
                    init_state.set_selected_pads(self._selected_idents)
                self.viewer: Optional[Any] = BoardViewerWidget(
                    self,
                    view_model=self._view_model,
                    selection_state=init_state,
                    allow_heatsink_draw=False,
                    show_heatsink_controls=False,
                    on_selection_changed=self._on_board_selection_changed,
                    on_filter_changed=self._on_viewer_filter_changed,
                )
                split.Add(self.viewer, 3, wx.EXPAND | wx.RIGHT, 8)
            else:
                self.viewer = None

            # Right: Synchronized Filter + Pad List + Summary
            right = wx.BoxSizer(wx.VERTICAL)

            filter_row = wx.BoxSizer(wx.HORIZONTAL)
            filter_row.Add(
                wx.StaticText(self, label="Net:"),
                0,
                wx.ALIGN_CENTER_VERTICAL | wx.RIGHT,
                5,
            )
            self.net_choice = wx.Choice(self, choices=self._net_choices)
            if initial_net and initial_net in nets:
                self.net_choice.SetSelection(self._net_choices.index(initial_net))
            else:
                self.net_choice.SetSelection(0)
            self.net_choice.Bind(wx.EVT_CHOICE, self._on_filter_changed)
            filter_row.Add(self.net_choice, 1, wx.EXPAND | wx.RIGHT, 8)

            filter_row.Add(
                wx.StaticText(self, label="Search:"),
                0,
                wx.ALIGN_CENTER_VERTICAL | wx.RIGHT,
                5,
            )
            self.search_input = wx.TextCtrl(self, value="")
            if getattr(wx, "EVT_TEXT", None) is not None:
                self.search_input.Bind(wx.EVT_TEXT, self._on_filter_changed)
            filter_row.Add(self.search_input, 1, wx.EXPAND)
            right.Add(filter_row, 0, wx.EXPAND | wx.BOTTOM, 6)

            self.pad_list = wx.ListCtrl(self, style=getattr(wx, "LC_REPORT", 0))
            for idx, (col_title, width) in enumerate(
                [("Pad", 160), ("Net", 130), ("Layer", 75)]
            ):
                self.pad_list.InsertColumn(idx, col_title, width=width)
            self.pad_list.SetMinSize((380, 320))
            if getattr(wx, "EVT_LIST_ITEM_SELECTED", None) is not None:
                self.pad_list.Bind(wx.EVT_LIST_ITEM_SELECTED, self._on_table_selection_changed)
            if getattr(wx, "EVT_LIST_ITEM_DESELECTED", None) is not None:
                self.pad_list.Bind(wx.EVT_LIST_ITEM_DESELECTED, self._on_table_selection_changed)
            if getattr(wx, "EVT_LIST_ITEM_ACTIVATED", None) is not None:
                self.pad_list.Bind(wx.EVT_LIST_ITEM_ACTIVATED, self._on_table_item_activated)
            right.Add(self.pad_list, 1, wx.EXPAND | wx.BOTTOM, 6)

            self.lbl_selection_summary = wx.StaticText(self, label="0 pads selected")
            right.Add(self.lbl_selection_summary, 0, wx.EXPAND | wx.BOTTOM, 4)

            split.Add(right, 2, wx.EXPAND)
            root.Add(split, 1, wx.EXPAND | wx.ALL, 8)

            # Dialog Footer Buttons
            btn_row = wx.BoxSizer(wx.HORIZONTAL)
            self.btn_select_all = wx.Button(self, label="Select All")
            self.btn_select_all.Bind(wx.EVT_BUTTON, self._on_select_all)
            btn_row.Add(self.btn_select_all, 0, wx.RIGHT, 6)

            self.btn_clear = wx.Button(self, label="Clear")
            self.btn_clear.Bind(wx.EVT_BUTTON, self._on_clear_selection)
            btn_row.Add(self.btn_clear, 0, wx.RIGHT, 6)

            btn_row.AddStretchSpacer()
            self.btn_ok = wx.Button(self, wx.ID_OK, label="Add Selected")
            self.btn_ok.SetDefault()
            self.btn_ok.Bind(wx.EVT_BUTTON, self._on_ok)
            self.btn_cancel = wx.Button(self, wx.ID_CANCEL, label="Cancel")
            self.btn_cancel.Bind(wx.EVT_BUTTON, self._on_cancel)
            btn_row.Add(self.btn_ok, 0, wx.RIGHT, 6)
            btn_row.Add(self.btn_cancel, 0)
            root.Add(btn_row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

            self.SetSizer(root)
            if self._view_model is not None:
                self.SetSize((1060, 640))
                self.SetMinSize((760, 480))
            else:
                self.SetSize((500, 400))
                self.SetMinSize((420, 320))
            self.Center()
            self._apply_filter()

        def get_selected_net(self) -> str:
            """Return the active net filter, or ``''`` when 'All Nets' is selected."""
            idx = self.net_choice.GetSelection()
            if idx <= 0 or idx >= len(self._net_choices):
                return ""
            return self._net_choices[idx]

        def set_net_filter(self, net_name: str) -> None:
            """Select a net filter programmatically and refresh table & 2D board."""
            if net_name and net_name in self._net_choices:
                self.net_choice.SetSelection(self._net_choices.index(net_name))
            else:
                self.net_choice.SetSelection(0)
            self._apply_filter()

        def set_search_text(self, text: str) -> None:
            """Set search filter text programmatically and refresh table & 2D board."""
            self.search_input.SetValue(str(text or ""))
            self._apply_filter()

        def _read_table_selected_indices(self) -> List[int]:
            indices: List[int] = []
            try:
                idx = self.pad_list.GetFirstSelected()
                while idx != -1:
                    indices.append(idx)
                    idx = self.pad_list.GetNextItem(
                        idx,
                        getattr(wx, "LIST_NEXT_ALL", 0),
                        getattr(wx, "LIST_STATE_SELECTED", 0),
                    )
            except Exception:
                pass
            return indices

        def _update_summary_label(self) -> None:
            n = len(self._selected_idents)
            if n == 0:
                table_n = len(self._read_table_selected_indices())
                n = table_n
            noun = "pad" if n == 1 else "pads"
            self.lbl_selection_summary.SetLabel(f"{n} {noun} selected")

        def _apply_table_selection_from_idents(self) -> None:
            selected_set = set(self._selected_idents)
            self._syncing = True
            try:
                for row_idx, pad in enumerate(self.filtered_pads):
                    ident = _pad_match_ident(pad)
                    self.pad_list.Select(row_idx, ident in selected_set)
            except Exception:
                pass
            finally:
                self._syncing = False
            self._update_summary_label()

        def _apply_filter(self) -> None:
            selected_net = self.get_selected_net()
            query = self.search_input.GetValue().strip().lower()
            filtered: List[Dict[str, Any]] = []
            for pad in self.all_pads:
                pad_net = pad.get("net_name") or "(no net)"
                if selected_net and pad_net != selected_net:
                    continue
                if query:
                    haystack = (
                        f"{pad.get('name', '')} {pad_net} {pad.get('layer', '')}"
                    ).lower()
                    if query not in haystack:
                        continue
                filtered.append(pad)
            self.filtered_pads = filtered

            self._syncing = True
            try:
                self.pad_list.DeleteAllItems()
                for row_idx, pad in enumerate(self.filtered_pads):
                    self.pad_list.InsertItem(row_idx, pad.get("name", ""))
                    self.pad_list.SetItem(row_idx, 1, pad.get("net_name") or "(no net)")
                    self.pad_list.SetItem(row_idx, 2, pad.get("layer", ""))
            except Exception:
                pass
            finally:
                self._syncing = False

            self._apply_table_selection_from_idents()

            if self.viewer is not None and not self._syncing:
                self._syncing = True
                try:
                    self.viewer.set_net_filter(selected_net)
                    self.viewer.set_search_text(self.search_input.GetValue(), zoom_to_match=False)
                finally:
                    self._syncing = False

        def _on_filter_changed(self, event: Any) -> None:
            _ = event
            if self._syncing:
                return
            self._apply_filter()

        def _on_viewer_filter_changed(self) -> None:
            if self._syncing or self.viewer is None:
                return
            self._syncing = True
            try:
                v_net = self.viewer.selection_state.net_filter
                if v_net and v_net in self._net_choices:
                    self.net_choice.SetSelection(self._net_choices.index(v_net))
                else:
                    self.net_choice.SetSelection(0)
                v_search = self.viewer.search_input.GetValue()
                if self.search_input.GetValue() != v_search:
                    self.search_input.SetValue(v_search)
            finally:
                self._syncing = False
            self._apply_filter()

        def _on_board_selection_changed(self, pads: List[PadHitItem]) -> None:
            if self._syncing:
                return
            self._selected_idents = [p.pad_key for p in pads]
            self._apply_table_selection_from_idents()

        def _on_table_selection_changed(self, event: Any) -> None:
            _ = event
            if self._syncing:
                return
            visible_idents = {_pad_match_ident(p) for p in self.filtered_pads}
            kept = [ident for ident in self._selected_idents if ident not in visible_idents]
            for row_idx in self._read_table_selected_indices():
                if 0 <= row_idx < len(self.filtered_pads):
                    ident = _pad_match_ident(self.filtered_pads[row_idx])
                    if ident not in kept:
                        kept.append(ident)
            self._selected_idents = kept
            self._update_summary_label()

            if self.viewer is not None:
                self._syncing = True
                try:
                    self.viewer.set_selected_pad_keys(self._selected_idents)
                finally:
                    self._syncing = False

        def _on_table_item_activated(self, event: Any) -> None:
            try:
                row_idx = int(event.GetIndex())
            except Exception:
                return
            if 0 <= row_idx < len(self.filtered_pads) and self.viewer is not None:
                pad = self.filtered_pads[row_idx]
                key = pad.get("pad_key") or pad.get("name") or ""
                if key:
                    self.viewer.zoom_to_pad(key)

        def _on_select_all(self, event: Any) -> None:
            _ = event
            visible_idents = [_pad_match_ident(p) for p in self.filtered_pads]
            seen = set(self._selected_idents)
            for ident in visible_idents:
                if ident not in seen:
                    self._selected_idents.append(ident)
                    seen.add(ident)
            self._apply_table_selection_from_idents()
            if self.viewer is not None:
                self._syncing = True
                try:
                    self.viewer.set_selected_pad_keys(self._selected_idents)
                finally:
                    self._syncing = False

        def _on_clear_selection(self, event: Any) -> None:
            _ = event
            self._selected_idents = []
            self._apply_table_selection_from_idents()
            if self.viewer is not None:
                self._syncing = True
                try:
                    self.viewer.clear_selection()
                finally:
                    self._syncing = False

        def _on_ok(self, event: Any) -> None:
            _ = event
            try:
                self.EndModal(wx.ID_OK)
            except Exception:
                pass

        def _on_cancel(self, event: Any) -> None:
            _ = event
            try:
                self.EndModal(wx.ID_CANCEL)
            except Exception:
                pass

        def get_selected_pads(self) -> List[Dict[str, Any]]:
            """Return deep-copied pad descriptors for all selected pads."""
            indices = self._read_table_selected_indices()
            if indices:
                visible_selected = [
                    copy.deepcopy(self.filtered_pads[idx])
                    for idx in indices
                    if 0 <= idx < len(self.filtered_pads)
                ]
                visible_idents = {_pad_match_ident(p) for p in self.filtered_pads}
                extra = []
                by_ident = {_pad_match_ident(p): p for p in self.all_pads}
                for ident in self._selected_idents:
                    if ident not in visible_idents and ident in by_ident:
                        extra.append(copy.deepcopy(by_ident[ident]))
                return visible_selected + extra

            if self._selected_idents:
                by_ident = {_pad_match_ident(p): p for p in self.all_pads}
                return [
                    copy.deepcopy(by_ident[ident])
                    for ident in self._selected_idents
                    if ident in by_ident
                ]
            return []

    return VisualPadPickerDialog


__all__ = [
    "WX_INSTALL_MESSAGE",
    "create_board_canvas_panel_class",
    "create_board_viewer_widget_class",
    "create_visual_pad_picker_dialog_class",
]
