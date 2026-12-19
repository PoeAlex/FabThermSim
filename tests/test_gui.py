"""Headless unit tests for ``fabthermsim.gui`` using a pure-Python wx mock."""

from __future__ import annotations

import builtins
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from fabthermsim import gui, pcbnew_shim


_GUI_SAMPLE_IPC2581_XML = """<?xml version="1.0" encoding="UTF-8"?>
<IPC-2581 xmlns="http://webstds.ipc.org/2581" revision="C">
  <Content roleRef="Owner">
    <FunctionMode mode="ASSEMBLY"/>
    <StepRef name="GUI_BOARD"/>
    <DictionaryLineDesc units="MILLIMETER">
      <EntryLineDesc id="LINE_1MM">
        <LineDesc lineWidth="1.0" lineEnd="ROUND"/>
      </EntryLineDesc>
    </DictionaryLineDesc>
    <DictionaryStandard units="MILLIMETER">
      <EntryStandard id="PAD_TH">
        <RectCenter width="4.0" height="4.0"/>
      </EntryStandard>
      <EntryStandard id="PAD_SIG">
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
      <Layer name="In2.Cu" layerFunction="CONDUCTOR" polarity="POSITIVE" side="INTERNAL"/>
      <Layer name="DIEL_3" layerFunction="DIELPREG" polarity="POSITIVE" side="INTERNAL"/>
      <Layer name="B.Cu" layerFunction="CONDUCTOR" polarity="POSITIVE" side="BOTTOM"/>
      <Stackup name="Stack4L" overallThickness="1.60" whereMeasured="METAL">
        <StackupGroup name="Core" thickness="1.60">
          <StackupLayer layerOrGroupRef="F.Cu" thickness="0.035" sequence="1"/>
          <StackupLayer layerOrGroupRef="DIEL_1" thickness="0.200" sequence="2"/>
          <StackupLayer layerOrGroupRef="In1.Cu" thickness="0.035" sequence="3"/>
          <StackupLayer layerOrGroupRef="DIEL_2" thickness="1.060" sequence="4"/>
          <StackupLayer layerOrGroupRef="In2.Cu" thickness="0.035" sequence="5"/>
          <StackupLayer layerOrGroupRef="DIEL_3" thickness="0.200" sequence="6"/>
          <StackupLayer layerOrGroupRef="B.Cu" thickness="0.035" sequence="7"/>
        </StackupGroup>
      </Stackup>
      <Step name="GUI_BOARD" type="BOARD">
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
              <StandardPrimitiveRef id="PAD_SIG"/>
              <PinRef componentRef="J1" pin="1"/>
            </Pad>
            <Pad>
              <Location x="21.0" y="15.0"/>
              <StandardPrimitiveRef id="PAD_SIG"/>
              <PinRef componentRef="U1" pin="1"/>
            </Pad>
            <Features>
              <Line startX="6.0" startY="15.0" endX="21.0" endY="15.0">
                <LineDescRef id="LINE_1MM"/>
              </Line>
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
      </Step>
    </CadData>
  </Ecad>
</IPC-2581>
"""


class _FakeFont:
    def SetWeight(self, weight: int) -> None:
        self._weight = weight

    def GetWeight(self) -> int:
        return getattr(self, "_weight", 0)


class _FakeWindow:
    def __init__(self, parent=None, **kwargs) -> None:
        self.parent = parent
        self._shown = True
        self._enabled = True
        self._tooltip = ""
        self._size = kwargs.get("size", (-1, -1))
        self._min_size = (-1, -1)
        self._handlers = {}

    def SetSizer(self, sizer) -> None:
        self._sizer = sizer

    def Layout(self) -> None:
        pass

    def Fit(self) -> None:
        pass

    def Center(self) -> None:
        pass

    def SetSize(self, size) -> None:
        self._size = tuple(size)

    def SetMinSize(self, size) -> None:
        self._min_size = tuple(size)

    def GetSize(self):
        return self._size

    def GetClientSize(self):
        return SimpleNamespace(GetWidth=lambda: 760, GetHeight=lambda: 560)

    def Show(self, show: bool = True) -> bool:
        self._shown = bool(show)
        return True

    def IsShown(self) -> bool:
        return self._shown

    def Raise(self) -> None:
        pass

    def Enable(self, enable: bool = True) -> None:
        self._enabled = bool(enable)

    def IsEnabled(self) -> bool:
        return self._enabled

    def SetToolTip(self, tip: str) -> None:
        self._tooltip = str(tip or "")

    def GetFont(self) -> _FakeFont:
        return _FakeFont()

    def SetFont(self, font) -> None:
        pass

    def SetFocus(self) -> None:
        pass

    def CaptureMouse(self) -> None:
        self._captured = True

    def HasCapture(self) -> bool:
        return getattr(self, "_captured", False)

    def ReleaseMouse(self) -> None:
        self._captured = False

    def Refresh(self, erase: bool = True) -> None:
        pass

    def Bind(self, event, handler, source=None) -> None:
        self._handlers[(event, id(source) if source is not None else None)] = handler

    def Close(self) -> None:
        self.Destroy()

    def Destroy(self) -> None:
        self._destroyed = True


class _FakeSizer:
    def __init__(self, orient: int = 0) -> None:
        self.orient = orient
        self.items = []

    def Add(self, *args, **kwargs) -> None:
        self.items.append((args, kwargs))

    def AddStretchSpacer(self, *args, **kwargs) -> None:
        pass

    def ShowItems(self, show: bool = True) -> None:
        pass

    def Layout(self) -> None:
        pass


class _FakeStaticBoxSizer(_FakeSizer):
    def __init__(self, orient: int, parent, label: str = "") -> None:
        super().__init__(orient)
        self._static_box = parent
        self.label = label

    def GetStaticBox(self):
        return self._static_box


class _FakeDialog(_FakeWindow):
    def __init__(self, parent=None, title: str = "", style: int = 0, **kwargs) -> None:
        super().__init__(parent, **kwargs)
        self.title = title
        self._modal_result = None

    def ShowModal(self) -> int:
        return _FakeWx.ID_OK

    def EndModal(self, code: int) -> None:
        self._modal_result = code

    def PopupMenu(self, menu) -> None:
        pass


class _FakeFrame(_FakeWindow):
    def __init__(self, parent=None, title: str = "", size=(760, 560), **kwargs) -> None:
        super().__init__(parent, size=size, **kwargs)
        self.title = title
        self.status_text = ""
        self.menubar = None

    def CreateStatusBar(self) -> None:
        pass

    def SetStatusText(self, text: str) -> None:
        self.status_text = str(text)

    def SetMenuBar(self, menubar) -> None:
        self.menubar = menubar


class _FakeStaticText(_FakeWindow):
    def __init__(self, parent, label: str = "", size=None, **kwargs) -> None:
        super().__init__(parent, **kwargs)
        self._label = str(label)

    def SetLabel(self, label: str) -> None:
        self._label = str(label)

    def GetLabel(self) -> str:
        return self._label

    def Wrap(self, width: int) -> None:
        self._wrap_width = int(width)


class _FakeTextCtrl(_FakeWindow):
    def __init__(self, parent, value: str = "", style: int = 0, **kwargs) -> None:
        super().__init__(parent, **kwargs)
        self._value = str(value)

    def GetValue(self) -> str:
        return self._value

    def SetValue(self, value: str) -> None:
        self._value = str(value)

    def AppendText(self, text: str) -> None:
        self._value += str(text)


class _FakeChoice(_FakeWindow):
    def __init__(self, parent, choices=None, **kwargs) -> None:
        super().__init__(parent, **kwargs)
        self._choices = list(choices or [])
        self._selection = 0 if self._choices else -1

    def Set(self, choices) -> None:
        self._choices = list(choices or [])

    def SetSelection(self, idx: int) -> None:
        self._selection = int(idx)

    def GetSelection(self) -> int:
        return self._selection

    def GetStringSelection(self) -> str:
        if 0 <= self._selection < len(self._choices):
            return self._choices[self._selection]
        return ""


