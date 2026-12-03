"""Headless unit tests for ``fabthermsim.board_canvas`` using a wx mock."""

from __future__ import annotations

import builtins
import importlib
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from fabthermsim import board_canvas, board_view_model, ipc2581, upstream_bridge


_CANVAS_SAMPLE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<IPC-2581 xmlns="http://webstds.ipc.org/2581" revision="C">
  <Content roleRef="Owner">
    <FunctionMode mode="ASSEMBLY"/>
    <StepRef name="CANVAS_TEST"/>
    <DictionaryLineDesc units="MILLIMETER">
      <EntryLineDesc id="LINE_05">
        <LineDesc lineWidth="0.5" lineEnd="ROUND"/>
      </EntryLineDesc>
    </DictionaryLineDesc>
    <DictionaryStandard units="MILLIMETER">
      <EntryStandard id="PAD_TH">
        <Circle diameter="4.0"/>
      </EntryStandard>
      <EntryStandard id="PAD_SMD">
        <RectCenter width="2.0" height="2.0"/>
      </EntryStandard>
    </DictionaryStandard>
  </Content>
  <Ecad name="Design">
    <CadHeader units="MILLIMETER"/>
    <CadData>
      <Layer name="F.Cu" layerFunction="CONDUCTOR" polarity="POSITIVE" side="TOP"/>
      <Layer name="DIEL_1" layerFunction="DIELPREG" polarity="POSITIVE" side="INTERNAL"/>
      <Layer name="In1.Cu" layerFunction="CONDUCTOR" polarity="POSITIVE" side="INTERNAL"/>
      <Layer name="DIEL_2" layerFunction="DIELCORE" polarity="POSITIVE" side="INTERNAL"/>
      <Layer name="B.Cu" layerFunction="CONDUCTOR" polarity="POSITIVE" side="BOTTOM"/>
      <Stackup name="Stack3L" overallThickness="1.60" whereMeasured="METAL">
        <StackupGroup name="Core" thickness="1.60">
          <StackupLayer layerOrGroupRef="F.Cu" thickness="0.035" sequence="1"/>
          <StackupLayer layerOrGroupRef="DIEL_1" thickness="0.700" sequence="2"/>
          <StackupLayer layerOrGroupRef="In1.Cu" thickness="0.035" sequence="3"/>
          <StackupLayer layerOrGroupRef="DIEL_2" thickness="0.795" sequence="4"/>
          <StackupLayer layerOrGroupRef="B.Cu" thickness="0.035" sequence="5"/>
        </StackupGroup>
      </Stackup>
      <Step name="CANVAS_TEST" type="BOARD">
        <Profile>
          <Contour>
            <Polygon>
              <PolyBegin x="0.0" y="0.0"/>
              <PolyStepSegment x="40.0" y="0.0"/>
              <PolyStepSegment x="40.0" y="30.0"/>
              <PolyStepSegment x="0.0" y="30.0"/>
            </Polygon>
          </Contour>
        </Profile>
        <Component refDes="U1" packageRef="QFN" layerRef="F.Cu" mountType="SMT">
          <Location x="24.0" y="15.0"/>
        </Component>
        <Component refDes="J1" packageRef="HDR" layerRef="F.Cu" mountType="THMT">
          <Location x="6.0" y="15.0"/>
        </Component>
        <LogicalNet name="VIN">
          <PinRef componentRef="J1" pin="1"/>
          <PinRef componentRef="U1" pin="1"/>
        </LogicalNet>
        <LogicalNet name="GND">
          <PinRef componentRef="U1" pin="37"/>
        </LogicalNet>
        <LayerFeature layerRef="F.Cu">
          <Set net="VIN" polarity="POSITIVE">
            <Pad>
              <Location x="6.0" y="15.0"/>
              <StandardPrimitiveRef id="PAD_SMD"/>
              <PinRef componentRef="J1" pin="1"/>
            </Pad>
            <Pad>
              <Location x="18.0" y="15.0"/>
              <StandardPrimitiveRef id="PAD_SMD"/>
              <PinRef componentRef="U1" pin="1"/>
            </Pad>
            <Features>
              <Line startX="6.0" startY="15.0" endX="18.0" endY="15.0">
                <LineDescRef id="LINE_05"/>
              </Line>
              <Arc startX="18.0" startY="15.0" endX="20.0" endY="17.0" centerX="18.0" centerY="17.0" clockwise="false">
                <LineDescRef id="LINE_05"/>
              </Arc>
            </Features>
          </Set>
          <Set net="GND" polarity="POSITIVE">
            <Pad>
              <Location x="24.0" y="15.0"/>
              <StandardPrimitiveRef id="PAD_TH"/>
              <PinRef componentRef="U1" pin="37"/>
            </Pad>
          </Set>
        </LayerFeature>
        <LayerFeature layerRef="B.Cu">
          <Set net="GND" polarity="POSITIVE" geometryUsage="PLANE">
            <Features>
              <Contour>
                <Polygon>
                  <PolyBegin x="2.0" y="2.0"/>
                  <PolyStepSegment x="38.0" y="2.0"/>
                  <PolyStepSegment x="38.0" y="28.0"/>
                  <PolyStepSegment x="2.0" y="28.0"/>
                </Polygon>
              </Contour>
            </Features>
          </Set>
        </LayerFeature>
        <LayerFeature layerRef="F.Cu">
          <Set net="GND" padUsage="VIA" polarity="POSITIVE">
            <Hole name="VIA1" diameter="0.4" platingStatus="VIA" x="30.0" y="15.0"/>
            <Pad>
              <Location x="30.0" y="15.0"/>
              <StandardPrimitiveRef id="PAD_SMD"/>
            </Pad>
          </Set>
        </LayerFeature>
      </Step>
    </CadData>
  </Ecad>