class _FakeListCtrl(_FakeWindow):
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
        while idx >= len(self._items):
            self._items.append(["" for _ in range(max(1, len(self._columns)))])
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
        later = [idx for idx in self._selected if idx > item]
        return later[0] if later else -1


class _FakeSpinDouble(_FakeWindow):
    def __init__(self, parent, value: str = "", min: float = 0.0, max: float = 100.0, **kwargs) -> None:
        super().__init__(parent, **kwargs)
        self._value = float(value) if value else float(min)

    def GetValue(self) -> float:
        return self._value

    def SetValue(self, value: float) -> None:
        self._value = float(value)

    def SetDigits(self, digits: int) -> None:
        pass


class _FakeSpin(_FakeWindow):
    def __init__(self, parent, value: str = "", min: int = 0, max: int = 100, **kwargs) -> None:
        super().__init__(parent, **kwargs)
        self._value = int(value) if value else int(min)

    def GetValue(self) -> int:
        return self._value

    def SetValue(self, value: int) -> None:
        self._value = int(value)


class _FakeCheckBox(_FakeWindow):
    def __init__(self, parent, label: str = "") -> None:
        super().__init__(parent)
        self.label = label
        self._value = False

    def GetValue(self) -> bool:
        return self._value

    def SetValue(self, value: bool) -> None:
        self._value = bool(value)


class _FakeButton(_FakeWindow):
    def __init__(self, parent, id=None, label: str = "") -> None:
        super().__init__(parent)
        self.label = label
        self._value = False

    def SetLabel(self, label: str) -> None:
        self.label = label

    def SetValue(self, val: bool) -> None:
        self._value = bool(val)

    def GetValue(self) -> bool:
        return self._value

    def SetDefault(self) -> None:
        pass


class _FakeScrolledWindow(_FakeWindow):
    def __init__(self, parent, **kwargs) -> None:
        super().__init__(parent, **kwargs)
        self._scroll_rate = (0, 0)
        self._fit_inside_called = False

    def SetScrollRate(self, xstep: int, ystep: int) -> None:
        self._scroll_rate = (int(xstep), int(ystep))

    def FitInside(self) -> None:
        self._fit_inside_called = True


class _FakeGauge(_FakeWindow):
    def __init__(self, parent, range: int = 100, style: int = 0, **kwargs) -> None:
        super().__init__(parent, **kwargs)
        self._range = int(range)
        self._value = 0

    def SetValue(self, value: int) -> None:
        self._value = int(value)

    def GetValue(self) -> int:
        return self._value

    def SetRange(self, range_val: int) -> None:
        self._range = int(range_val)


class _FakeNotebook(_FakeWindow):
    def __init__(self, parent, **kwargs) -> None:
        super().__init__(parent, **kwargs)
        self.pages = []
        self._selection = 0

    def AddPage(self, page, caption: str) -> None:
        self.pages.append((page, caption))

    def GetSelection(self) -> int:
        return self._selection

    def SetSelection(self, idx: int) -> None:
        self._selection = int(idx)


class _FakeCollapsiblePane(_FakeWindow):
    def __init__(self, parent, label: str = "", **kwargs) -> None:
        super().__init__(parent, **kwargs)
        self.label = label
        self._pane = _FakeWindow(parent)
        self._expanded = False

    def GetPane(self):
        return self._pane

    def Expand(self) -> None:
        self._expanded = True

    def Collapse(self, collapse: bool = True) -> None:
        self._expanded = not bool(collapse)


class _FakeMenu:
    def __init__(self) -> None:
        self.items = []

    def Append(self, item_id, label: str):
        item = SimpleNamespace(id=item_id, label=label)
        self.items.append(item)
        return item

    def AppendSeparator(self) -> None:
        pass

    def Destroy(self) -> None:
        pass


class _FakeSplitterWindow(_FakeWindow):
    def __init__(self, parent=None, style: int = 0, **kwargs) -> None:
        super().__init__(parent, **kwargs)
        self.style = style
        self.min_pane_size = 0
        self.sash_gravity = 0.0
        self.sash_position = 0
        self.win1 = None
        self.win2 = None

    def SetMinimumPaneSize(self, min_size: int) -> None:
        self.min_pane_size = int(min_size)

    def SetSashGravity(self, gravity: float) -> None:
        self.sash_gravity = float(gravity)

    def SplitVertically(self, win1, win2, sash_position: int = 0) -> bool:
        self.win1 = win1
        self.win2 = win2
        self.sash_position = int(sash_position)
        return True

    def SetSashPosition(self, pos: int) -> None:
        self.sash_position = max(self.min_pane_size, int(pos))

    def GetSashPosition(self) -> int:
        return self.sash_position


class _FakeMenuBar:
    def __init__(self) -> None:
        self.menus = []

    def Append(self, menu, title: str) -> None:
        self.menus.append((menu, title))


class _FakeTimer:
    def __init__(self, owner=None) -> None:
        self.owner = owner
        self.running = False

    def StartOnce(self, ms: int) -> None:
        self.running = True

    def Stop(self) -> None:
        self.running = False

    def IsRunning(self) -> bool:
        return self.running


class _FakeApp:
    def __init__(self, redirect: bool = False) -> None:
        self.redirect = redirect
        self.mainloop_entered = False
        _FakeWx._active_app = self

    def MainLoop(self) -> None:
        self.mainloop_entered = True

    def Yield(self) -> None:
        pass


class _FakeWxAdv:
    class HyperlinkCtrl(_FakeWindow):
        def __init__(self, parent, id=-1, label: str = "", url: str = "", **kwargs) -> None:
            super().__init__(parent, **kwargs)
            self.label = label
            self.url = url


class _FakeWx:
    ID_OK = 5100
    ID_CANCEL = 5101
    ID_ANY = -1
    ID_OPEN = 5102
    ID_EXIT = 5103
    ID_ABOUT = 5104

    VERTICAL = 1
    HORIZONTAL = 0
    ALL = 0x0F
    EXPAND = 0x01
    RIGHT = 0x02
    LEFT = 0x04
    TOP = 0x08
    BOTTOM = 0x10
    ALIGN_CENTER_VERTICAL = 0x20
    ALIGN_RIGHT = 0x40
    TE_MULTILINE = 0x01
    TE_READONLY = 0x02
    TE_DONTWRAP = 0x04
    HSCROLL = 0x40000000
    VSCROLL = 0x80000000
    CP_DEFAULT_STYLE = 0x01
    CP_NO_TLW_RESIZE = 0x02
    GA_HORIZONTAL = 0x04
    ST_ELLIPSIZE_END = 0x04
    SP_LIVE_UPDATE = 0x0080
    SP_3D = 0x0100
    FONTFAMILY_TELETYPE = 75
    LC_REPORT = 0x4000
    LIST_NEXT_ALL = 0
    LIST_STATE_SELECTED = 1
    DEFAULT_DIALOG_STYLE = 0x10000
    RESIZE_BORDER = 0x20000
    FD_OPEN = 0x01
    FD_FILE_MUST_EXIST = 0x02
    FD_SAVE = 0x04
    FD_OVERWRITE_PROMPT = 0x08
    DD_DEFAULT_STYLE = 0
    SP_ARROW_KEYS = 0x1000
    SP_WRAP = 0x2000
    LI_HORIZONTAL = 0
    FONTWEIGHT_BOLD = 92
    PD_CAN_ABORT = 0x01
    PD_APP_MODAL = 0x02
    PD_REMAINING_TIME = 0x04
    PD_AUTO_HIDE = 0x08

    EVT_BUTTON = "EVT_BUTTON"
    EVT_TOGGLEBUTTON = "EVT_TOGGLEBUTTON"
    EVT_CHECKBOX = "EVT_CHECKBOX"
    EVT_CHOICE = "EVT_CHOICE"
    EVT_CLOSE = "EVT_CLOSE"
    EVT_LIST_ITEM_SELECTED = "EVT_LIST_ITEM_SELECTED"
    EVT_LIST_ITEM_DESELECTED = "EVT_LIST_ITEM_DESELECTED"
    EVT_LIST_ITEM_ACTIVATED = "EVT_LIST_ITEM_ACTIVATED"
    EVT_MENU = "EVT_MENU"
    EVT_COLLAPSIBLEPANE_CHANGED = "EVT_COLLAPSIBLEPANE_CHANGED"
    EVT_SPINCTRL = "EVT_SPINCTRL"
    EVT_SPINCTRLDOUBLE = "EVT_SPINCTRLDOUBLE"
    EVT_TEXT = "EVT_TEXT"
    EVT_TIMER = "EVT_TIMER"
    EVT_SPLITTER_SASH_POS_CHANGED = "EVT_SPLITTER_SASH_POS_CHANGED"
    WXK_RETURN = 13
    WXK_ESCAPE = 27
    WXK_BACK = 8

    adv = _FakeWxAdv
    _active_app = None
    messages: list[tuple[str, str]] = []

    App = _FakeApp
    Frame = _FakeFrame
    Dialog = _FakeDialog
    Window = _FakeWindow
    Panel = _FakeWindow
    ScrolledWindow = _FakeScrolledWindow
    Gauge = _FakeGauge
    Notebook = _FakeNotebook
    CollapsiblePane = _FakeCollapsiblePane
    BoxSizer = _FakeSizer
    WrapSizer = _FakeSizer
    StaticBoxSizer = _FakeStaticBoxSizer
    SplitterWindow = _FakeSplitterWindow
    Sizer = _FakeSizer
    StaticText = _FakeStaticText
    StaticLine = _FakeWindow
    TextCtrl = _FakeTextCtrl
    Choice = _FakeChoice
    ListCtrl = _FakeListCtrl
    SpinCtrl = _FakeSpin
    SpinCtrlDouble = _FakeSpinDouble
    CheckBox = _FakeCheckBox
    Button = _FakeButton
    ToggleButton = _FakeButton
    Menu = _FakeMenu
    MenuBar = _FakeMenuBar
    Timer = _FakeTimer

    class TextEntryDialog(_FakeDialog):
        def __init__(self, parent, message="", caption="", value="") -> None:
            super().__init__(parent, title=caption)
            self._value = value

        def GetValue(self) -> str:
            return self._value

    class DirDialog(_FakeDialog):
        def __init__(self, parent, message="", defaultPath="", style=0) -> None:
            super().__init__(parent, title=message)
            self._path = defaultPath

        def GetPath(self) -> str:
            return self._path

    class FileDialog(_FakeDialog):
        next_path = ""
        next_modal = 5101

        def __init__(self, parent, message="", defaultDir="", wildcard="", style=0, **kwargs) -> None:
            super().__init__(parent, title=message)

        def ShowModal(self) -> int:
            return _FakeWx.FileDialog.next_modal

        def GetPath(self) -> str:
            return _FakeWx.FileDialog.next_path

    class ProgressDialog(_FakeDialog):
        def __init__(self, title, message, maximum=100, parent=None, style=0) -> None:
            super().__init__(parent, title=title)

        def Update(self, value, newmsg=""):
            return (True, False)

    class StandardPaths:
        @staticmethod
        def Get():
            return SimpleNamespace(GetUserConfigDir=lambda: "/tmp/fabthermsim_wx_cfg")

    @staticmethod
    def GetApp():
        return _FakeWx._active_app

    @staticmethod
    def GetActiveWindow():
        return None

    @staticmethod
    def GetTopLevelWindows():
        return []

    @staticmethod
    def CallAfter(func, *args, **kwargs) -> None:
        func(*args, **kwargs)

    @staticmethod
    def MessageBox(message: str, caption: str = "", style: int = 0) -> None:
        _FakeWx.messages.append((caption, str(message)))