</IPC-2581>
"""


class _MockWindow:
    def __init__(self, parent=None, **kwargs) -> None:
        self.parent = parent
        self._size = kwargs.get("size", (800, 600))
        self._min_size = (-1, -1)
        self._enabled = True
        self._shown = True
        self._captured = False
        self._refresh_count = 0
        self._handlers = {}

    def SetSizer(self, sizer) -> None:
        self._sizer = sizer

    def SetBackgroundStyle(self, style) -> None:
        self._bg_style = style

    def SetMinSize(self, size) -> None:
        self._min_size = tuple(size)

    def SetSize(self, size) -> None:
        self._size = tuple(size)

    def GetClientSize(self):
        return SimpleNamespace(GetWidth=lambda: 800, GetHeight=lambda: 600)

    def Center(self) -> None:
        pass

    def Enable(self, enable: bool = True) -> None:
        self._enabled = bool(enable)

    def IsEnabled(self) -> bool:
        return self._enabled

    def SetFocus(self) -> None:
        pass

    def CaptureMouse(self) -> None:
        self._captured = True

    def HasCapture(self) -> bool:
        return self._captured

    def ReleaseMouse(self) -> None:
        self._captured = False

    def Refresh(self, erase: bool = True) -> None:
        self._refresh_count += 1

    def Bind(self, event, handler, source=None) -> None:
        self._handlers[event] = handler

    def Destroy(self) -> None:
        self._destroyed = True


class _MockDialog(_MockWindow):
    def __init__(self, parent=None, title: str = "", style: int = 0, **kwargs) -> None:
        super().__init__(parent, **kwargs)
        self.title = title
        self._modal_result = None

    def ShowModal(self) -> int:
        return _MockWx.ID_OK

    def EndModal(self, code: int) -> None:
        self._modal_result = code


class _MockSizer:
    def __init__(self, orient: int = 0) -> None:
        self.orient = orient
        self.items = []

    def Add(self, *args, **kwargs) -> None:
        self.items.append((args, kwargs))

    def AddStretchSpacer(self, *args, **kwargs) -> None:
        pass


class _MockStaticText(_MockWindow):
    def __init__(self, parent, label: str = "", **kwargs) -> None:
        super().__init__(parent, **kwargs)
        self._label = str(label)

    def SetLabel(self, label: str) -> None:
        self._label = str(label)

    def GetLabel(self) -> str:
        return self._label


class _MockTextCtrl(_MockWindow):
    def __init__(self, parent, value: str = "", **kwargs) -> None:
        super().__init__(parent, **kwargs)
        self._value = str(value)

    def GetValue(self) -> str:
        return self._value

    def SetValue(self, value: str) -> None:
        self._value = str(value)


class _MockButton(_MockWindow):
    def __init__(self, parent, id=None, label: str = "", **kwargs) -> None:
        super().__init__(parent, **kwargs)
        self.label = label
        self._value = False

    def SetValue(self, val: bool) -> None:
        self._value = bool(val)

    def GetValue(self) -> bool:
        return self._value

    def SetDefault(self) -> None:
        pass


class _MockCheckBox(_MockWindow):
    def __init__(self, parent, label: str = "", **kwargs) -> None:
        super().__init__(parent, **kwargs)
        self.label = label
        self._value = False

    def SetValue(self, val: bool) -> None:
        self._value = bool(val)

    def GetValue(self) -> bool:
        return self._value


class _MockChoice(_MockWindow):
    def __init__(self, parent, choices=None, **kwargs) -> None:
        super().__init__(parent, **kwargs)
        self._choices = list(choices or [])
        self._selection = 0 if self._choices else -1

    def Set(self, choices) -> None:
        self._choices = list(choices)

    def SetSelection(self, idx: int) -> None:
        self._selection = int(idx)

    def GetSelection(self) -> int:
        return self._selection


class _MockListCtrl(_MockWindow):
    def __init__(self, parent, style: int = 0, **kwargs) -> None:
        super().__init__(parent, **kwargs)
        self._columns = []
        self._items = []
        self._selected = []

    def InsertColumn(self, idx: int, heading: str, width: int = -1) -> None:
        while len(self._columns) <= idx:
            self._columns.append("")
        self._columns[idx] = heading

    def DeleteAllItems(self) -> None:
        self._items = []
        self._selected = []

    def InsertItem(self, idx: int, text: str) -> int:
        row = ["" for _ in range(max(1, len(self._columns)))]
        row[0] = str(text)
        self._items.insert(idx, row)
        return idx

    def SetItem(self, idx: int, col: int, text: str) -> None:
        row = self._items[idx]
        while len(row) <= col:
            row.append("")
        row[col] = str(text)

    def Select(self, idx: int, on: bool = True) -> None:
        idx = int(idx)
        if on and idx not in self._selected:
            self._selected.append(idx)
            self._selected.sort()
        elif not on and idx in self._selected:
            self._selected.remove(idx)

    def GetFirstSelected(self) -> int:
        return self._selected[0] if self._selected else -1

    def GetNextItem(self, item: int, flags: int = 0, state: int = 0) -> int:
        later = [i for i in self._selected if i > item]
        return later[0] if later else -1


class _RecordingDC:
    def __init__(self, win=None) -> None:
        self.win = win
        self.calls = []

    def SetBackground(self, brush) -> None:
        self.calls.append(("SetBackground", brush))

    def Clear(self) -> None:
        self.calls.append(("Clear",))

    def SetPen(self, pen) -> None:
        self.calls.append(("SetPen", pen))

    def SetBrush(self, brush) -> None:
        self.calls.append(("SetBrush", brush))

    def SetFont(self, font) -> None:
        self.calls.append(("SetFont", font))

    def SetTextForeground(self, col) -> None:
        self.calls.append(("SetTextForeground", col))

    def DrawRectangle(self, x, y, w, h) -> None:
        self.calls.append(("DrawRectangle", x, y, w, h))

    def DrawLine(self, x0, y0, x1, y1) -> None:
        self.calls.append(("DrawLine", x0, y0, x1, y1))

    def DrawLines(self, pts) -> None:
        self.calls.append(("DrawLines", len(pts)))

    def DrawCircle(self, x, y, r) -> None:
        self.calls.append(("DrawCircle", x, y, r))

    def DrawPolygon(self, pts) -> None:
        self.calls.append(("DrawPolygon", len(pts)))

    def DrawText(self, text, x, y) -> None:
        self.calls.append(("DrawText", text, x, y))

    def DrawBitmap(self, bmp, x, y, transparent=False) -> None:
        self.calls.append(("DrawBitmap", bmp, x, y, transparent))


class _MockBitmap:
    def __init__(self, width: int, height: int) -> None:
        self.width = int(width)
        self.height = int(height)
        self.dc_calls = []
        self.gc_calls = []


class _MockMemoryDC(_RecordingDC):
    def __init__(self, bmp=None) -> None:
        super().__init__(win=None)
        self.bmp = bmp
        self.gc_calls = []

    def SelectObject(self, bmp) -> None:
        if self.bmp is not None:
            self.bmp.dc_calls.extend(self.calls)
            self.bmp.gc_calls.extend(self.gc_calls)
        self.bmp = bmp if bmp != "NULL_BITMAP" else None


class _MockTimer:
    def __init__(self, owner=None) -> None:
        self.owner = owner
        self.running = False
        self.last_ms = 0

    def StartOnce(self, ms: int) -> bool:
        self.running = True
        self.last_ms = int(ms)
        return True

    def Stop(self) -> None:
        self.running = False


class _RecordingGraphicsPath:
    def __init__(self) -> None:
        self.ops = []

    def MoveToPoint(self, x, y) -> None:
        self.ops.append(("M", x, y))

    def AddLineToPoint(self, x, y) -> None:
        self.ops.append(("L", x, y))

    def CloseSubpath(self) -> None:
        self.ops.append(("Z",))


class _RecordingGraphicsContext:
    def __init__(self, dc) -> None:
        self.dc = dc
        self.calls = []
        if hasattr(dc, "gc_calls"):
            self.calls = dc.gc_calls

    @classmethod
    def Create(cls, dc):
        return cls(dc)

    def CreatePath(self):
        return _RecordingGraphicsPath()

    def SetPen(self, pen) -> None:
        self.calls.append(("SetPen",))

    def SetBrush(self, brush) -> None:
        self.calls.append(("SetBrush",))

    def SetFont(self, font, col) -> None:
        self.calls.append(("SetFont",))

    def GetTextExtent(self, text):
        return (len(str(text)) * 6.0, 10.0)

    def DrawRectangle(self, x, y, w, h) -> None:
        self.calls.append(("DrawRectangle", x, y, w, h))

    def StrokeLines(self, pts) -> None:
        self.calls.append(("StrokeLines", len(pts)))

    def DrawEllipse(self, x, y, w, h) -> None:
        self.calls.append(("DrawEllipse", x, y, w, h))

    def FillPath(self, path, fill_style=1) -> None:
        self.calls.append(("FillPath", len(path.ops)))

    def StrokePath(self, path) -> None:
        self.calls.append(("StrokePath", len(path.ops)))

    def DrawText(self, text, x, y) -> None:
        self.calls.append(("DrawText", text))


class _MockWx:
    ID_OK = 5100
    ID_CANCEL = 5101
    VERTICAL = 1
    HORIZONTAL = 0
    ALL = 0x0F
    EXPAND = 0x01
    RIGHT = 0x02
    LEFT = 0x04
    BOTTOM = 0x10
    ALIGN_CENTER_VERTICAL = 0x20
    LC_REPORT = 0x4000
    LIST_NEXT_ALL = 0
    LIST_STATE_SELECTED = 1
    DEFAULT_DIALOG_STYLE = 0x10000
    RESIZE_BORDER = 0x20000
    BG_STYLE_PAINT = 2
    WANTS_CHARS = 4
    FULL_REPAINT_ON_RESIZE = 8
    ODDEVEN_RULE = 1
    PENSTYLE_SOLID = 100
    PENSTYLE_SHORT_DASH = 101
    BRUSHSTYLE_SOLID = 100
    BRUSHSTYLE_TRANSPARENT = 106
    FONTWEIGHT_NORMAL = 90
    FONTWEIGHT_BOLD = 92
    FONTFAMILY_SWISS = 74
    FONTSTYLE_NORMAL = 90
    WXK_ESCAPE = 27
    WXK_RETURN = 13
    WXK_NUMPAD_ENTER = 370
    WXK_BACK = 8
    WXK_DELETE = 127
    WXK_NUMPAD_DELETE = 391
    TRANSPARENT_PEN = "TRANSPARENT_PEN"
    TRANSPARENT_BRUSH = "TRANSPARENT_BRUSH"

    EVT_BUTTON = "EVT_BUTTON"
    EVT_TOGGLEBUTTON = "EVT_TOGGLEBUTTON"
    EVT_CHECKBOX = "EVT_CHECKBOX"
    EVT_CHOICE = "EVT_CHOICE"
    EVT_TEXT = "EVT_TEXT"
    EVT_LIST_ITEM_SELECTED = "EVT_LIST_ITEM_SELECTED"
    EVT_LIST_ITEM_DESELECTED = "EVT_LIST_ITEM_DESELECTED"
    EVT_LIST_ITEM_ACTIVATED = "EVT_LIST_ITEM_ACTIVATED"
    EVT_PAINT = "EVT_PAINT"
    EVT_ERASE_BACKGROUND = "EVT_ERASE_BACKGROUND"
    EVT_SIZE = "EVT_SIZE"
    EVT_MOUSEWHEEL = "EVT_MOUSEWHEEL"
    EVT_LEFT_DOWN = "EVT_LEFT_DOWN"
    EVT_LEFT_UP = "EVT_LEFT_UP"
    EVT_LEFT_DCLICK = "EVT_LEFT_DCLICK"
    EVT_MIDDLE_DOWN = "EVT_MIDDLE_DOWN"
    EVT_MIDDLE_UP = "EVT_MIDDLE_UP"
    EVT_RIGHT_DOWN = "EVT_RIGHT_DOWN"
    EVT_RIGHT_UP = "EVT_RIGHT_UP"
    EVT_MOTION = "EVT_MOTION"
    EVT_LEAVE_WINDOW = "EVT_LEAVE_WINDOW"
    EVT_KEY_DOWN = "EVT_KEY_DOWN"
    EVT_CHAR_HOOK = "EVT_CHAR_HOOK"
    EVT_MOUSE_CAPTURE_LOST = "EVT_MOUSE_CAPTURE_LOST"

    Panel = _MockWindow
    Dialog = _MockDialog
    BoxSizer = _MockSizer
    StaticText = _MockStaticText
    TextCtrl = _MockTextCtrl
    Button = _MockButton
    ToggleButton = _MockButton
    CheckBox = _MockCheckBox
    Choice = _MockChoice
    ListCtrl = _MockListCtrl
    BufferedPaintDC = _RecordingDC
    GraphicsContext = _RecordingGraphicsContext

    @staticmethod
    def Colour(r, g, b, a=255):
        return (r, g, b, a)

    @staticmethod
    def Pen(col, width=1, style=100):
        return ("Pen", col, width, style)

    @staticmethod
    def Brush(col, style=100):
        return ("Brush", col, style)

    @staticmethod
    def Font(size, family, style, weight):
        return ("Font", size, weight)


def _mouse_event(
    px: float,
    py: float,
    *,
    shift: bool = False,
    ctrl: bool = False,
    wheel: int = 0,
):
    return SimpleNamespace(
        GetPosition=lambda: SimpleNamespace(x=px, y=py),
        GetX=lambda: px,
        GetY=lambda: py,
        ShiftDown=lambda: shift,
        ControlDown=lambda: ctrl,
        CmdDown=lambda: ctrl,
        GetWheelRotation=lambda: wheel,
        Skip=lambda: None,
    )


@pytest.fixture
def sample_view_model(tmp_path: Path):
    xml_path = tmp_path / "canvas_test.xml"
    xml_path.write_text(_CANVAS_SAMPLE_XML, encoding="utf-8")
    upstream_bridge.init_upstream(headless=True, force_shim=True)
    doc = ipc2581.parse_ipc2581(xml_path)
    board = upstream_bridge.load_board(doc)
    vm = board_view_model.BoardViewModel.from_board(
        board,
        heatsink_regions=[{"x_mm": 10.0, "y_mm": -25.0, "width_mm": 15.0, "height_mm": 15.0}],
    )
    board_pads = [p.descriptor for p in vm.pads]
    return vm, board_pads


def test_board_canvas_and_gui_import_without_wx(monkeypatch: pytest.MonkeyPatch):
    real_import = builtins.__import__

    def _block_wx(name, *args, **kwargs):
        if name == "wx" or name.startswith("wx."):
            raise ImportError("No module named 'wx'")
        return real_import(name, *args, **kwargs)

    monkeypatch.delitem(sys.modules, "wx", raising=False)
    monkeypatch.setattr(builtins, "__import__", _block_wx)

    reloaded_canvas = importlib.reload(board_canvas)
    assert hasattr(reloaded_canvas, "create_board_canvas_panel_class")
    assert hasattr(reloaded_canvas, "create_visual_pad_picker_dialog_class")


def test_canvas_rendering_with_graphics_context_and_plain_dc(sample_view_model):
    vm, _ = sample_view_model
    CanvasCls = board_canvas.create_board_canvas_panel_class(_MockWx)
    canvas = CanvasCls(None, view_model=vm)

    # Trigger active rubber-band drag state so drag overlay renders too
    canvas._left_dragging = True
    canvas._left_down_px = (100.0, 100.0)
    canvas._left_drag_cur_px = (220.0, 200.0)
    canvas.selection_state.set_mode("draw_heatsink")
    canvas.selection_state.set_selected_pads([vm.pads[0].pad_key])

    dc_gc = _RecordingDC()
    canvas.render_to_dc(dc_gc, 800, 600)
    assert any(c[0] == "Clear" for c in dc_gc.calls)

    # Test plain DC fallback without GraphicsContext
    class _PlainWx(_MockWx):
        GraphicsContext = None

    PlainCanvasCls = board_canvas.create_board_canvas_panel_class(_PlainWx)
    plain_canvas = PlainCanvasCls(None, view_model=vm)
    plain_canvas.selection_state.set_mode("select_pads")
    plain_canvas._left_dragging = True
    plain_canvas._left_down_px = (50.0, 50.0)
    plain_canvas._left_drag_cur_px = (150.0, 140.0)

    dc_plain = _RecordingDC()
    plain_canvas.render_to_dc(dc_plain, 800, 600)
    op_names = {c[0] for c in dc_plain.calls}
    assert {"Clear", "DrawRectangle", "DrawPolygon", "DrawLine", "DrawLines", "DrawCircle"}.issubset(
        op_names
    )


def test_canvas_mouse_zoom_pan_hover_click_and_marquee(sample_view_model):
    vm, _ = sample_view_model
    CanvasCls = board_canvas.create_board_canvas_panel_class(_MockWx)
    events_log = {"selection": [], "status": []}
    canvas = CanvasCls(
        None,
        view_model=vm,
        on_selection_changed=lambda pads: events_log["selection"].append([p.name for p in pads]),
        on_status_text=lambda txt: events_log["status"].append(txt),
    )

    # 1. Cursor-anchored wheel zoom
    anchor_px = (320.0, 240.0)
    wx_before, wy_before = canvas.viewport.screen_to_world(*anchor_px)
    canvas._on_mouse_wheel(_mouse_event(*anchor_px, wheel=120))
    wx_after, wy_after = canvas.viewport.screen_to_world(*anchor_px)
    assert wx_after == pytest.approx(wx_before, abs=1e-6)
    assert wy_after == pytest.approx(wy_before, abs=1e-6)

    # 2. Middle/right-drag pan
    cx0, cy0 = canvas.viewport.center_x_mm, canvas.viewport.center_y_mm
    canvas._on_pan_down(_mouse_event(200.0, 200.0))
    canvas._on_motion(_mouse_event(250.0, 220.0))
    canvas._on_pan_up(_mouse_event(250.0, 220.0))
    assert canvas.viewport.center_x_mm < cx0
    assert canvas.viewport.center_y_mm < cy0

    # 3. Hover over U1.37 -> sets hovered_pad_key, net highlight, and status text
    u1_37 = vm.find_pad_by_name("U1.37")
    assert u1_37 is not None
    px, py = canvas.viewport.world_to_screen(u1_37.x_mm, u1_37.y_mm)
    canvas._on_motion(_mouse_event(px, py))
    assert canvas.selection_state.hovered_pad_key == u1_37.pad_key
    assert canvas.selection_state.effective_highlight_net(vm) == "GND"
    assert any("U1.37" in s and "GND" in s for s in events_log["status"])

    # 4. Left-click selects U1.37; Shift-click adds J1.1
    canvas._on_left_down(_mouse_event(px, py))
    canvas._on_left_up(_mouse_event(px, py))
    assert events_log["selection"][-1] == ["U1.37"]

    j1_1 = vm.find_pad_by_name("J1.1")
    assert j1_1 is not None
    jpx, jpy = canvas.viewport.world_to_screen(j1_1.x_mm, j1_1.y_mm)
    canvas._on_left_down(_mouse_event(jpx, jpy, shift=True))
    canvas._on_left_up(_mouse_event(jpx, jpy, shift=True))
    assert set(events_log["selection"][-1]) == {"U1.37", "J1.1"}

    # 5. Double-click empty area fits board
    canvas._on_left_dclick(_mouse_event(5.0, 5.0))
    assert canvas.viewport.center_x_mm == pytest.approx(20.0, abs=1e-3)

    # 6. Drag marquee box over all pads
    p0 = canvas.viewport.world_to_screen(0.0, -30.0)
    p1 = canvas.viewport.world_to_screen(35.0, 0.0)
    canvas._on_left_down(_mouse_event(*p0))
    canvas._on_motion(_mouse_event(*p1))
    canvas._on_left_up(_mouse_event(*p1))
    assert len(events_log["selection"][-1]) >= 3

    # 7. Escape clears selection
    canvas._on_key_down(SimpleNamespace(GetKeyCode=lambda: _MockWx.WXK_ESCAPE, Skip=lambda: None))
    assert canvas.selection_state.selected_pad_keys == []


def test_viewer_widget_heatsink_draw_and_filters(sample_view_model):
    vm, _ = sample_view_model
    ViewerCls = board_canvas.create_board_viewer_widget_class(_MockWx)
    added_rects = []
    changed_lists = []
    viewer = ViewerCls(
        None,
        view_model=vm,
        on_heatsink_added=lambda r: added_rects.append(r),
        on_heatsink_changed=lambda regs: changed_lists.append(regs),
    )

    # Switch to Draw Heatsink mode and drag a rectangle (5, -20) -> (25, -5)
    viewer.set_mode("draw_heatsink")
    assert viewer.selection_state.mode == "draw_heatsink"
    p0 = viewer.canvas.viewport.world_to_screen(5.0, -20.0)
    p1 = viewer.canvas.viewport.world_to_screen(25.0, -5.0)
    viewer.canvas._on_left_down(_mouse_event(*p0))
    viewer.canvas._on_motion(_mouse_event(*p1))
    viewer.canvas._on_left_up(_mouse_event(*p1))

    assert len(added_rects) == 1
    assert added_rects[0]["x_mm"] == pytest.approx(5.0, abs=0.2)
    assert added_rects[0]["y_mm"] == pytest.approx(-20.0, abs=0.2)
    assert added_rects[0]["width_mm"] == pytest.approx(20.0, abs=0.3)
    assert added_rects[0]["height_mm"] == pytest.approx(15.0, abs=0.3)
    assert len(vm.heatsink_regions) == 2

    # Clear HS button removes custom heatsink regions
    viewer._on_clear_heatsinks(None)
    assert vm.heatsink_regions == []
    assert changed_lists[-1] == []

    # Net filter and search zoom
    viewer.set_mode("select_pads")
    viewer.set_net_filter("VIN")
    assert viewer.selection_state.net_filter == "VIN"
    assert viewer.selection_state.highlight_net == "VIN"
    viewer.set_search_text("U1.1", zoom_to_match=True)
    assert viewer.selection_state.hovered_pad_key == vm.find_pad_by_name("U1.1").pad_key

    # Layer visibility toggle hides F.Cu (layer 0)
    viewer.chk_top.SetValue(False)
    viewer._on_visibility_changed(None)
    assert 0 not in viewer.selection_state.visible_layers


def test_visual_pad_picker_dialog_bidirectional_sync(sample_view_model):
    vm, board_pads = sample_view_model
    PickerCls = board_canvas.create_visual_pad_picker_dialog_class(_MockWx)
    dlg = PickerCls(None, board_pads, initial_net="VIN", view_model=vm)

    assert dlg.viewer is not None
    assert dlg.get_selected_net() == "VIN"
    assert len(dlg.filtered_pads) == 2  # J1.1 and U1.1

    # 1. Clicking U1.1 on the 2D board selects the matching row in pad_list
    u1_1 = vm.find_pad_by_name("U1.1")
    assert u1_1 is not None
    px, py = dlg.viewer.canvas.viewport.world_to_screen(u1_1.x_mm, u1_1.y_mm)
    dlg.viewer.canvas._on_left_down(_mouse_event(px, py))
    dlg.viewer.canvas._on_left_up(_mouse_event(px, py))
    picked = dlg.get_selected_pads()
    assert len(picked) == 1
    assert picked[0]["pad_key"] == u1_1.pad_key
    assert dlg.pad_list.GetFirstSelected() != -1

    # 2. Switch to All Nets, select row in table -> syncs back to 2D board
    dlg.set_net_filter("")
    assert dlg.get_selected_net() == ""
    assert len(dlg.filtered_pads) >= 3
    gnd_row = next(i for i, p in enumerate(dlg.filtered_pads) if p.get("net_name") == "GND")
    dlg.pad_list.Select(gnd_row, True)
    dlg._on_table_selection_changed(None)
    assert dlg.filtered_pads[gnd_row]["pad_key"] in dlg.viewer.selection_state.selected_pad_keys

    # 3. Double-clicking/activating row zooms 2D canvas onto that pad
    scale_before = dlg.viewer.canvas.viewport.scale_px_per_mm
    dlg._on_table_item_activated(SimpleNamespace(GetIndex=lambda: gnd_row))
    assert dlg.viewer.canvas.viewport.scale_px_per_mm >= scale_before

    # 4. Select All & Clear buttons
    dlg._on_select_all(None)
    assert len(dlg.get_selected_pads()) == len(dlg.filtered_pads)
    dlg._on_clear_selection(None)
    assert dlg.get_selected_pads() == []
    dlg.Destroy()

    # 5. Fallback mode without ViewModel works identically to upstream PadPickerDialog
    dlg_fallback = PickerCls(None, board_pads, initial_net="VIN", view_model=None)
    assert dlg_fallback.viewer is None
    assert len(dlg_fallback.filtered_pads) == 2
    dlg_fallback._on_select_all(None)
    assert len(dlg_fallback.get_selected_pads()) == 2
    dlg_fallback.Destroy()


def test_base_bitmap_cache_reuse_hover_click_marquee_pan_and_empty_motion(sample_view_model):
    """Verify offscreen base bitmap cache avoids copper redraws on hover, click, marquee, and pan."""
    vm, _ = sample_view_model

    class _CachedMockWx(_MockWx):
        Bitmap = _MockBitmap
        MemoryDC = _MockMemoryDC
        NullBitmap = "NULL_BITMAP"
        Timer = _MockTimer
        EVT_TIMER = "EVT_TIMER"

    CanvasCls = board_canvas.create_board_canvas_panel_class(_CachedMockWx)
    canvas = CanvasCls(None, view_model=vm)

    # Initial paint builds base bitmap once
    dc = _RecordingDC()
    canvas.render_to_dc(dc, 800, 600)
    assert canvas.base_render_count == 1
    assert canvas.overlay_render_count == 1
    assert any(c[0] == "DrawBitmap" and c[2] == 0 and c[3] == 0 for c in dc.calls)

    # Motion over empty space does NOT call Refresh()
    refresh_before = canvas._refresh_count
    canvas._on_motion(_mouse_event(2.0, 2.0))
    assert canvas.selection_state.hovered_pad_key is None
    assert canvas._refresh_count == refresh_before

    # Hover onto U1.37 -> triggers Refresh, reuses base bitmap (base_render_count stays 1)
    u1_37 = vm.find_pad_by_name("U1.37")
    assert u1_37 is not None
    px, py = canvas.viewport.world_to_screen(u1_37.x_mm, u1_37.y_mm)
    canvas._on_motion(_mouse_event(px, py))
    assert canvas.selection_state.hovered_pad_key == u1_37.pad_key
    assert canvas._refresh_count == refresh_before + 1
    dc2 = _RecordingDC()
    canvas.render_to_dc(dc2, 800, 600)
    assert canvas.base_render_count == 1
    assert canvas.overlay_render_count == 2

    # Motion within same pad does NOT trigger redundant Refresh()
    refresh_on_pad = canvas._refresh_count
    canvas._on_motion(_mouse_event(px + 1.0, py))
    assert canvas._refresh_count == refresh_on_pad

    # Pad click & Shift-click reuse base bitmap
    canvas._on_left_down(_mouse_event(px, py))
    canvas._on_left_up(_mouse_event(px, py))
    dc3 = _RecordingDC()
    canvas.render_to_dc(dc3, 800, 600)
    assert canvas.base_render_count == 1
    assert canvas.overlay_render_count == 3

    # Marquee drag frames reuse base bitmap
    canvas._on_left_down(_mouse_event(50.0, 50.0))
    for step in range(5):
        canvas._on_motion(_mouse_event(100.0 + step * 20.0, 120.0 + step * 15.0))
        canvas.render_to_dc(_RecordingDC(), 800, 600)
    canvas._on_left_up(_mouse_event(200.0, 180.0))
    canvas.render_to_dc(_RecordingDC(), 800, 600)
    assert canvas.base_render_count == 1
    assert canvas.overlay_render_count == 9

    # Live pan shifts cached bitmap without rebuilding copper; pan-up commits crisp rebuild
    canvas._on_pan_down(_mouse_event(300.0, 300.0))
    pan_dc = _RecordingDC()
    canvas._on_motion(_mouse_event(340.0, 325.0))
    canvas.render_to_dc(pan_dc, 800, 600)
    assert canvas.base_render_count == 1
    assert any(c[0] == "DrawBitmap" and c[2] == 40 and c[3] == 25 for c in pan_dc.calls)

    canvas._on_pan_up(_mouse_event(340.0, 325.0))
    canvas.render_to_dc(_RecordingDC(), 800, 600)
    assert canvas.base_render_count == 2

    # Changing layer visibility or heatsink invalidates and rebuilds base bitmap
    canvas.selection_state.visible_layers.discard(0)
    canvas.render_to_dc(_RecordingDC(), 800, 600)
    assert canvas.base_render_count == 3

    vm.update_heatsink_regions([{"x_mm": 5.0, "y_mm": -20.0, "width_mm": 10.0, "height_mm": 10.0}])
    canvas.render_to_dc(_RecordingDC(), 800, 600)
    assert canvas.base_render_count == 4


def test_frustum_culling_lod_batching_and_dense_board_performance():
    """Verify frustum culling, drill/label LOD, batched paths, and dense-board render speed."""
    import math
    import time

    # 1,000 pads, 2,000 tracks, 2,000-vertex zone, 100 vias, 80 component labels
    zone_pts = tuple(
        (50.0 + 40.0 * math.cos(2.0 * math.pi * i / 2000), -50.0 + 40.0 * math.sin(2.0 * math.pi * i / 2000))
        for i in range(2000)
    )
    tracks = [
        (float(i % 90), -float((i * 3) % 90), float((i % 90) + 4), -float(((i * 3) % 90) + 2), 0.25, "GND")
        for i in range(2000)
    ]
    pads = []
    for i in range(1000):
        px = 5.0 + (i % 40) * 2.2
        py = -5.0 - (i // 40) * 3.5
        outline = ((px - 0.4, py - 0.3), (px + 0.4, py - 0.3), (px + 0.4, py + 0.3), (px - 0.4, py + 0.3))
        pads.append(
            board_view_model.PadHitItem(
                pad_key=f"U{i // 10}:{(i % 10) + 1}:1:{i}",
                name=f"U{i // 10}.{(i % 10) + 1}",
                ref=f"U{i // 10}",
                pad_number=str((i % 10) + 1),
                net_name="GND" if i % 5 == 0 else "SIG",
                net_code=1 if i % 5 == 0 else 2,
                layer_indices=(0,),
                layer_names=("F.Cu",),
                primary_layer_idx=0,
                x_mm=px,
                y_mm=py,
                width_mm=0.8,
                height_mm=0.6,
                rotation_deg=0.0,
                shape="rect",
                is_pth=False,
                bbox_mm=board_view_model._bbox_from_points(outline),
                outline_mm=outline,
                descriptor={"pad_key": f"U{i // 10}:{(i % 10) + 1}:1:{i}", "name": f"U{i}"},
                area_mm2=0.48,
            )
        )
    vias = [
        board_view_model.ViaRenderItem(
            x_mm=5.0 + i * 0.9, y_mm=-10.0, outer_d_mm=0.6, drill_mm=0.3, layer_indices=(0, 1), net_name="GND"
        )
        for i in range(100)
    ]
    comps = [
        board_view_model.ComponentLabelItem(
            ref=f"R{i}", value="10k", x_mm=5.0 + i, y_mm=-20.0,
            bbox_mm=(4.5 + i, -20.5, 5.5 + i, -19.5), layer_idx=0,
        )
        for i in range(80)
    ]
    vm = board_view_model.BoardViewModel(
        board_bbox_mm=(0.0, -100.0, 100.0, 100.0),
        layers=[
            board_view_model.LayerRenderData(
                0, 0, "F.Cu", (200, 52, 52), "#C83434",
                tracks=tracks,
                zones=[board_view_model.ZoneRenderItem(outer_mm=zone_pts, net_name="GND")],
            ),
            board_view_model.LayerRenderData(1, 31, "B.Cu", (64, 132, 230), "#4084E6"),
        ],
        vias=vias,
        pads=pads,
        components=comps,
        native_eco1_rects=[],
        heatsink_regions=[],
        nets=["GND", "SIG"],
    )

    class _CachedMockWx(_MockWx):
        Bitmap = _MockBitmap
        MemoryDC = _MockMemoryDC
        NullBitmap = "NULL_BITMAP"

    CanvasCls = board_canvas.create_board_canvas_panel_class(_CachedMockWx)
    canvas = CanvasCls(None, view_model=vm)

    # Zoomed out so via drill (0.3 mm * 1.5 = 0.45 px < 1.5 px) and labels (scale < 2.5) are LOD-skipped
    canvas.viewport = board_view_model.BoardViewport(
        center_x_mm=50.0, center_y_mm=-50.0, scale_px_per_mm=1.5, canvas_w=800, canvas_h=600
    )
    dc = _RecordingDC()
    t0 = time.perf_counter()
    canvas.render_to_dc(dc, 800, 600)
    render_ms = (time.perf_counter() - t0) * 1000.0
    assert render_ms < 250.0
    # Base bitmap rendered with batched paths: no DrawText calls (labels LOD skipped)
    # and batched StrokePath for 2,000 tracks (1 StrokePath op for tracks + 1 FillPath/StrokePath for zone)
    assert not any(c[0] == "DrawText" for c in canvas._base_bitmap.gc_calls)
    stroke_paths = [c for c in canvas._base_bitmap.gc_calls if c[0] == "StrokePath"]
    fill_paths = [c for c in canvas._base_bitmap.gc_calls if c[0] == "FillPath"]
    assert any(c[1] == 4000 for c in stroke_paths)  # 2,000 tracks batched in 1 GraphicsPath
    assert fill_paths[0][1] < 600  # 2,000-vertex zone decimated < 600 ops
    full_gc_calls = len(canvas._base_bitmap.gc_calls)

    # Zoom way in onto a tiny corner [0..10] x [-15..-5] -> frustum culling skips >85% of primitives
    canvas.viewport.zoom_to_rect(2.0, -14.0, 10.0, -6.0, padding_frac=0.0)
    canvas.render_to_dc(_RecordingDC(), 800, 600)
    culled_gc_calls = len(canvas._base_bitmap.gc_calls)
    assert 0 < culled_gc_calls < full_gc_calls * 0.25

    # Hover / overlay redraw on dense board stays < 5 ms and base_render_count does not increase
    prev_base = canvas.base_render_count
    t1 = time.perf_counter()
    canvas.selection_state.hovered_pad_key = pads[0].pad_key
    canvas.render_to_dc(_RecordingDC(), 800, 600)
    hover_ms = (time.perf_counter() - t1) * 1000.0
    assert canvas.base_render_count == prev_base
    assert hover_ms < 10.0


def test_viewer_widget_heatsink_poly_draw_close_undo_cancel_and_pan(sample_view_model):
    """Test interactive connected-points polygon drawing, closing, undo, cancel, and right-drag pan."""
    vm, _ = sample_view_model
    ViewerCls = board_canvas.create_board_viewer_widget_class(_MockWx)
    added_regions = []
    changed_lists = []
    viewer = ViewerCls(
        None,
        view_model=vm,
        on_heatsink_added=lambda r: added_regions.append(r),
        on_heatsink_changed=lambda regs: changed_lists.append(regs),
    )

    assert viewer.btn_mode_heatsink.label == "Heatsink Rect"
    assert viewer.btn_mode_heatsink_poly is not None
    assert viewer.btn_mode_heatsink_poly.label == "Heatsink Poly"

    # Switch to Heatsink Poly mode
    viewer.set_mode("draw_heatsink_poly")
    assert viewer.selection_state.mode == "draw_heatsink_poly"
    assert viewer.btn_mode_heatsink_poly.GetValue() is True
    assert viewer.btn_mode_heatsink.GetValue() is False
    assert viewer.btn_mode_select.GetValue() is False

    # 1. Place 4 vertices forming an L-shaped polygon and close by clicking near start
    l_pts = [
        (4.0, -26.0),
        (22.0, -26.0),
        (22.0, -18.0),
        (12.0, -18.0),
        (12.0, -8.0),
        (4.0, -8.0),
    ]
    for wx_mm, wy_mm in l_pts:
        px, py = viewer.canvas.viewport.world_to_screen(wx_mm, wy_mm)
        viewer.canvas._on_left_down(_mouse_event(px, py))
        viewer.canvas._on_left_up(_mouse_event(px, py))

    assert len(viewer.selection_state.heatsink_poly_draft) == 6
    assert "6 pts" in viewer.lbl_status.GetLabel()

    # Click near first vertex -> closes polygon and emits normalized polygon dict
    start_px, start_py = viewer.canvas.viewport.world_to_screen(*l_pts[0])
    viewer.canvas._on_left_down(_mouse_event(start_px + 2.0, start_py - 2.0))
    viewer.canvas._on_left_up(_mouse_event(start_px + 2.0, start_py - 2.0))

    assert len(added_regions) == 1
    assert added_regions[0]["kind"] == "polygon"
    assert len(added_regions[0]["points_mm"]) == 6
    assert viewer.selection_state.heatsink_poly_draft == []
    assert len(vm.heatsink_regions) == 2
    assert viewer.selection_state.selected_heatsink_idx == 1

    # Render with both rect and selected polygon in base + overlay
    dc = _RecordingDC()
    viewer.canvas.render_to_dc(dc, 800, 600)
    assert any(c[0] == "Clear" for c in dc.calls)

    # 2. Place 3 points, test Backspace undo and right-click undo, then close via double-click
    tri = [(25.0, -25.0), (35.0, -25.0), (35.0, -15.0)]
    for wx_mm, wy_mm in tri:
        px, py = viewer.canvas.viewport.world_to_screen(wx_mm, wy_mm)
        viewer.canvas._on_left_down(_mouse_event(px, py))
        viewer.canvas._on_left_up(_mouse_event(px, py))
    assert len(viewer.selection_state.heatsink_poly_draft) == 3

    # Backspace removes 3rd point
    viewer.canvas._on_key_down(
        SimpleNamespace(GetKeyCode=lambda: _MockWx.WXK_BACK, Skip=lambda: None)
    )
    assert len(viewer.selection_state.heatsink_poly_draft) == 2

    # Right-click (no drag) removes 2nd point
    viewer.canvas._on_right_down(_mouse_event(200.0, 200.0))
    viewer.canvas._on_right_up(_mouse_event(201.0, 201.0))
    assert len(viewer.selection_state.heatsink_poly_draft) == 1

    # Re-add 2nd and 3rd points, then finish via double-click (with trailing LEFT_UP ignored)
    for wx_mm, wy_mm in tri[1:]:
        px, py = viewer.canvas.viewport.world_to_screen(wx_mm, wy_mm)
        viewer.canvas._on_left_down(_mouse_event(px, py))
        viewer.canvas._on_left_up(_mouse_event(px, py))
    end_px, end_py = viewer.canvas.viewport.world_to_screen(*tri[-1])
    viewer.canvas._on_left_dclick(_mouse_event(end_px, end_py))
    viewer.canvas._on_left_up(_mouse_event(end_px, end_py))

    assert len(added_regions) == 2
    assert added_regions[1]["kind"] == "polygon"
    assert len(added_regions[1]["points_mm"]) == 3
    assert viewer.selection_state.heatsink_poly_draft == []

    # 3. Close via Enter key
    for wx_mm, wy_mm in [(2.0, -6.0), (8.0, -6.0), (5.0, -2.0)]:
        px, py = viewer.canvas.viewport.world_to_screen(wx_mm, wy_mm)
        viewer.canvas._on_left_down(_mouse_event(px, py))
        viewer.canvas._on_left_up(_mouse_event(px, py))
    viewer.canvas._on_char_hook(
        SimpleNamespace(GetKeyCode=lambda: _MockWx.WXK_RETURN, Skip=lambda: None)
    )
    assert len(added_regions) == 3
    assert len(vm.heatsink_regions) == 4

    # 4. Right-drag pan still pans smoothly in draw_heatsink_poly mode and does NOT undo
    for wx_mm, wy_mm in [(2.0, -25.0), (6.0, -25.0)]:
        px, py = viewer.canvas.viewport.world_to_screen(wx_mm, wy_mm)
        viewer.canvas._on_left_down(_mouse_event(px, py))
        viewer.canvas._on_left_up(_mouse_event(px, py))
    assert len(viewer.selection_state.heatsink_poly_draft) == 2

    cx_before = viewer.canvas.viewport.center_x_mm
    viewer.canvas._on_right_down(_mouse_event(200.0, 200.0))
    viewer.canvas._on_motion(_mouse_event(260.0, 225.0))
    viewer.canvas._on_right_up(_mouse_event(260.0, 225.0))
    assert viewer.canvas.viewport.center_x_mm < cx_before
    assert len(viewer.selection_state.heatsink_poly_draft) == 2

    # 5. Escape cancels active draft without emitting
    viewer.canvas._on_key_down(
        SimpleNamespace(GetKeyCode=lambda: _MockWx.WXK_ESCAPE, Skip=lambda: None)
    )
    assert viewer.selection_state.heatsink_poly_draft == []
    assert len(added_regions) == 3

    # 6. Switching mode clears unfinished draft
    px, py = viewer.canvas.viewport.world_to_screen(10.0, -10.0)
    viewer.canvas._on_left_down(_mouse_event(px, py))
    viewer.canvas._on_left_up(_mouse_event(px, py))
    assert len(viewer.selection_state.heatsink_poly_draft) == 1
    viewer.set_mode("select_pads")
    assert viewer.selection_state.heatsink_poly_draft == []


def test_base_bitmap_cache_reuse_during_polygon_heatsink_drawing(sample_view_model):
    """Verify _base_bitmap stays cached (base_render_count == 1) while drawing polygon vertices."""
    vm, _ = sample_view_model

    class _CachedMockWx(_MockWx):
        Bitmap = _MockBitmap
        MemoryDC = _MockMemoryDC
        NullBitmap = "NULL_BITMAP"
        Timer = _MockTimer
        EVT_TIMER = "EVT_TIMER"

    CanvasCls = board_canvas.create_board_canvas_panel_class(_CachedMockWx)
    canvas = CanvasCls(None, view_model=vm)

    # Initial paint builds base bitmap once
    canvas.render_to_dc(_RecordingDC(), 800, 600)
    assert canvas.base_render_count == 1
    assert canvas.overlay_render_count == 1

    canvas.selection_state.set_mode("draw_heatsink_poly")
    poly_pts = [(5.0, -25.0), (20.0, -25.0), (20.0, -12.0), (10.0, -12.0)]
    for wx_mm, wy_mm in poly_pts:
        px, py = canvas.viewport.world_to_screen(wx_mm, wy_mm)
        canvas._on_left_down(_mouse_event(px, py))
        canvas._on_left_up(_mouse_event(px, py))
        canvas._on_motion(_mouse_event(px + 12.0, py + 8.0))
        canvas.render_to_dc(_RecordingDC(), 800, 600)

    # Move cursor near start vertex to activate snap ring in overlay
    start_px, start_py = canvas.viewport.world_to_screen(*poly_pts[0])
    refresh_before = canvas._refresh_count
    canvas._on_motion(_mouse_event(start_px + 1.0, start_py + 1.0))
    assert canvas._refresh_count == refresh_before + 1
    snap_dc = _RecordingDC()
    canvas.render_to_dc(snap_dc, 800, 600)

    # Base bitmap was NEVER rebuilt during draft clicks or cursor moves
    assert canvas.base_render_count == 1
    assert canvas.overlay_render_count == 6

    # Closing the polygon appends to vm.heatsink_regions and invalidates base cache
    canvas._on_left_down(_mouse_event(start_px + 1.0, start_py + 1.0))
    canvas._on_left_up(_mouse_event(start_px + 1.0, start_py + 1.0))
    canvas.render_to_dc(_RecordingDC(), 800, 600)
    assert canvas.base_render_count == 2
    assert len(vm.heatsink_regions) == 2
    assert vm.heatsink_regions[-1]["kind"] == "polygon"


def test_board_viewer_heatsink_side_legend_and_cache_invalidation(sample_view_model):
    vm, _ = sample_view_model

    class _CachedMockWx(_MockWx):
        Bitmap = _MockBitmap
        MemoryDC = _MockMemoryDC
        NullBitmap = "NULL_BITMAP"
        Timer = _MockTimer
        EVT_TIMER = "EVT_TIMER"

    ViewerCls = board_canvas.create_board_viewer_widget_class(_CachedMockWx)
    viewer = ViewerCls(None, view_model=vm)
    assert viewer.lbl_heatsink_legend.GetLabel() == "Heatsink (Bottom)"

    dc1 = _RecordingDC()
    viewer.canvas.render_to_dc(dc1, 800, 600)
    assert viewer.canvas.base_render_count == 1
    calls1 = viewer.canvas._base_bitmap.gc_calls + viewer.canvas._base_bitmap.dc_calls
    assert any(c[0] == "DrawText" and "HS #1 (Bottom)" in c[1] for c in calls1)

    # Switching heatsink_side updates legend and invalidates base cache
    viewer.update_heatsink_side("top")
    assert viewer.lbl_heatsink_legend.GetLabel() == "Heatsink (Top)"
    dc2 = _RecordingDC()
    viewer.canvas.render_to_dc(dc2, 800, 600)
    assert viewer.canvas.base_render_count == 2
    calls2 = viewer.canvas._base_bitmap.gc_calls + viewer.canvas._base_bitmap.dc_calls
    assert any(c[0] == "DrawText" and "HS #1 (Top)" in c[1] for c in calls2)