@pytest.fixture
def fake_wx(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> _FakeWx:
    """Install ``_FakeWx`` cleanly for a test and restore module state afterward."""
    _FakeWx._active_app = None
    _FakeWx.messages = []
    _FakeWx.FileDialog.next_path = ""
    _FakeWx.FileDialog.next_modal = _FakeWx.ID_CANCEL

    fake = _FakeWx()
    fake.StandardPaths = type(
        "StandardPaths",
        (),
        {"Get": staticmethod(lambda: SimpleNamespace(GetUserConfigDir=lambda: str(tmp_path / "cfg")))},
    )
    monkeypatch.setitem(sys.modules, "wx", fake)
    monkeypatch.setitem(sys.modules, "wx.adv", _FakeWxAdv)
    # Force reload of upstream gui_dialogs/thermal_plugin against fake wx if previously imported
    for mod_name in ("KiCad_Thermal_Sim.gui_dialogs", "KiCad_Thermal_Sim.thermal_plugin"):
        sys.modules.pop(mod_name, None)

    prev_pcbnew = sys.modules.get("pcbnew")
    pcbnew_shim.ensure_pcbnew_shim(force=True)
    try:
        yield fake
    finally:
        for mod_name in ("KiCad_Thermal_Sim.gui_dialogs", "KiCad_Thermal_Sim.thermal_plugin"):
            sys.modules.pop(mod_name, None)
        if prev_pcbnew is not None and not getattr(prev_pcbnew, "_is_fabthermsim_shim", False):
            sys.modules["pcbnew"] = prev_pcbnew


@pytest.fixture
def gui_board_xml(tmp_path: Path) -> Path:
    path = tmp_path / "gui_board.xml"
    path.write_text(_GUI_SAMPLE_IPC2581_XML, encoding="utf-8")
    return path


def test_missing_wxpython_graceful_fallback(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    real_import = builtins.__import__

    def _block_wx(name, *args, **kwargs):
        if name == "wx" or name.startswith("wx."):
            raise ImportError("No module named 'wx'")
        return real_import(name, *args, **kwargs)

    monkeypatch.delitem(sys.modules, "wx", raising=False)
    monkeypatch.setattr(builtins, "__import__", _block_wx)

    rc = gui.launch_gui()
    captured = capsys.readouterr()
    assert rc == 1
    assert "pip install 'fabthermsim[gui]'" in captured.err


def test_controller_load_heatsink_and_upstream_settings_dialog(
    fake_wx: _FakeWx, gui_board_xml: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    ctrl = gui.StandaloneThermalController(wx_module=fake_wx)
    summary = ctrl.load_file(gui_board_xml)

    assert summary["layer_count"] == 4
    assert summary["layers"] == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    assert summary["component_count"] == 2
    assert summary["pad_count"] >= 3
    assert summary["net_count"] >= 2
    assert summary["zone_count"] == 1
    assert summary["native_eco1_count"] == 0
    assert summary["custom_heatsink_count"] == 0
    assert "F.Cu" in ctrl.stackup_details

    # Add programmatic heatsink region (for IPC-2581 without Eco1)
    hs_summary = ctrl.set_heatsink_regions([(10.0, -25.0, 20.0, 20.0)])
    assert hs_summary["custom_heatsink_count"] == 1
    assert hs_summary["total_eco1_count"] == 1

    # Open upstream SettingsDialog and verify settings + preflight + selection provider
    dlg = ctrl.open_settings_dialog()
    assert dlg is not None
    assert dlg.chk_heatsink.GetValue() is True

    # Set a manual power pad from board_pads (matching PadPickerDialog output) and verify preflight passes
    u1_37_desc = next(p for p in ctrl.board_pads if "U1-37" in p["name"])
    u1_37_desc = dict(u1_37_desc)
    u1_37_desc["power"] = "2.0"
    dlg.power_pads = [u1_37_desc]
    dlg._power_pads_edited = True
    out_dir = tmp_path / "gui_out"
    out_dir.mkdir(parents=True, exist_ok=True)
    dlg.output_dir_input.SetValue(str(out_dir))
    values = dlg.get_values()
    assert values is not None
    assert values["use_heatsink"] is True

    preflight_res = dlg.preflight_callback(values)
    assert preflight_res.ready is True, preflight_res.errors

    # Verify upstream PadPickerDialog is NOT replaced with a duplicate 2D board
    assert ctrl._gui_dialogs_mod.PadPickerDialog is ctrl._orig_pad_picker_cls

    # Verify selection_provider returns [] cleanly when no main-board pads are selected
    assert dlg.selection_provider() == []

    # Select a pad on the main 2D board and verify selection_provider returns it directly
    ctrl.set_selected_pad_keys([ctrl.board_pads[0]["pad_key"]])
    picked = dlg.selection_provider()
    assert len(picked) == 1
    assert picked[0]["pad_key"] == ctrl.board_pads[0]["pad_key"]

    # Verify run_callback invokes plugin._run_simulation with resolved focus pads
    called = {}

    def _spy_run(board, copper_ids, layer_names, bbox, pads_list, settings, stack_info, pad_names, **kw):
        called["board"] = board
        called["settings"] = settings
        called["focus_pads"] = kw.get("focus_pads")

    monkeypatch.setattr(ctrl.plugin, "_run_simulation", _spy_run)
    dlg.run_callback(values)
    assert called["board"] is ctrl.board
    assert len(called["focus_pads"]) == 1

    dlg.close_callback()
    assert ctrl.plugin.settings_dialog is None


def test_heatsink_regions_dialog_and_main_frame(fake_wx: _FakeWx, gui_board_xml: Path):
    ctrl = gui.StandaloneThermalController(wx_module=fake_wx)
    ctrl.load_file(gui_board_xml)

    # Test HeatsinkRegionsDialog directly
    HsDialog = gui.create_heatsink_regions_dialog_class(fake_wx)
    hs_dlg = HsDialog(
        None,
        initial_regions=[],
        board_bbox_mm=(0.0, -30.0, 40.0, 30.0),
        native_eco1_count=0,
    )
    hs_dlg.txt_x.SetValue("5.0")
    hs_dlg.txt_y.SetValue("-20.0")
    hs_dlg.txt_w.SetValue("15.0")
    hs_dlg.txt_h.SetValue("10.0")
    hs_dlg._on_add_region(None)
    assert len(hs_dlg.get_regions()) == 1

    # Invalid region triggers error MessageBox instead of appending
    hs_dlg.txt_w.SetValue("-2.0")
    hs_dlg._on_add_region(None)
    assert len(hs_dlg.get_regions()) == 1
    assert any("Invalid Heatsink Region" in cap for cap, _ in fake_wx.messages)

    hs_dlg._on_full_board_preset(None)
    assert len(hs_dlg.get_regions()) == 2
    hs_dlg.region_list.Select(0, True)
    hs_dlg._on_remove_selected(None)
    assert len(hs_dlg.get_regions()) == 1
    hs_dlg._on_clear_all(None)
    assert hs_dlg.get_regions() == []

    # Test FabThermSimFrame + launch_gui flow
    rc = gui.launch_gui(
        board_path=gui_board_xml,
        heatsink_regions=[{"x_mm": 12.0, "y_mm": -22.0, "width_mm": 16.0, "height_mm": 16.0}],
        wx_module=fake_wx,
        start_mainloop=True,
    )
    assert rc == 0
    assert fake_wx.GetApp().mainloop_entered is True

    FrameCls = gui.create_main_frame_class(fake_wx)
    frame = FrameCls(ctrl)
    assert frame.btn_heatsink.IsEnabled() is True
    assert frame.btn_configure.IsEnabled() is True
    assert "gui_board.xml" in frame.lbl_dimensions.GetLabel()

    # Test File -> Open dialog flow
    _FakeWx.FileDialog.next_path = str(gui_board_xml)
    _FakeWx.FileDialog.next_modal = _FakeWx.ID_OK
    frame._on_open_file(None)
    assert ctrl.board_summary["custom_heatsink_count"] == 0
    assert "No User.Eco1" in frame.lbl_heatsink_hint.GetLabel()

    frame._on_about(None)
    assert any("About FabThermSim" in cap for cap, _ in fake_wx.messages)
    frame._on_close(None)


def _mouse_ev(px: float, py: float, *, shift: bool = False):
    return SimpleNamespace(
        GetPosition=lambda: SimpleNamespace(x=px, y=py),
        GetX=lambda: px,
        GetY=lambda: py,
        ShiftDown=lambda: shift,
        ControlDown=lambda: False,
        CmdDown=lambda: False,
        GetWheelRotation=lambda: 0,
        Skip=lambda: None,
    )


def test_main_frame_2d_canvas_selection_flows_into_settings_dialog(
    fake_wx: _FakeWx, gui_board_xml: Path
):
    ctrl = gui.StandaloneThermalController(wx_module=fake_wx)
    ctrl.load_file(gui_board_xml)
    FrameCls = gui.create_main_frame_class(fake_wx)
    frame = FrameCls(ctrl)

    # Select U1.37 and Shift-select J1.1 on the embedded 2D board viewer
    u1_37 = ctrl.view_model.find_pad_by_name("U1.37")
    j1_1 = ctrl.view_model.find_pad_by_name("J1.1")
    assert u1_37 is not None and j1_1 is not None

    px0, py0 = frame.board_viewer.canvas.viewport.world_to_screen(u1_37.x_mm, u1_37.y_mm)
    frame.board_viewer.canvas._on_left_down(_mouse_ev(px0, py0))
    frame.board_viewer.canvas._on_left_up(_mouse_ev(px0, py0))

    px1, py1 = frame.board_viewer.canvas.viewport.world_to_screen(j1_1.x_mm, j1_1.y_mm)
    frame.board_viewer.canvas._on_left_down(_mouse_ev(px1, py1, shift=True))
    frame.board_viewer.canvas._on_left_up(_mouse_ev(px1, py1, shift=True))

    assert "U1-37 [GND]" in frame.lbl_selected_pads.GetLabel()
    assert "J1-1 [VIN]" in frame.lbl_selected_pads.GetLabel()

    kwargs = ctrl.build_settings_dialog_kwargs(parent_window=frame)
    assert kwargs["selected_count"] == 2
    assert len(kwargs["initial_power_pads"]) == 2
    assert any("U1-37 [GND]" in s for s in kwargs["pad_names"])

    dlg = ctrl.open_settings_dialog(parent_window=frame)
    power_keys = {p["pad_key"] for p in dlg.power_pads}
    assert u1_37.pad_key in power_keys
    assert j1_1.pad_key in power_keys
    dlg.close_callback()
    frame._on_close(None)


def test_main_frame_heatsink_drag_syncs_controller_and_settings(
    fake_wx: _FakeWx, gui_board_xml: Path
):
    ctrl = gui.StandaloneThermalController(wx_module=fake_wx)
    ctrl.load_file(gui_board_xml)
    FrameCls = gui.create_main_frame_class(fake_wx)
    frame = FrameCls(ctrl)

    frame.board_viewer.set_mode("draw_heatsink")
    p0 = frame.board_viewer.canvas.viewport.world_to_screen(8.0, -24.0)
    p1 = frame.board_viewer.canvas.viewport.world_to_screen(28.0, -6.0)
    frame.board_viewer.canvas._on_left_down(_mouse_ev(*p0))
    frame.board_viewer.canvas._on_motion(_mouse_ev(*p1))
    frame.board_viewer.canvas._on_left_up(_mouse_ev(*p1))

    assert len(ctrl.heatsink_regions) == 1
    assert ctrl.board_summary["custom_heatsink_count"] == 1
    assert ctrl.board_summary["total_eco1_count"] == 1
    assert ctrl.heatsink_regions[0]["width_mm"] == pytest.approx(20.0, abs=0.3)

    dlg = ctrl.open_settings_dialog(parent_window=frame)
    assert dlg.chk_heatsink.GetValue() is True
    dlg.close_callback()

    frame.board_viewer._on_clear_heatsinks(None)
    assert ctrl.heatsink_regions == []
    assert ctrl.board_summary["custom_heatsink_count"] == 0
    frame._on_close(None)


def test_single_board_selection_provider_and_list_pad_picker(
    fake_wx: _FakeWx, gui_board_xml: Path, monkeypatch: pytest.MonkeyPatch
):
    ctrl = gui.StandaloneThermalController(wx_module=fake_wx)
    ctrl.load_file(gui_board_xml)
    FrameCls = gui.create_main_frame_class(fake_wx)
    frame = FrameCls(ctrl)

    # Upstream PadPickerDialog must remain the lightweight list-only dialog (no 2D board)
    assert ctrl._gui_dialogs_mod.PadPickerDialog is ctrl._orig_pad_picker_cls
    assert not hasattr(ctrl, "_visual_pad_picker_cls")

    picker_instances = []
    orig_picker_init = ctrl._gui_dialogs_mod.PadPickerDialog.__init__

    def _spy_picker_init(self_dlg, *args, **kwargs):
        orig_picker_init(self_dlg, *args, **kwargs)
        picker_instances.append(self_dlg)

    monkeypatch.setattr(ctrl._gui_dialogs_mod.PadPickerDialog, "__init__", _spy_picker_init)

    dlg = ctrl.open_settings_dialog(parent_window=frame)

    # 1. Select U1.1 on the main 2D board -> Heat Sources "Add Selected" uses it with ZERO popup
    u1_1_item = ctrl.view_model.find_pad_by_name("U1.1")
    j1_1_item = ctrl.view_model.find_pad_by_name("J1.1")
    u1_37_item = ctrl.view_model.find_pad_by_name("U1.37")
    assert u1_1_item is not None and j1_1_item is not None and u1_37_item is not None

    px, py = frame.board_viewer.canvas.viewport.world_to_screen(u1_1_item.x_mm, u1_1_item.y_mm)
    frame.board_viewer.canvas._on_left_down(_mouse_ev(px, py))
    frame.board_viewer.canvas._on_left_up(_mouse_ev(px, py))

    dlg._on_power_add_selection(None)
    assert picker_instances == []
    assert any(p["pad_key"] == u1_1_item.pad_key for p in dlg.power_pads)

    # 2. Direct "-> Heat Sources" button on main frame pushes newly selected U1.37 to open SettingsDialog
    px37, py37 = frame.board_viewer.canvas.viewport.world_to_screen(u1_37_item.x_mm, u1_37_item.y_mm)
    frame.board_viewer.canvas._on_left_down(_mouse_ev(px37, py37))
    frame.board_viewer.canvas._on_left_up(_mouse_ev(px37, py37))
    frame._on_send_to_heat_sources(None)
    assert picker_instances == []
    assert any(p["pad_key"] == u1_37_item.pad_key for p in dlg.power_pads)

    # 3. Current Heating -> "Add Selected" on From uses main-board selection with ZERO popup
    px_j1, py_j1 = frame.board_viewer.canvas.viewport.world_to_screen(j1_1_item.x_mm, j1_1_item.y_mm)
    frame.board_viewer.canvas._on_left_down(_mouse_ev(px_j1, py_j1))
    frame.board_viewer.canvas._on_left_up(_mouse_ev(px_j1, py_j1))
    dlg._on_flow_add_selection("from")
    assert picker_instances == []
    assert len(dlg.current_flows) == 1
    assert dlg.current_flows[0]["from_pads"][0]["pad_key"] == j1_1_item.pad_key

    # 4. Current Heating -> "Pick..." on To opens upstream's compact list-only PadPickerDialog (no 2D viewer)
    u1_1_desc = next(p for p in ctrl.board_pads if p["pad_key"] == u1_1_item.pad_key)
    monkeypatch.setattr(
        ctrl._gui_dialogs_mod.PadPickerDialog,
        "get_selected_pads",
        lambda self_dlg: [dict(u1_1_desc)],
    )
    dlg._on_flow_pick_pads("to")
    assert len(picker_instances) == 1
    assert not hasattr(picker_instances[0], "viewer")
    assert dlg.current_flows[0]["to_pads"][0]["pad_key"] == u1_1_item.pad_key

    dlg.close_callback()
    frame._on_close(None)


def test_heatsink_side_ui_sync_preview_run_and_cli(
    fake_wx: _FakeWx, gui_board_xml: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    ctrl = gui.StandaloneThermalController(wx_module=fake_wx)
    summary = ctrl.load_file(gui_board_xml)
    assert summary["heatsink_side"] == "bottom"
    assert ctrl.heatsink_side == "bottom"
    assert getattr(ctrl.view_model, "heatsink_side", "bottom") == "bottom"

    FrameCls = gui.create_main_frame_class(fake_wx)
    frame = FrameCls(ctrl)
    assert frame.heatsink_side_choice.GetSelection() == 0
    assert frame.board_viewer.lbl_heatsink_legend.GetLabel() == "Heatsink (Bottom)"

    # Switch Heatsink Side to Top (F.Cu) in main frame
    frame.heatsink_side_choice.SetSelection(1)
    frame._on_heatsink_side_changed(None)
    assert ctrl.heatsink_side == "top"
    assert ctrl.board.heatsink_side == "top"
    assert ctrl.view_model.heatsink_side == "top"
    assert frame.board_viewer.lbl_heatsink_legend.GetLabel() == "Heatsink (Top)"
    assert "Top (F.Cu)" in frame.lbl_heatsink_hint.GetLabel()

    # HeatsinkRegionsDialog syncs heatsink side
    HsDialog = gui.create_heatsink_regions_dialog_class(fake_wx)
    hs_dlg = HsDialog(
        frame,
        initial_regions=[],
        board_bbox_mm=(0.0, -30.0, 40.0, 30.0),
        initial_heatsink_side="top",
    )
    assert hs_dlg.get_heatsink_side() == "top"
    hs_dlg.heatsink_side_choice.SetSelection(0)
    assert hs_dlg.get_heatsink_side() == "bottom"
    hs_dlg.Destroy()

    # Verify SettingsDialog preview_callback, preflight_callback, and run_callback receive heatsink_side="top"
    ctrl.set_selected_pad_keys([ctrl.board_pads[0]["pad_key"]])
    dlg = ctrl.open_settings_dialog(parent_window=frame)
    out_dir = tmp_path / "hs_top_out"
    out_dir.mkdir(parents=True, exist_ok=True)
    dlg.output_dir_input.SetValue(str(out_dir))
    values = dlg.get_values()
    assert values is not None

    preview_calls = []
    monkeypatch.setattr(
        ctrl.plugin,
        "generate_preview",
        lambda settings, layers: preview_calls.append(dict(settings)) or "preview.png",
    )
    dlg.preview_callback(values, ctrl.layer_names)
    assert len(preview_calls) == 1
    assert preview_calls[0]["heatsink_side"] == "top"

    run_calls = []
    monkeypatch.setattr(
        ctrl.plugin,
        "_run_simulation",
        lambda board, copper_ids, layer_names, bbox, pads_list, settings, stack_info, pad_names, **kw: run_calls.append(
            (getattr(board, "heatsink_side", None), dict(settings))
        ),
    )
    dlg.run_callback(values)
    assert len(run_calls) == 1
    assert run_calls[0][0] == "top"
    assert run_calls[0][1]["heatsink_side"] == "top"

    dlg.close_callback()
    frame._on_close(None)

    # Verify gui.main supports --heatsink-side top
    launched = []
    monkeypatch.setattr(
        gui,
        "launch_gui",
        lambda **kw: launched.append(kw) or 0,
    )
    rc = gui.main(["--heatsink-side", "top", str(gui_board_xml)])
    assert rc == 0
    assert launched[0]["heatsink_side"] == "top"
    assert launched[0]["board_path"] == str(gui_board_xml)


def test_heatsink_regions_dialog_mixed_rect_and_polygon(
    fake_wx: _FakeWx, gui_board_xml: Path
):
    HsDialog = gui.create_heatsink_regions_dialog_class(fake_wx)
    hs_dlg = HsDialog(
        None,
        initial_regions=[
            {"x_mm": 2.0, "y_mm": -28.0, "width_mm": 8.0, "height_mm": 6.0},
            {
                "kind": "polygon",
                "points_mm": [[12.0, -25.0], [28.0, -25.0], [28.0, -15.0], [20.0, -15.0], [20.0, -8.0], [12.0, -8.0]],
            },
        ],
        board_bbox_mm=(0.0, -30.0, 40.0, 30.0),
        native_eco1_count=0,
    )

    assert len(hs_dlg.region_list._items) == 2
    assert hs_dlg.region_list._items[0][0] == "Rect"
    assert hs_dlg.region_list._items[1][0] == "Polygon"
    assert "6 pts" in hs_dlg.region_list._items[1][1]

    # Add a triangle polygon via text coordinates
    hs_dlg.txt_poly.SetValue("30,-20; 38,-20; 34,-10")
    hs_dlg._on_add_polygon(None)
    regs = hs_dlg.get_regions()
    assert len(regs) == 3
    assert regs[2]["kind"] == "polygon"
    assert len(regs[2]["points_mm"]) == 3
    assert hs_dlg.region_list._items[2][0] == "Polygon"

    # Invalid polygon text shows error MessageBox without adding
    hs_dlg.txt_poly.SetValue("1,2; 3,4")
    hs_dlg._on_add_polygon(None)
    assert len(hs_dlg.get_regions()) == 3
    assert any("Invalid Heatsink Region" in cap for cap, _ in fake_wx.messages)

    # Remove the rect row and verify both polygons remain
    hs_dlg.region_list.Select(0, True)
    hs_dlg._on_remove_selected(None)
    regs_after = hs_dlg.get_regions()
    assert len(regs_after) == 2
    assert all(r["kind"] == "polygon" for r in regs_after)
    hs_dlg.Destroy()


def test_main_frame_heatsink_poly_draw_syncs_controller_and_settings(
    fake_wx: _FakeWx, gui_board_xml: Path
):
    ctrl = gui.StandaloneThermalController(wx_module=fake_wx)
    ctrl.load_file(gui_board_xml)
    FrameCls = gui.create_main_frame_class(fake_wx)
    frame = FrameCls(ctrl)

    frame.board_viewer.set_mode("draw_heatsink_poly")
    l_pts = [
        (5.0, -25.0),
        (25.0, -25.0),
        (25.0, -15.0),
        (15.0, -15.0),
        (15.0, -5.0),
        (5.0, -5.0),
    ]
    for wx_mm, wy_mm in l_pts:
        px, py = frame.board_viewer.canvas.viewport.world_to_screen(wx_mm, wy_mm)
        frame.board_viewer.canvas._on_left_down(_mouse_ev(px, py))
        frame.board_viewer.canvas._on_left_up(_mouse_ev(px, py))

    # Close via Enter key
    frame.board_viewer.canvas._on_key_down(
        SimpleNamespace(GetKeyCode=lambda: fake_wx.WXK_RETURN, Skip=lambda: None)
    )

    assert len(ctrl.heatsink_regions) == 1
    assert ctrl.heatsink_regions[0]["kind"] == "polygon"
    assert len(ctrl.heatsink_regions[0]["points_mm"]) == 6
    assert ctrl.board_summary["custom_heatsink_count"] == 1
    assert ctrl.board_summary["total_eco1_count"] == 1

    dlg = ctrl.open_settings_dialog(parent_window=frame)
    assert dlg.chk_heatsink.GetValue() is True
    dlg.close_callback()
    frame._on_close(None)


def test_gui_engine_status_native_v5_and_fallback(
    fake_wx: _FakeWx, gui_board_xml: Path, monkeypatch: pytest.MonkeyPatch
):
    ctrl = gui.StandaloneThermalController(wx_module=fake_wx)
    FrameCls = gui.create_main_frame_class(fake_wx)

    # 1. Native C++/OpenMP v5 active
    monkeypatch.setattr(
        gui.upstream_bridge,
        "get_upstream_info",
        lambda: {
            "plugin_version": "0.5.6",
            "git_commit": "972d5fa",
            "pcbnew_shim_active": True,
            "capabilities": {
                "has_native_core": True,
                "native_core_version": 5,
                "has_native_mg": True,
                "has_native_compact": True,
                "has_native_pcg": True,
                "has_native_zline": True,
            },
        },
    )
    native_status = ctrl.get_engine_status()
    assert native_status == {
        "has_native_core": True,
        "native_core_version": 5,
        "has_native_mg": True,
        "has_native_compact": True,
        "has_native_pcg": True,
        "has_native_zline": True,
        "label": "Engine: Native C++/OpenMP v5 (multi-core)",
    }

    frame_native = FrameCls(ctrl)
    assert (
        frame_native.lbl_engine_status.GetLabel()
        == "Engine: Native C++/OpenMP v5 (multi-core)"
    )
    assert "Native C++/OpenMP v5" in frame_native.status_text

    ctrl.load_file(gui_board_xml)
    frame_native.refresh_summary()
    assert (
        frame_native.lbl_engine_status.GetLabel()
        == "Engine: Native C++/OpenMP v5 (multi-core)"
    )
    assert "Native C++/OpenMP v5" in frame_native.status_text
    frame_native._on_close(None)

    # 2. Fallback when native core is unavailable
    monkeypatch.setattr(
        gui.upstream_bridge,
        "get_upstream_info",
        lambda: {
            "plugin_version": "0.5.6",
            "git_commit": "972d5fa",
            "pcbnew_shim_active": True,
            "capabilities": {
                "has_native_core": False,
                "native_core_version": None,
                "has_native_mg": False,
                "has_native_compact": False,
                "has_native_pcg": False,
                "has_native_zline": False,
            },
        },
    )
    fallback_status = ctrl.get_engine_status()
    assert fallback_status["has_native_core"] is False
    assert fallback_status["native_core_version"] is None
    assert (
        fallback_status["label"]
        == "Engine: NumPy/SciPy fallback (single-core \u2014 native core unavailable)"
    )

    frame_fallback = FrameCls(ctrl)
    assert (
        frame_fallback.lbl_engine_status.GetLabel()
        == "Engine: NumPy/SciPy fallback (single-core \u2014 native core unavailable)"
    )
    assert "NumPy/SciPy fallback" in frame_fallback.status_text
    frame_fallback._on_close(None)


def test_gui_simulation_uses_compact_operator_for_bottom_and_top_heatsink_side(
    fake_wx: _FakeWx, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Verify GUI ``fast_native`` runs use ``CompactStructuredThermalOperator`` for both sides."""
    def _make_sym_board_xml(path: Path, pad_layer: str) -> Path:
        mirror_attr = ' mirror="true"' if pad_layer == "B.Cu" else ""
        xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<IPC-2581 xmlns="http://webstds.ipc.org/2581" revision="C">
  <Content roleRef="Owner">
    <FunctionMode mode="ASSEMBLY"/>
    <StepRef name="SYM_GUI"/>
    <DictionaryStandard units="MILLIMETER">
      <EntryStandard id="PAD_HEAT"><RectCenter width="4.0" height="4.0"/></EntryStandard>
    </DictionaryStandard>
  </Content>
  <Ecad name="Design">
    <CadHeader units="MILLIMETER"/>
    <CadData>
      <Layer name="F.Cu" layerFunction="CONDUCTOR" polarity="POSITIVE" side="TOP"/>
      <Layer name="DIEL" layerFunction="DIELCORE" polarity="POSITIVE" side="INTERNAL"/>
      <Layer name="B.Cu" layerFunction="CONDUCTOR" polarity="POSITIVE" side="BOTTOM"/>
      <Stackup name="Stack2L" overallThickness="1.0">
        <StackupGroup name="Core" thickness="1.0">
          <StackupLayer layerOrGroupRef="F.Cu" thickness="0.035" sequence="1"/>
          <StackupLayer layerOrGroupRef="DIEL" thickness="0.930" sequence="2"/>
          <StackupLayer layerOrGroupRef="B.Cu" thickness="0.035" sequence="3"/>
        </StackupGroup>
      </Stackup>
      <Step name="SYM_GUI" type="BOARD">
        <Profile><Contour><Polygon>
          <PolyBegin x="0.0" y="0.0"/>
          <PolyStepSegment x="24.0" y="0.0"/>
          <PolyStepSegment x="24.0" y="24.0"/>
          <PolyStepSegment x="0.0" y="24.0"/>
        </Polygon></Contour></Profile>
        <Component refDes="U1" packageRef="PKG" layerRef="{pad_layer}" mountType="SMT"{mirror_attr}>
          <Location x="12.0" y="12.0"/>
        </Component>
        <LayerFeature layerRef="{pad_layer}">
          <Set net="HEAT" polarity="POSITIVE" padUsage="TOEPRINT">
            <Pad>
              <Location x="12.0" y="12.0"/>
              <StandardPrimitiveRef id="PAD_HEAT"/>
              <PinRef componentRef="U1" pin="1"/>
            </Pad>
          </Set>
        </LayerFeature>
      </Step>
    </CadData>
  </Ecad>
</IPC-2581>
"""
        path.write_text(xml, encoding="utf-8")
        return path

    ctrl = gui.StandaloneThermalController(wx_module=fake_wx)
    tp_mod = ctrl._thermal_plugin_mod
    assert tp_mod.build_structured_operator is tp_mod._ORIG_BUILD_STRUCTURED_OPERATOR
    assert tp_mod.build_heatsink_model is tp_mod._ORIG_BUILD_HEATSINK_MODEL
    assert tp_mod.CompactStructuredThermalOperator is not None

    recorded = {}
    orig_mf = tp_mod.run_simulation_matrix_free

    def _spy_mf(config, operator, *args, **kwargs):
        res = orig_mf(config, operator, *args, **kwargs)
        recorded[ctrl.heatsink_side] = {
            "operator": operator,
            "T": np.array(res.T, dtype=np.float64, copy=True),
        }
        return res

    monkeypatch.setattr(tp_mod, "run_simulation_matrix_free", _spy_mf)

    hs_rect = [{"x_mm": 4.0, "y_mm": -20.0, "width_mm": 16.0, "height_mm": 16.0}]
    for side, pad_layer, h_top, h_bot in (
        ("bottom", "F.Cu", 10.0, 5.0),
        ("top", "B.Cu", 5.0, 10.0),
    ):
        board_xml = _make_sym_board_xml(tmp_path / f"sym_{side}.xml", pad_layer)
        ctrl.load_file(board_xml, heatsink_regions=hs_rect, heatsink_side=side)
        dlg = ctrl.open_settings_dialog()
        pad_desc = dict(ctrl.board_pads[0])
        pad_desc["power"] = "2.0"
        dlg.power_pads = [pad_desc]
        dlg._power_pads_edited = True
        out_dir = tmp_path / f"gui_compact_{side}"
        out_dir.mkdir(parents=True, exist_ok=True)
        dlg.output_dir_input.SetValue(str(out_dir))
        values = dlg.get_values()
        assert values is not None
        values.update({
            "compute_engine": "fast_native",
            "steady_state": True,
            "res": 1.0,
            "amb": 25.0,
            "h_conv": h_top,
            "h_conv_bottom": h_bot,
            "use_heatsink": True,
            "pad_sink_mode": "heatsink",
            "heatsink_rth_kw": 3.0,
            "pad_k": 3.0,
            "pad_th": 1.0,
            "pad_contact_factor": 0.4,
            "heatsink_side": side,
        })
        dlg.run_callback(values)
        assert ctrl.plugin.operator_cache.key.endswith(":compact_uniform")
        assert isinstance(
            ctrl.plugin.operator_cache.value[1],
            tp_mod.CompactStructuredThermalOperator,
        )
        assert isinstance(
            recorded[side]["operator"],
            tp_mod.CompactStructuredThermalOperator,
        )
        dlg.close_callback()

    # Verify exact Z-mirror symmetry (< 1e-4 C) on the GUI Compact v4 path
    t_bot = recorded["bottom"]["T"]
    t_top = recorded["top"]["T"]
    assert float(np.max(np.abs(t_top[::-1] - t_bot))) < 1e-4


def test_gui_heatsink_sidecar_autoload_autosave_save_load_and_run_copy(
    fake_wx: _FakeWx, gui_board_xml: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Verify GUI sidecar auto-save/auto-load, Save/Load dialog buttons, read-only dir safety, and run copy."""
    from fabthermsim import api

    sidecar_path = api.default_heatsink_sidecar_path(gui_board_xml)
    assert not sidecar_path.exists()

    ctrl = gui.StandaloneThermalController(wx_module=fake_wx)
    ctrl.load_file(gui_board_xml)

    # 1. Drawing/setting heatsink regions & heatsink_side auto-saves <board_stem>.fabthermsim.json
    mixed_regions = [
        {"x_mm": 4.0, "y_mm": -26.0, "width_mm": 12.0, "height_mm": 8.0},
        {"kind": "polygon", "points_mm": [[18.0, -25.0], [34.0, -25.0], [34.0, -10.0], [18.0, -10.0]]},
    ]
    ctrl.set_heatsink_side("top")
    ctrl.set_heatsink_regions(mixed_regions)
    assert sidecar_path.is_file()
    saved = api.load_heatsink_geometry(sidecar_path)
    assert saved["heatsink_side"] == "top"
    assert saved["heatsink_regions"] == mixed_regions

    # 2. Reloading the same board in a fresh controller automatically restores regions & side
    ctrl2 = gui.StandaloneThermalController(wx_module=fake_wx)
    summary2 = ctrl2.load_file(gui_board_xml)
    assert summary2["heatsink_side"] == "top"
    assert summary2["custom_heatsink_count"] == 2
    assert ctrl2.heatsink_regions == mixed_regions
    assert ctrl2.heatsink_side == "top"

    # Also verify launch_gui without explicit heatsink args restores the sidecar
    rc = gui.launch_gui(board_path=gui_board_xml, wx_module=fake_wx, start_mainloop=False)
    assert rc == 0

    # 3. HeatsinkRegionsDialog Save... & Load... JSON round-trip
    HsDialog = gui.create_heatsink_regions_dialog_class(fake_wx)
    export_path = tmp_path / "custom_tim_variant.fabthermsim.json"
    hs_dlg = HsDialog(
        None,
        initial_regions=mixed_regions,
        board_bbox_mm=(0.0, -30.0, 40.0, 30.0),
        native_eco1_count=0,
        initial_heatsink_side="top",
        board_path=str(gui_board_xml),
    )
    _FakeWx.FileDialog.next_path = str(export_path)
    _FakeWx.FileDialog.next_modal = _FakeWx.ID_OK
    hs_dlg._on_save_json(None)
    assert export_path.is_file()

    # Clear dialog state, then Load... back from export_path
    hs_dlg._on_clear_all(None)
    hs_dlg.heatsink_side_choice.SetSelection(0)
    assert hs_dlg.get_regions() == []
    assert hs_dlg.get_heatsink_side() == "bottom"

    _FakeWx.FileDialog.next_path = str(export_path)
    _FakeWx.FileDialog.next_modal = _FakeWx.ID_OK
    hs_dlg._on_load_json(None)
    assert hs_dlg.get_regions() == mixed_regions
    assert hs_dlg.get_heatsink_side() == "top"
    hs_dlg.Destroy()

    # 4. Read-only board directory (OSError/PermissionError) must never crash GUI controller
    def _raise_readonly(*args, **kwargs):
        raise PermissionError("Read-only directory")

    monkeypatch.setattr(api, "save_heatsink_geometry", _raise_readonly)
    ctrl2.add_heatsink_region({"x_mm": 1.0, "y_mm": -5.0, "width_mm": 3.0, "height_mm": 3.0})
    assert len(ctrl2.heatsink_regions) == 3
    monkeypatch.undo()

    # 5. GUI simulation run archives heatsink_geometry.json inside run_dir
    dlg = ctrl2.open_settings_dialog()
    u1_37 = next(p for p in ctrl2.board_pads if "U1-37" in p["name"])
    u1_37 = dict(u1_37)
    u1_37["power"] = "2.0"
    dlg.power_pads = [u1_37]
    dlg._power_pads_edited = True
    out_dir = tmp_path / "gui_persist_run"
    out_dir.mkdir(parents=True, exist_ok=True)
    dlg.output_dir_input.SetValue(str(out_dir))
    vals = dlg.get_values()
    assert vals is not None
    vals.update({
        "compute_engine": "fast_native",
        "steady_state": True,
        "res": 1.0,
        "use_heatsink": True,
        "pad_sink_mode": "heatsink",
    })
    dlg.run_callback(vals)
    run_dir = Path(ctrl2.plugin.last_artifacts.run_dir)
    run_hs_json = run_dir / "heatsink_geometry.json"
    assert run_hs_json.is_file()
    archived = api.load_heatsink_geometry(run_hs_json)
    assert archived["heatsink_side"] == "top"
    assert len(archived["heatsink_regions"]) == 3
    dlg.close_callback()


def test_gui_accepts_0_01_mm_resolution_and_clears_caches_before_large_run(
    fake_wx: _FakeWx, gui_board_xml: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Verify GUI SettingsDialog accepts 0.01 mm and clears stale caches before >=5M-node runs."""
    ctrl = gui.StandaloneThermalController(wx_module=fake_wx)
    ctrl.load_file(gui_board_xml)

    dlg = ctrl.open_settings_dialog()
    u1_37 = dict(next(p for p in ctrl.board_pads if "U1-37" in p["name"]))
    u1_37["power"] = "2.0"
    dlg.power_pads = [u1_37]
    dlg._power_pads_edited = True
    out_dir = tmp_path / "gui_fine_res"
    out_dir.mkdir(parents=True, exist_ok=True)
    dlg.output_dir_input.SetValue(str(out_dir))
    dlg.res_input.SetValue(0.01)

    vals = dlg.get_values()
    assert vals is not None
    assert vals["res"] == pytest.approx(0.01)
    vals["grid_detail_level"] = "custom"
    vals["grid_node_budget"] = 60_000_000

    preflight_res = dlg.preflight_callback(vals)
    assert preflight_res.ready is True, preflight_res.errors
    assert preflight_res.grid.requested_res_mm == pytest.approx(0.01)
    assert preflight_res.grid.actual_res_mm == pytest.approx(0.01)
    assert preflight_res.grid.nodes >= 5_000_000

    # Populate stale caches simulating an earlier preview / smaller run
    ctrl.plugin.geometry_cache.key = "stale_geom"
    ctrl.plugin.geometry_cache.value = object()
    ctrl.plugin.operator_cache.put("stale_op", (1, 2, 3, 4))
    ctrl.plugin.electrical_cache.put("stale_elec", object())
    ctrl.plugin.factorization_cache.put("stale_fac", object())

    observed = {}

    def _spy_run_simulation(*args, **kwargs):
        observed["geom_val"] = ctrl.plugin.geometry_cache.value
        observed["op_val"] = ctrl.plugin.operator_cache.value
        observed["elec_val"] = ctrl.plugin.electrical_cache.value
        observed["fac_val"] = ctrl.plugin.factorization_cache.value

    monkeypatch.setattr(ctrl.plugin, "_run_simulation", _spy_run_simulation)
    dlg.run_callback(vals)

    assert observed["geom_val"] is None
    assert observed["op_val"] is None
    assert observed["elec_val"] is None
    assert observed["fac_val"] is None
    dlg.close_callback()


def test_save_settings_callback_accepts_optional_path_and_returns_true(
    fake_wx: _FakeWx, gui_board_xml: Path, tmp_path: Path
):
    """Verify save_settings_callback(settings, path) writes JSON and returns True."""
    ctrl = gui.StandaloneThermalController(wx_module=fake_wx)
    ctrl.load_file(gui_board_xml)
    ctrl.set_heatsink_side("top")

    kwargs = ctrl.build_settings_dialog_kwargs()
    assert "stack_info" in kwargs
    assert isinstance(kwargs["stack_info"], dict)
    saver = kwargs["save_settings_callback"]

    custom_path = tmp_path / "exported_settings.json"
    ok = saver({"res": 0.25, "time": 12.0}, str(custom_path))
    assert ok is True
    assert custom_path.is_file()
    saved = json.loads(custom_path.read_text(encoding="utf-8"))
    assert saved["res"] == pytest.approx(0.25)
    assert saved["heatsink_side"] == "top"

    # Single-argument invocation still works too
    assert saver({"res": 0.5}) is True


def test_fabthermsim_frame_uses_resizable_splitter_window(
    fake_wx: _FakeWx, gui_board_xml: Path
):
    """Verify FabThermSimFrame hosts left/right panes in a resizable SplitterWindow."""
    ctrl = gui.StandaloneThermalController(wx_module=fake_wx)
    FrameCls = gui.create_main_frame_class(fake_wx)
    frame = FrameCls(ctrl)
    try:
        assert frame.splitter is not None
        assert frame.splitter.win1 is frame.left_pane
        assert frame.splitter.win2 is frame.right_pane
        assert frame.splitter.min_pane_size >= 200
        assert frame.splitter.sash_gravity == pytest.approx(0.4)
        frame.splitter.SetSashPosition(340)
        assert frame.splitter.GetSashPosition() == 340
        assert frame.load_board_file(str(gui_board_xml)) is True
        assert "F.Cu" in frame.txt_stackup.GetValue()
    finally:
        frame.Destroy()


def test_default_output_dir_uses_loaded_ipc_board_directory(
    fake_wx: _FakeWx, gui_board_xml: Path, tmp_path: Path
):
    """Default output folder should always follow the loaded IPC-2581 board's directory."""
    stale_dir = tmp_path / "stale_other_board_results"
    stale_dir.mkdir(parents=True, exist_ok=True)

    ctrl = gui.StandaloneThermalController(wx_module=fake_wx)
    ctrl.plugin._save_settings({"output_dir": str(stale_dir)})
    ctrl.load_file(gui_board_xml)

    expected_dir = str(gui_board_xml.resolve().parent / "ThermalSim_results")
    kwargs = ctrl.build_settings_dialog_kwargs()
    assert kwargs["default_output_dir"] == expected_dir
    assert kwargs["defaults"]["output_dir"] == expected_dir

    dlg = ctrl.open_settings_dialog()
    assert dlg.output_dir_input.GetValue() == expected_dir
    dlg.close_callback()


def test_app_icon_recent_boards_and_frozen_upstream_resolution(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """Verify bundled icon lookup, recent-boards deduplication/cap, and frozen path lookup."""
    icon_path = gui._find_app_icon_path()
    assert icon_path is not None
    assert icon_path.is_file()
    assert icon_path.name == "fabthermsim.png"

    cfg_file = tmp_path / "cfg" / "recent_boards.json"
    monkeypatch.delenv("FABTHERMSIM_NO_CONFIG", raising=False)
    monkeypatch.setattr(gui, "_recent_boards_config_path", lambda: cfg_file)

    assert gui._load_recent_boards() == []
    paths = [tmp_path / f"board_{i}.xml" for i in range(10)]
    for p in paths:
        gui._record_recent_board(str(p), max_items=8)
    # Re-opening board_2 moves it to front without duplication
    recent = gui._record_recent_board(str(paths[2]), max_items=8)
    assert len(recent) == 8
    assert recent[0] == str(paths[2].resolve())
    assert recent.count(str(paths[2].resolve())) == 1
    assert gui._load_recent_boards(max_items=8) == recent

    # Frozen PyInstaller _MEIPASS resolution
    from fabthermsim import upstream_bridge

    fake_meipass = tmp_path / "bundle_root"
    fake_engine = fake_meipass / "engine" / "KiCad_Thermal_Sim"
    fake_engine.mkdir(parents=True)
    (fake_engine / "__init__.py").write_text("", encoding="utf-8")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(fake_meipass), raising=False)
    assert upstream_bridge._resolve_upstream_parent() == fake_meipass / "engine"
