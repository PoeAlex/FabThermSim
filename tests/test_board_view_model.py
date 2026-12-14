"""Comprehensive unit tests for ``fabthermsim.board_view_model``."""

from __future__ import annotations

import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from fabthermsim import pcbnew_shim, upstream_bridge
from fabthermsim.board_view_model import (
    BoardSelectionState,
    BoardViewModel,
    BoardViewport,
    ComponentLabelItem,
    Eco1RegionItem,
    LayerRenderData,
    PadHitItem,
    ViaRenderItem,
    ZoneRenderItem,
    _bbox_from_points,
    decimate_screen_points,
    default_layer_color,
    normalize_drag_rect,
    project_and_decimate_points,
)
from fabthermsim.ipc2581 import parse_ipc2581_bytes
from fixtures.ipc2581_samples import REV_C_MULTILAYER_XML


def _build_synthetic_4l_board(heatsink_regions=None):
    """Load the synthetic 4-layer IPC-2581 fixture into an ``IPC2581Board``."""
    doc = parse_ipc2581_bytes(
        REV_C_MULTILAYER_XML.encode("utf-8"), source_path="synth_4l.xml"
    )
    board = upstream_bridge.load_board(
        doc,
        heatsink_regions=heatsink_regions,
        force_shim=True,
    )
    hapi = upstream_bridge.get_headless_api()
    copper_ids, layer_names = hapi._detect_copper_layers(board)
    return board, copper_ids, layer_names


def _build_custom_hit_test_board():
    """Build a focused synthetic IPC-2581 XML board for precision hit-testing."""
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<IPC-2581 xmlns="http://webstds.ipc.org/2581" revision="C">
  <Content roleRef="Owner">
    <FunctionMode mode="ASSEMBLY"/>
    <StepRef name="HIT_BOARD"/>
    <DictionaryStandard units="MILLIMETER">
      <EntryStandard id="PAD_ROT_RECT">
        <RectCenter width="6.0" height="1.0"/>
      </EntryStandard>
      <EntryStandard id="PAD_TINY">
        <Circle diameter="0.4"/>
      </EntryStandard>
      <EntryStandard id="PAD_SMALL">
        <RectCenter width="1.2" height="1.2"/>
      </EntryStandard>
      <EntryStandard id="PAD_LARGE">
        <RectCenter width="6.0" height="6.0"/>
      </EntryStandard>
      <EntryStandard id="PAD_ROUND">
        <RectRound width="4.0" height="2.0" radius="0.5" upperLeft="true" upperRight="true" lowerLeft="true" lowerRight="true"/>
      </EntryStandard>
      <EntryStandard id="PAD_OVAL">
        <Oval width="4.0" height="1.2"/>
      </EntryStandard>
    </DictionaryStandard>
  </Content>
  <Ecad name="Design">
    <CadHeader units="MILLIMETER"/>
    <CadData>
      <Layer name="F.Cu" layerFunction="CONDUCTOR" polarity="POSITIVE" side="TOP"/>
      <Layer name="B.Cu" layerFunction="CONDUCTOR" polarity="POSITIVE" side="BOTTOM"/>
      <Stackup name="Stack2L" overallThickness="1.6" whereMeasured="METAL">
        <StackupGroup name="Core" thickness="1.6">
          <StackupLayer layerOrGroupRef="F.Cu" thickness="0.035" sequence="1"/>
          <StackupLayer layerOrGroupRef="B.Cu" thickness="0.035" sequence="2"/>
        </StackupGroup>
      </Stackup>
      <Step name="HIT_BOARD" type="BOARD">
        <Profile>
          <Contour>
            <Polygon>
              <PolyBegin x="0.0" y="0.0"/>
              <PolyStepSegment x="100.0" y="0.0"/>
              <PolyStepSegment x="100.0" y="80.0"/>
              <PolyStepSegment x="0.0" y="80.0"/>
            </Polygon>
          </Contour>
        </Profile>
        <Component refDes="U1" packageRef="PKG" layerRef="F.Cu" mountType="SMT">
          <Location x="20.0" y="20.0"/>
        </Component>
        <Component refDes="U2" packageRef="PKG" layerRef="B.Cu" mountType="SMT">
          <Location x="50.0" y="50.0"/>
        </Component>
        <LogicalNet name="VCC">
          <PinRef componentRef="U1" pin="1"/>
          <PinRef componentRef="U1" pin="3"/>
          <PinRef componentRef="U2" pin="1"/>
        </LogicalNet>
        <LogicalNet name="GND">
          <PinRef componentRef="U1" pin="2"/>
          <PinRef componentRef="U1" pin="4"/>
          <PinRef componentRef="U2" pin="2"/>
        </LogicalNet>
        <LayerFeature layerRef="F.Cu">
          <Set net="VCC" polarity="POSITIVE">
            <!-- Rotated 45 deg rect centered at (20, -20) in Y-down -->
            <Pad>
              <Location x="20.0" y="20.0"/>
              <Xform rotation="45.0"/>
              <StandardPrimitiveRef id="PAD_ROT_RECT"/>
              <PinRef componentRef="U1" pin="1"/>
            </Pad>
            <!-- Tiny pad at (80, -10) in Y-down -->
            <Pad>
              <Location x="80.0" y="10.0"/>
              <StandardPrimitiveRef id="PAD_TINY"/>
              <PinRef componentRef="U1" pin="3"/>
            </Pad>
          </Set>
          <Set net="GND" polarity="POSITIVE">
            <!-- Small pad concentric with large pad at (50, -50) -->
            <Pad>
              <Location x="50.0" y="50.0"/>
              <StandardPrimitiveRef id="PAD_SMALL"/>
              <PinRef componentRef="U1" pin="2"/>
            </Pad>
            <!-- Rounded rect at (15, -60) -->
            <Pad>
              <Location x="15.0" y="60.0"/>
              <StandardPrimitiveRef id="PAD_ROUND"/>
              <PinRef componentRef="U1" pin="4"/>
            </Pad>
          </Set>
          <Set polarity="POSITIVE">
            <!-- Unassigned net oval pad at (80, -60) -->
            <Pad>
              <Location x="80.0" y="60.0"/>
              <StandardPrimitiveRef id="PAD_OVAL"/>
              <PinRef componentRef="U1" pin="5"/>
            </Pad>
          </Set>
        </LayerFeature>
        <LayerFeature layerRef="B.Cu">
          <Set net="VCC" polarity="POSITIVE">
            <!-- Large pad on B.Cu at (50, -50) overlapping U1.2 -->
            <Pad>
              <Location x="50.0" y="50.0"/>
              <StandardPrimitiveRef id="PAD_LARGE"/>
              <PinRef componentRef="U2" pin="1"/>
            </Pad>
          </Set>
          <Set net="GND" polarity="POSITIVE">
            <!-- Small pad on B.Cu at (35, -60) -->
            <Pad>
              <Location x="35.0" y="60.0"/>
              <StandardPrimitiveRef id="PAD_SMALL"/>
              <PinRef componentRef="U2" pin="2"/>
            </Pad>
          </Set>
        </LayerFeature>
      </Step>
    </CadData>
  </Ecad>
</IPC-2581>
"""
    doc = parse_ipc2581_bytes(xml.encode("utf-8"), source_path="hit_board.xml")
    board = upstream_bridge.load_board(doc, force_shim=True)
    hapi = upstream_bridge.get_headless_api()
    copper_ids, layer_names = hapi._detect_copper_layers(board)
    return board, copper_ids, layer_names


def test_board_view_model_is_wx_free():
    """Importing ``fabthermsim.board_view_model`` must succeed with ``wx`` blocked."""
    code = (
        "import sys; sys.modules['wx'] = None; "
        "from fabthermsim.board_view_model import BoardViewModel, BoardViewport, BoardSelectionState; "
        "assert BoardViewModel is not None"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_from_board_synthetic_multilayer_geometry_and_colors():
    """Verify Y-down mm extraction across layers, tracks, arcs, zones, vias, pads, and Eco1."""
    custom_hs = [{"x_mm": 4.0, "y_mm": -36.0, "width_mm": 10.0, "height_mm": 8.0}]
    board, copper_ids, layer_names = _build_synthetic_4l_board(
        heatsink_regions=custom_hs
    )
    vm = BoardViewModel.from_board(
        board,
        copper_ids,
        layer_names,
        heatsink_regions=custom_hs,
    )

    # Board bbox in Y-down: Y-up [0, 40] becomes Y-down [-40, 0]
    bx, by, bw, bh = vm.board_bbox_mm
    assert bx == pytest.approx(0.0, abs=1e-4)
    assert by == pytest.approx(-40.0, abs=1e-4)
    assert bw == pytest.approx(50.0, abs=1e-4)
    assert bh == pytest.approx(40.0, abs=1e-4)

    # Outline & cutout polygon present
    assert vm.board_outline_mm is not None and len(vm.board_outline_mm) >= 5
    assert len(vm.board_outline_holes_mm) == 1

    # 4 copper layers with KiCad colors
    assert [layer.name for layer in vm.layers] == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    f_cu, in1, in2, b_cu = vm.layers
    assert f_cu.color_rgb[0] > f_cu.color_rgb[2]  # F.Cu red-dominant
    assert b_cu.color_rgb[2] > b_cu.color_rgb[0]  # B.Cu blue-dominant
    assert in1.color_rgb != in2.color_rgb
    assert f_cu.color_hex.startswith("#") and len(f_cu.color_hex) == 7

    # F.Cu tracks + sampled arcs + zone with cutout
    assert len(f_cu.tracks) >= 1
    assert any(t[5] == "VIN" and math.isclose(t[4], 0.20, rel_tol=1e-3) for t in f_cu.tracks)
    assert len(f_cu.arcs) >= 2
    assert all(len(a.points_mm) >= 8 for a in f_cu.arcs)
    assert len(f_cu.zones) >= 1
    assert any(z.net_name == "GND" and len(z.holes_mm) >= 1 for z in f_cu.zones)

    # Negative-polarity plane on In1.Cu must generate a zone with anti-pad cutouts
    assert len(in1.zones) >= 1

    # Vias (NPTH mounting hole excluded)
    assert len(vm.vias) >= 3
    assert all(v.drill_mm < 3.0 for v in vm.vias)  # 3.2 mm NPTH excluded
    blind_vias = [v for v in vm.vias if v.layer_indices == (0, 1)]
    buried_vias = [v for v in vm.vias if v.layer_indices == (1, 2)]
    assert len(blind_vias) >= 1
    assert len(buried_vias) >= 1

    # Pads (NPTH excluded, U1.37 present with Y-down coordinates)
    pad_names = {p.name for p in vm.pads}
    assert "U1.37" in pad_names
    assert "U1.1" in pad_names
    assert "U1.10" in pad_names
    u1_37 = vm.find_pad_by_name("U1.37")
    assert u1_37 is not None
    assert u1_37.x_mm == pytest.approx(25.0, abs=1e-4)
    assert u1_37.y_mm == pytest.approx(-20.0, abs=1e-4)
    assert u1_37.net_name == "GND"
    assert u1_37.shape == "chamfered_rect"
    assert len(u1_37.outline_mm) >= 6

    # Components & Nets
    assert any(c.ref == "U1" and c.value == "L9960T" for c in vm.components)
    assert "GND" in vm.nets and "VIN" in vm.nets
    assert vm.net_bounds_mm("VIN") is not None

    # Native Eco1 vs custom heatsink regions
    assert len(vm.native_eco1_rects) == 1
    assert vm.native_eco1_rects[0].width_mm == pytest.approx(20.0, abs=1e-4)
    assert len(vm.heatsink_regions) == 1
    assert vm.heatsink_regions[0] == custom_hs[0]


def test_from_board_real_kicad_cli_export(tmp_path):
    """Verify ``BoardViewModel.from_board`` on real KiCad 10 IPC-2581 exports."""
    boards_dir = os.environ.get("FABTHERMSIM_REAL_BOARDS_DIR")
    if not boards_dir or shutil.which("kicad-cli") is None:
        pytest.skip("Set FABTHERMSIM_REAL_BOARDS_DIR and install kicad-cli to run real KiCad board tests")
    an4867_pcb = Path(boards_dir) / "AN4867_L9960_ThermalTest" / "AN4867_L9960.kicad_pcb"
    esp32_pcb = Path(boards_dir) / "ESP32_RGB" / "ESP32_RGB.kicad_pcb"
    if not an4867_pcb.exists():
        pytest.skip(f"Real KiCad board not found at {an4867_pcb}")

    ipc_xml = tmp_path / "an4867.xml"
    res = subprocess.run(
        ["kicad-cli", "pcb", "export", "ipc2581", "-o", str(ipc_xml), str(an4867_pcb)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr

    hapi = upstream_bridge.get_headless_api()
    board = upstream_bridge.load_board(ipc_xml, force_shim=True)
    copper_ids, layer_names = hapi._detect_copper_layers(board)
    pad_index = hapi._build_pad_index(board, copper_ids)
    board_pads = [desc for desc, _ in pad_index["by_key"].values()]

    vm = BoardViewModel.from_board(board, copper_ids, layer_names, board_pads=board_pads)

    assert len(vm.layers) == 6
    assert [l.name for l in vm.layers] == ["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"]
    assert len(vm.pads) == 37
    assert len(vm.vias) >= 30
    u1_37 = vm.find_pad_by_name("U1.37")
    assert u1_37 is not None
    assert len(vm.native_eco1_rects) >= 1
    assert vm.board_bbox_mm[2] > 10.0 and vm.board_bbox_mm[3] > 10.0

    # Clicking directly on U1.37 center must hit U1.37
    state = BoardSelectionState.from_view_model(vm)
    hit = state.hit_test_pad(vm, u1_37.x_mm, u1_37.y_mm, tolerance_mm=0.05)
    assert hit is not None and hit.pad_key == u1_37.pad_key

    # Also verify ESP32_RGB (2L with traces, arcs, zones, vias, 80+ pads)
    if esp32_pcb.exists():
        esp_xml = tmp_path / "esp32.xml"
        res2 = subprocess.run(
            ["kicad-cli", "pcb", "export", "ipc2581", "-o", str(esp_xml), str(esp32_pcb)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert res2.returncode == 0, res2.stderr
        b2 = upstream_bridge.load_board(esp_xml, force_shim=True)
        c2, ln2 = hapi._detect_copper_layers(b2)
        vm2 = BoardViewModel.from_board(b2, c2, ln2)
        assert len(vm2.layers) == 2
        assert len(vm2.pads) >= 80
        assert sum(len(l.tracks) for l in vm2.layers) > 100


def test_viewport_transforms_fit_zoom_pan_and_zoom_to_rect():
    """Verify round-trip transforms, cursor-anchored zoom, pan, fit, and zoom_to_rect."""
    vp = BoardViewport(canvas_w=1000, canvas_h=800)
    vp.fit_bounds(10.0, -50.0, 100.0, 50.0, padding_frac=0.06)

    # Center of board maps to center of canvas
    cx_px, cy_px = vp.world_to_screen(60.0, -25.0)
    assert cx_px == pytest.approx(500.0, abs=1e-6)
    assert cy_px == pytest.approx(400.0, abs=1e-6)

    # Corners fit strictly within padded canvas
    tl_px, tl_py = vp.world_to_screen(10.0, -50.0)
    br_px, br_py = vp.world_to_screen(110.0, 0.0)
    assert tl_px >= 60.0 - 1e-6 and br_px <= 940.0 + 1e-6
    assert tl_py >= 48.0 - 1e-6 and br_py <= 752.0 + 1e-6

    # Round-trip screen <-> world
    for px, py in ((0.0, 0.0), (237.5, 612.25), (999.0, 799.0)):
        wx, wy = vp.screen_to_world(px, py)
        rx, ry = vp.world_to_screen(wx, wy)
        assert rx == pytest.approx(px, abs=1e-6)
        assert ry == pytest.approx(py, abs=1e-6)

    # Cursor-anchored zoom keeps world point under cursor fixed
    anchor_px, anchor_py = 310.0, 220.0
    w_before = vp.screen_to_world(anchor_px, anchor_py)
    vp.zoom_at(anchor_px, anchor_py, factor=2.5)
    w_after = vp.screen_to_world(anchor_px, anchor_py)
    assert w_after[0] == pytest.approx(w_before[0], abs=1e-9)
    assert w_after[1] == pytest.approx(w_before[1], abs=1e-9)

    # Zoom clamping
    assert vp.zoom_at(anchor_px, anchor_py, factor=1e6, max_scale=200.0) == pytest.approx(200.0)
    assert vp.zoom_at(anchor_px, anchor_py, factor=1e-6, min_scale=1.0) == pytest.approx(1.0)

    # Pan by pixels shifts screen coordinates by exact delta
    p0 = vp.world_to_screen(60.0, -25.0)
    vp.pan_by_px(45.0, -30.0)
    p1 = vp.world_to_screen(60.0, -25.0)
    assert p1[0] - p0[0] == pytest.approx(45.0, abs=1e-6)
    assert p1[1] - p0[1] == pytest.approx(-30.0, abs=1e-6)

    # zoom_to_rect centers target box
    vp.zoom_to_rect(20.0, -30.0, 30.0, -20.0, padding_frac=0.25)
    zc_x, zc_y = vp.world_to_screen(25.0, -25.0)
    assert zc_x == pytest.approx(500.0, abs=1e-6)
    assert zc_y == pytest.approx(400.0, abs=1e-6)
    assert vp.scale_px_per_mm > 10.0


def test_hit_test_rotated_pads_tolerance_overlap_layers_and_net_filter():
    """Verify exact rotated hit-test, zoomed-out tolerance, overlap priority, and filters."""
    board, copper_ids, layer_names = _build_custom_hit_test_board()
    vm = BoardViewModel.from_board(board, copper_ids, layer_names)
    state = BoardSelectionState.from_view_model(vm)

    # 1. Rotated 45 deg rect U1.1 (6x1 mm) at (20, -20)
    # In Y-down with CCW 45 deg rotation, local +x goes along (cos45, -sin45):
    # Tip at local (2.5, 0) -> world (20 + 2.5*0.7071, -20 - 2.5*0.7071) = (21.768, -21.768)
    hit_tip = state.hit_test_pad(vm, 21.75, -21.75, tolerance_mm=0.0)
    assert hit_tip is not None and hit_tip.name == "U1.1"

    # Point inside AABB of U1.1, e.g. (21.5, -18.5) (local (0, 2.12)), MUST MISS
    assert state.hit_test_pad(vm, 21.5, -18.5, tolerance_mm=0.0) is None

    # 2. Rounded rect U1.4 at (15, -60) (4x2 mm, r=0.5): corner at (16.95, -60.95) misses
    assert state.hit_test_pad(vm, 16.95, -60.95, tolerance_mm=0.0) is None
    assert state.hit_test_pad(vm, 16.5, -60.5, tolerance_mm=0.0).name == "U1.4"

    # 3. Oval U1.5 at (80, -60) (4x1.2 mm): inside tip hits, outside semicircle misses
    assert state.hit_test_pad(vm, 81.8, -60.0, tolerance_mm=0.0).name == "U1.5"
    assert state.hit_test_pad(vm, 81.9, -60.5, tolerance_mm=0.0) is None

    # 4. Small-pad zoomed-out screen tolerance on tiny pad U1.3 (0.4 mm diameter at (80, -10))
    vp_far = BoardViewport(canvas_w=800, canvas_h=600, scale_px_per_mm=2.0)  # 6 px = 3.0 mm
    assert state.hit_test_pad(vm, 81.5, -10.0, tolerance_mm=0.05) is None
    hit_zoomed_out = state.hit_test_pad(
        vm, 81.5, -10.0, tolerance_mm=0.05, viewport=vp_far, min_screen_px=6.0
    )
    assert hit_zoomed_out is not None and hit_zoomed_out.name == "U1.3"

    # 5. Overlapping pads at (50, -50): small U1.2 (F.Cu) vs large U2.1 (B.Cu)
    hit_overlap = state.hit_test_pad(vm, 50.0, -50.0, tolerance_mm=0.0)
    assert hit_overlap is not None and hit_overlap.name == "U1.2"

    # Hide F.Cu (index 0) -> clicking (50, -50) hits U2.1 on B.Cu
    state.visible_layers.discard(0)
    hit_bcu = state.hit_test_pad(vm, 50.0, -50.0, tolerance_mm=0.0)
    assert hit_bcu is not None and hit_bcu.name == "U2.1"

    # Hide B.Cu as well -> nothing hits
    state.visible_layers.discard(1)
    assert state.hit_test_pad(vm, 50.0, -50.0, tolerance_mm=0.5) is None

    # Restore layers and test net_filter
    state.visible_layers = {0, 1}
    state.net_filter = "VCC"
    # At (50, -50), U1.2 is GND so it is filtered out and U2.1 (VCC) is hit
    hit_net = state.hit_test_pad(vm, 50.0, -50.0, tolerance_mm=0.0)
    assert hit_net is not None and hit_net.name == "U2.1"

    # Filter "(no net)" hits U1.5 and excludes VCC/GND pads
    state.net_filter = "(no net)"
    assert state.hit_test_pad(vm, 80.0, -60.0, tolerance_mm=0.0).name == "U1.5"
    assert state.hit_test_pad(vm, 20.0, -20.0, tolerance_mm=0.5) is None


def test_box_select_toggle_filter_and_upstream_headless_compatibility():
    """Verify box selection, toggle/additive selection, filter_pads, and upstream lookup."""
    board, copper_ids, layer_names = _build_custom_hit_test_board()
    vm = BoardViewModel.from_board(board, copper_ids, layer_names)
    state = BoardSelectionState.from_view_model(vm)

    # Box spanning [14, 23] x [-23, -17] hits U1.1 (rotated at (20, -20))
    hits = state.box_select_pads(vm, 23.0, -17.0, 14.0, -23.0)
    assert [p.name for p in hits] == ["U1.1"]
    assert state.selected_pad_keys == [hits[0].pad_key]

    # Empty box over empty corner of rotated U1.1 AABB: [21.5, 22.5] x [-18.8, -17.8]
    miss_hits = state.box_select_pads(vm, 21.5, -18.8, 22.5, -17.8)
    assert miss_hits == []
    assert state.selected_pad_keys == []

    # Toggle and additive selection preserve insertion order
    u1_1 = vm.find_pad_by_name("U1.1")
    u1_2 = vm.find_pad_by_name("U1.2")
    u1_3 = vm.find_pad_by_name("U1.3")
    state.toggle_pad(u1_1.pad_key, additive=False)
    state.toggle_pad(u1_3.pad_key, additive=True)
    state.toggle_pad(u1_2.pad_key, additive=True)
    assert [p.name for p in state.get_selected_pads(vm)] == ["U1.1", "U1.3", "U1.2"]

    # Additive toggle on existing key removes it
    state.toggle_pad(u1_3.pad_key, additive=True)
    assert [p.name for p in state.get_selected_pads(vm)] == ["U1.1", "U1.2"]

    # Non-additive click replaces selection
    state.toggle_pad(u1_3.pad_key, additive=False)
    assert [p.name for p in state.get_selected_pads(vm)] == ["U1.3"]

    # Filter pads by net & search
    state.net_filter = "GND"
    state.search_text = "u1.4"
    filtered = state.filter_pads(vm)
    assert [p.name for p in filtered] == ["U1.4"]

    # Verify descriptor compatibility with upstream headless_api._lookup_pad
    state.set_selected_pads([u1_1.pad_key, u1_2.pad_key])
    descs = state.get_selected_descriptors(vm)
    assert len(descs) == 2
    for d in descs:
        for req_key in ("pad_key", "name", "ref", "pad", "net_name", "net_code", "layer"):
            assert req_key in d

    hapi = upstream_bridge.get_headless_api()
    pad_index = hapi._build_pad_index(board, copper_ids)
    for d in descs:
        match, hint = hapi._lookup_pad(pad_index, d)
        assert match is not None, hint
        assert match[0]["pad_key"] == d["pad_key"]


def test_descriptor_compatibility_with_upstream_settings_dialog_and_plugin(monkeypatch):
    """Verify ``PadHitItem.descriptor`` works directly with ``SettingsDialog`` and ``ThermalPlugin``."""
    # Lightweight local wx stub so upstream gui_dialogs / thermal_plugin can load in .venv
    class _StubFont:
        def SetWeight(self, w):
            self._w = w

        def GetWeight(self):
            return getattr(self, "_w", 0)

        def SetPointSize(self, s):
            self._s = s

        def GetPointSize(self):
            return getattr(self, "_s", 10)

        def Bold(self):
            return self

    class _StubWindow:
        def __init__(self, parent=None, *args, **kwargs):
            self._parent = parent
            self._children = []

        def SetSizer(self, sizer):
            pass

        def Layout(self):
            pass

        def Fit(self):
            pass

        def Center(self):
            pass

        def SetSize(self, size):
            pass

        def SetMinSize(self, size):
            pass

        def GetFont(self):
            return _StubFont()

        def SetFont(self, font):
            pass

        def SetToolTip(self, tip):
            pass

        def Bind(self, *args, **kwargs):
            pass

        def Enable(self, enable=True):
            pass

        def GetPane(self):
            return self

        def Expand(self):
            pass

        def Collapse(self, collapse=True):
            pass

        def Show(self, show=True):
            self._shown = bool(show)
            return True

        def IsShown(self):
            return getattr(self, "_shown", True)

        def Destroy(self):
            pass

        def SetForegroundColour(self, c):
            pass

        def SetBackgroundColour(self, c):
            pass

    class _StubSpin(_StubWindow):
        def __init__(self, parent=None, value=0, initial=None, *args, **kwargs):
            super().__init__(parent)
            try:
                self._val = float(initial if initial is not None else value)
            except (TypeError, ValueError):
                self._val = 0.0

        def GetValue(self):
            return self._val

        def SetValue(self, val):
            self._val = val

        def SetDigits(self, digits):
            pass

        def SetRange(self, lo, hi):
            pass

        def SetIncrement(self, inc):
            pass

    class _StubTextCtrl(_StubWindow):
        def __init__(self, parent=None, value="", *args, **kwargs):
            super().__init__(parent)
            self._val = str(value)

        def GetValue(self):
            return self._val

        def SetValue(self, val):
            self._val = str(val)

    class _StubChoice(_StubWindow):
        def __init__(self, parent=None, choices=(), *args, **kwargs):
            super().__init__(parent)
            self._choices = list(choices or ())
            self._sel = 0 if self._choices else -1

        def SetSelection(self, idx):
            self._sel = int(idx)

        def GetSelection(self):
            return self._sel

        def GetStringSelection(self):
            return self._choices[self._sel] if 0 <= self._sel < len(self._choices) else ""

    class _StubCheckBox(_StubWindow):
        def __init__(self, parent=None, label="", *args, **kwargs):
            super().__init__(parent)
            self._val = False

        def SetValue(self, val):
            self._val = bool(val)

        def GetValue(self):
            return self._val

    class _StubListCtrl(_StubWindow):
        def __init__(self, parent=None, *args, **kwargs):
            super().__init__(parent)
            self._rows = []
            self._sel = set()

        def InsertColumn(self, *args, **kwargs):
            pass

        def DeleteAllItems(self):
            self._rows.clear()
            self._sel.clear()

        def InsertItem(self, idx, text):
            self._rows.insert(idx, [str(text)])

        def SetItem(self, idx, col, text):
            while len(self._rows[idx]) <= col:
                self._rows[idx].append("")
            self._rows[idx][col] = str(text)

        def Select(self, idx, on=True):
            if on:
                self._sel.add(idx)
            else:
                self._sel.discard(idx)

        def GetFirstSelected(self):
            return min(self._sel) if self._sel else -1

        def GetNextItem(self, idx, *args):
            nxt = [i for i in sorted(self._sel) if i > idx]
            return nxt[0] if nxt else -1

    class _StubSizer:
        def __init__(self, *args, **kwargs):
            pass

        def Add(self, *args, **kwargs):
            pass

        def AddStretchSpacer(self, *args, **kwargs):
            pass

        def ShowItems(self, show=True):
            pass

        def Layout(self):
            pass

        def AddGrowableCol(self, *args, **kwargs):
            pass

        def AddGrowableRow(self, *args, **kwargs):
            pass

        def GetStaticBox(self):
            return _StubWindow()

    fake_wx = SimpleNamespace(
        ID_OK=1,
        ID_CANCEL=2,
        ID_ANY=-1,
        VERTICAL=1,
        HORIZONTAL=0,
        ALL=1,
        EXPAND=2,
        RIGHT=4,
        LEFT=8,
        TOP=16,
        BOTTOM=32,
        ALIGN_CENTER_VERTICAL=64,
        ALIGN_RIGHT=128,
        TE_MULTILINE=1,
        TE_READONLY=2,
        TE_DONTWRAP=4,
        LC_REPORT=8,
        LIST_NEXT_ALL=0,
        LIST_STATE_SELECTED=1,
        DEFAULT_DIALOG_STYLE=0,
        RESIZE_BORDER=0,
        SP_ARROW_KEYS=0,
        SP_WRAP=0,
        LI_HORIZONTAL=0,
        FONTWEIGHT_BOLD=92,
        EVT_BUTTON=10,
        EVT_CHECKBOX=11,
        EVT_CHOICE=12,
        EVT_CLOSE=13,
        EVT_LIST_ITEM_SELECTED=14,
        EVT_LIST_ITEM_ACTIVATED=15,
        EVT_MENU=16,
        EVT_COLLAPSIBLEPANE_CHANGED=17,
        EVT_SPINCTRL=18,
        EVT_SPINCTRLDOUBLE=19,
        EVT_TEXT=20,
        EVT_TIMER=21,
        Dialog=_StubWindow,
        Window=_StubWindow,
        Panel=_StubWindow,
        Notebook=type("_StubNB", (_StubWindow,), {"AddPage": lambda self, *a, **k: None}),
        CollapsiblePane=_StubWindow,
        BoxSizer=_StubSizer,
        StaticBoxSizer=_StubSizer,
        GridBagSizer=_StubSizer,
        FlexGridSizer=type("_StubFG", (_StubSizer,), {"AddGrowableCol": lambda self, *a: None}),
        StaticText=type("_StubST", (_StubWindow,), {"SetLabel": lambda self, *a: None, "Wrap": lambda self, *a: None}),
        StaticLine=_StubWindow,
        Button=type("_StubBtn", (_StubWindow,), {"SetDefault": lambda self: None, "SetLabel": lambda self, *a: None}),
        TextCtrl=_StubTextCtrl,
        Choice=_StubChoice,
        CheckBox=_StubCheckBox,
        SpinCtrl=_StubSpin,
        SpinCtrlDouble=_StubSpin,
        ListCtrl=_StubListCtrl,
        Gauge=type("_StubG", (_StubWindow,), {"SetValue": lambda self, *a: None}),
        Timer=type(
            "_StubTimer",
            (),
            {
                "__init__": lambda self, *a, **k: None,
                "Start": lambda self, *a, **k: True,
                "StartOnce": lambda self, *a, **k: True,
                "Stop": lambda self: None,
                "IsRunning": lambda self: False,
            },
        ),
        StandardPaths=SimpleNamespace(
            Get=lambda: SimpleNamespace(GetUserConfigDir=lambda: "/tmp/fabthermsim_wx_cfg")
        ),
        CallAfter=lambda fn, *a, **k: fn(*a, **k),
        MessageBox=lambda *a, **k: None,
        adv=SimpleNamespace(HyperlinkCtrl=_StubWindow),
    )

    monkeypatch.setitem(sys.modules, "wx", fake_wx)
    monkeypatch.setitem(sys.modules, "wx.adv", fake_wx.adv)
    # Force clean re-import if previously cached without stub
    for key in list(sys.modules):
        if key.endswith("gui_dialogs") or key.endswith("thermal_plugin"):
            sys.modules.pop(key, None)

    board, copper_ids, layer_names = _build_custom_hit_test_board()
    plugin_mod = upstream_bridge.get_thermal_plugin()
    gui_dialogs = upstream_bridge.get_gui_dialogs()

    plugin = plugin_mod.ThermalPlugin()
    board_pads = plugin._collect_board_pad_descriptors(board)

    vm = BoardViewModel.from_board(
        board, copper_ids, layer_names, board_pads=board_pads
    )
    state = BoardSelectionState.from_view_model(vm)
    u1_1 = vm.find_pad_by_name("U1.1")
    u1_3 = vm.find_pad_by_name("U1.3")
    state.set_selected_pads([u1_1.pad_key, u1_3.pad_key])
    descs = state.get_selected_descriptors(vm)

    # 1. PadPickerDialog normalizes descriptors cleanly
    picker = gui_dialogs.PadPickerDialog(None, [p.descriptor for p in vm.pads], initial_net="VCC")
    assert picker.get_selected_net() == "VCC"
    assert {p["pad_key"] for p in picker.filtered_pads} == {
        u1_1.pad_key,
        u1_3.pad_key,
        vm.find_pad_by_name("U2.1").pad_key,
    }

    # 2. SettingsDialog accepts selected descriptors as initial_power_pads and board_pads
    dlg = gui_dialogs.SettingsDialog(
        None,
        selected_count=len(descs),
        suggested_res=0.5,
        layer_names=layer_names,
        pad_names=[d["name"] for d in descs],
        initial_power_pads=descs,
        board_pads=[p.descriptor for p in vm.pads],
        defer_initial_preflight=True,
    )
    assert [p["pad_key"] for p in dlg.power_pads] == [u1_1.pad_key, u1_3.pad_key]

    # 3. ThermalPlugin resolves power pads and current flows back to live PAD objects
    entries, missing = plugin._resolve_power_pad_entries(
        board, {"power_pads": dlg.power_pads, "power_str": "1.5"}
    )
    assert not missing
    assert len(entries) == 2

    flows = gui_dialogs.prepare_current_flows(
        [
            {
                "name": "VCC Flow",
                "from_pads": [u1_1.descriptor],
                "to_pads": [u1_3.descriptor],
                "from_sharing": "equipotential",
                "to_sharing": "equipotential",
                "total_current_a": 2.0,
            }
        ]
    )
    flow_objs = plugin._resolve_current_pad_objects(
        board, {"current_enabled": True, "current_flows": flows}
    )
    assert len(flow_objs) == 2


def test_heatsink_drag_rect_normalization_and_hit_testing():
    """Verify ``normalize_drag_rect`` and ``BoardSelectionState.hit_test_heatsink``."""
    rect = normalize_drag_rect(30.0, -10.0, 12.0, -25.0)
    assert rect == {
        "x_mm": pytest.approx(12.0),
        "y_mm": pytest.approx(-25.0),
        "width_mm": pytest.approx(18.0),
        "height_mm": pytest.approx(15.0),
    }

    assert normalize_drag_rect(10.0, 10.0, 10.1, 10.1, min_size_mm=0.2) is None
    assert normalize_drag_rect(0.0, 0.0, 5.0, 0.05, min_size_mm=0.2) is None

    board, copper_ids, layer_names = _build_custom_hit_test_board()
    regions = [
        {"x_mm": 10.0, "y_mm": -70.0, "width_mm": 40.0, "height_mm": 40.0},
        {"x_mm": 20.0, "y_mm": -60.0, "width_mm": 10.0, "height_mm": 10.0},
    ]
    vm = BoardViewModel.from_board(
        board, copper_ids, layer_names, heatsink_regions=regions
    )
    state = BoardSelectionState.from_view_model(vm)

    assert state.hit_test_heatsink(vm, 25.0, -55.0) == 1
    assert state.hit_test_heatsink(vm, 12.0, -68.0) == 0
    assert state.hit_test_heatsink(vm, 90.0, -5.0) is None

    vm.update_heatsink_regions([{"x_mm": 5.0, "y_mm": -20.0, "width_mm": 10.0, "height_mm": 10.0}])
    assert state.hit_test_heatsink(vm, 10.0, -15.0) == 0
    assert state.hit_test_heatsink(vm, 25.0, -55.0) is None


def test_default_layer_color_conventions():
    """Verify KiCad default layer color conventions across 2L and 6L boards."""
    f_rgb, f_hex = default_layer_color(0, pcbnew_shim.F_Cu, "F.Cu", 6)
    b_rgb, b_hex = default_layer_color(5, pcbnew_shim.B_Cu, "B.Cu", 6)
    in_colors = [
        default_layer_color(i, i, f"In{i}.Cu", 6)[0]
        for i in range(1, 5)
    ]
    assert f_rgb[0] > 150 and f_hex.startswith("#")
    assert b_rgb[2] > 150 and b_hex.startswith("#")
    assert len(set(in_colors)) == 4


def _brute_force_hit_test(
    state: BoardSelectionState,
    vm: BoardViewModel,
    x_mm: float,
    y_mm: float,
    tolerance_mm: float = 0.25,
    viewport: BoardViewport | None = None,
    min_screen_px: float = 6.0,
):
    """Reference O(N) linear scan matching original hit_test_pad ranking."""
    eff_tol = max(0.0, float(tolerance_mm))
    if viewport is not None and viewport.scale_px_per_mm > 0.0 and min_screen_px > 0.0:
        eff_tol = max(eff_tol, float(min_screen_px) / viewport.scale_px_per_mm)
    best_key = None
    best_pad = None
    for pad in vm.pads:
        if not state._matches_net_filter(pad):
            continue
        vis_layers = state._pad_visible_layer_indices(pad)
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


def test_spatial_grid_hit_test_matches_brute_force_and_is_fast():
    """Verify spatial hash grid matches brute-force scan across rotated/large/zoomed-out pads."""
    import random
    import time

    board, copper_ids, layer_names = _build_custom_hit_test_board()
    vm = BoardViewModel.from_board(board, copper_ids, layer_names)
    state = BoardSelectionState.from_view_model(vm)

    rng = random.Random(42)
    vp_far = BoardViewport(canvas_w=800, canvas_h=600, scale_px_per_mm=1.5)
    for _ in range(120):
        qx = rng.uniform(0.0, 100.0)
        qy = rng.uniform(-80.0, 0.0)
        for vp in (None, vp_far):
            got = state.hit_test_pad(vm, qx, qy, tolerance_mm=0.25, viewport=vp)
            exp = _brute_force_hit_test(state, vm, qx, qy, tolerance_mm=0.25, viewport=vp)
            assert (got.pad_key if got else None) == (exp.pad_key if exp else None)

    # Dense synthetic 1,000-pad board including rotated and large pads
    dense_pads = []
    for i in range(1000):
        px = 5.0 + (i % 40) * 2.5
        py = -5.0 - (i // 40) * 3.0
        w = 8.0 if i == 500 else 1.1
        h = 6.0 if i == 500 else 0.8
        rot = 35.0 if (i % 7 == 0) else 0.0
        hw, hh = 0.5 * w, 0.5 * h
        rad = math.radians(rot)
        ca, sa = math.cos(rad), math.sin(rad)
        corners = tuple(
            (px + ca * lx + sa * ly, py - sa * lx + ca * ly)
            for lx, ly in ((-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh))
        )
        dense_pads.append(
            PadHitItem(
                pad_key=f"U{i // 10}:{(i % 10) + 1}:1:{i}",
                name=f"U{i // 10}.{(i % 10) + 1}",
                ref=f"U{i // 10}",
                pad_number=str((i % 10) + 1),
                net_name="GND" if i % 4 == 0 else f"N{i % 25}",
                net_code=i % 25,
                layer_indices=(0,),
                layer_names=("F.Cu",),
                primary_layer_idx=0,
                x_mm=px,
                y_mm=py,
                width_mm=w,
                height_mm=h,
                rotation_deg=rot,
                shape="rect",
                is_pth=False,
                bbox_mm=_bbox_from_points(corners),
                outline_mm=corners,
                descriptor={"pad_key": f"U{i // 10}:{(i % 10) + 1}:1:{i}", "name": f"U{i}"},
                area_mm2=w * h,
            )
        )
    dense_vm = BoardViewModel(
        board_bbox_mm=(0.0, -90.0, 110.0, 90.0),
        layers=[LayerRenderData(0, 0, "F.Cu", (200, 52, 52), "#C83434")],
        vias=[],
        pads=dense_pads,
        components=[],
        native_eco1_rects=[],
        heatsink_regions=[],
        nets=["GND"],
    )
    dense_state = BoardSelectionState.from_view_model(dense_vm)

    # Parity check on 100 sample points (on-pad + off-pad + large pad + rotated pads)
    for idx in range(0, 1000, 10):
        p = dense_pads[idx]
        for dx, dy in ((0.0, 0.0), (0.6, 0.4), (3.1, -2.2)):
            got = dense_state.hit_test_pad(dense_vm, p.x_mm + dx, p.y_mm + dy, tolerance_mm=0.25)
            exp = _brute_force_hit_test(dense_state, dense_vm, p.x_mm + dx, p.y_mm + dy, tolerance_mm=0.25)
            assert (got.pad_key if got else None) == (exp.pad_key if exp else None)

    # Micro-benchmark: spatial hit_test_pad average < 1 ms on 1,000 pads
    vp_dense = BoardViewport(canvas_w=900, canvas_h=700, scale_px_per_mm=10.0)
    t0 = time.perf_counter()
    for idx in range(0, 1000, 5):
        p = dense_pads[idx]
        hit = dense_state.hit_test_pad(dense_vm, p.x_mm, p.y_mm, viewport=vp_dense)
        assert hit is not None
    avg_ms = ((time.perf_counter() - t0) * 1000.0) / 200.0
    assert avg_ms < 1.0, f"Expected spatial hit_test_pad < 1 ms, got {avg_ms:.3f} ms"


def test_polygon_decimation_and_precomputed_bboxes():
    """Verify screen-space decimation and precomputed primitive bounding boxes."""
    import time

    # 2,000-vertex circle of radius 20 mm -> zoomed out at 2 px/mm (radius = 40 px, circumference ~ 251 px)
    circle_mm = tuple(
        (50.0 + 20.0 * math.cos(2.0 * math.pi * i / 2000), -30.0 + 20.0 * math.sin(2.0 * math.pi * i / 2000))
        for i in range(2000)
    )
    vp = BoardViewport(center_x_mm=50.0, center_y_mm=-30.0, scale_px_per_mm=2.0, canvas_w=800, canvas_h=600)

    t0 = time.perf_counter()
    dec = vp.project_poly_decimated(circle_mm, min_dist_px=1.5, closed=True)
    dt_ms = (time.perf_counter() - t0) * 1000.0
    assert 80 <= len(dec) <= 220
    assert dt_ms < 10.0

    # Verify standalone decimate_screen_points matches project_and_decimate_points
    raw_px = [vp.world_to_screen(x, y) for x, y in circle_mm]
    dec2 = decimate_screen_points(raw_px, min_dist_px=1.5, closed=True)
    assert len(dec) == len(dec2)
    for (ax, ay), (bx, by) in zip(dec, dec2):
        assert ax == pytest.approx(bx, abs=1e-9)
        assert ay == pytest.approx(by, abs=1e-9)

    # Tiny polygon (< 1.5 px across) must not collapse below 3 vertices
    tiny = [(10.0, 10.0), (10.1, 10.0), (10.2, 10.1), (10.2, 10.2), (10.1, 10.2), (10.0, 10.1), (10.0, 10.05)]
    dec_tiny = decimate_screen_points(tiny, min_dist_px=1.5, closed=True)
    assert len(dec_tiny) >= 3

    # Open polyline preserves exact start and end points
    arc_px = [(0.0, 0.0), (0.3, 0.1), (0.6, 0.2), (5.0, 0.0), (5.2, 0.1), (10.0, 0.0)]
    dec_open = decimate_screen_points(arc_px, min_dist_px=1.5, closed=False)
    assert dec_open[0] == (0.0, 0.0)
    assert dec_open[-1] == (10.0, 0.0)
    assert len(dec_open) < len(arc_px)

    # Precomputed bbox_mm on LayerRenderData.track_bboxes, ViaRenderItem, Eco1RegionItem
    layer = LayerRenderData(
        0, 0, "F.Cu", (200, 52, 52), "#C83434",
        tracks=[(1.0, 2.0, 5.0, 6.0, 0.4, "VCC")],
        zones=[ZoneRenderItem(outer_mm=circle_mm, net_name="GND")],
    )
    assert len(layer.track_bboxes) == 1
    assert layer.track_bboxes[0] == pytest.approx((0.8, 1.8, 5.2, 6.2))
    assert layer.zones[0].bbox_mm[0] == pytest.approx(30.0, abs=1e-3)

    via = ViaRenderItem(x_mm=10.0, y_mm=-5.0, outer_d_mm=0.8, drill_mm=0.4, layer_indices=(0, 1), net_name="GND")
    assert via.bbox_mm == pytest.approx((9.6, -5.4, 10.4, -4.6))

    eco = Eco1RegionItem(x_mm=2.0, y_mm=-10.0, width_mm=8.0, height_mm=4.0)
    assert eco.bbox_mm == pytest.approx((2.0, -10.0, 10.0, -6.0))


def test_heatsink_polygon_draft_helpers_and_exact_hit_testing():
    """Verify polygon heatsink mode, draft helpers, normalization, and exact point-in-polygon hit-test."""
    from fabthermsim.board_view_model import (
        VALID_INTERACTION_MODES,
        heatsink_region_bbox_mm,
        heatsink_region_outline_mm,
    )

    assert "draw_heatsink_poly" in VALID_INTERACTION_MODES

    board, copper_ids, layer_names = _build_custom_hit_test_board()
    vm = BoardViewModel.from_board(board, copper_ids, layer_names)
    state = BoardSelectionState.from_view_model(vm)
    vp = BoardViewport(center_x_mm=20.0, center_y_mm=-20.0, scale_px_per_mm=10.0, canvas_w=800, canvas_h=600)

    state.set_mode("draw_heatsink_poly")
    assert state.mode == "draw_heatsink_poly"

    # Cannot finish or snap with < 3 points
    state.add_heatsink_poly_point(10.0, -30.0)
    state.add_heatsink_poly_point(30.0, -30.0)
    assert state.is_near_heatsink_poly_start(10.1, -30.1, viewport=vp, snap_px=10.0) is False
    assert state.finish_heatsink_poly() is None
    assert state.heatsink_poly_draft == []

    # Build an L-shaped polygon covering 3 quadrants of [10, 30] x [-30, -10]
    # Empty 4th quadrant is [20, 30] x [-20, -10]
    l_pts = [
        (10.0, -30.0),
        (30.0, -30.0),
        (30.0, -20.0),
        (20.0, -20.0),
        (20.0, -10.0),
        (10.0, -10.0),
    ]
    for pt in l_pts:
        state.add_heatsink_poly_point(*pt)
    state.add_heatsink_poly_point(99.0, -99.0)
    assert state.undo_heatsink_poly_point() == (99.0, -99.0)
    assert len(state.heatsink_poly_draft) == 6

    # Snap check near start point (10, -30) at 10 px/mm (10 px = 1.0 mm)
    assert state.is_near_heatsink_poly_start(10.5, -29.5, viewport=vp, snap_px=10.0) is True
    assert state.is_near_heatsink_poly_start(15.0, -25.0, viewport=vp, snap_px=10.0) is False
    assert state.is_near_heatsink_poly_start(10.5, -29.5, viewport=None, snap_px=10.0) is True

    poly_region = state.finish_heatsink_poly(min_area_mm2=0.05)
    assert poly_region is not None
    assert poly_region["kind"] == "polygon"
    assert len(poly_region["points_mm"]) == 6
    assert state.heatsink_poly_draft == []

    # Switching away from draw_heatsink_poly clears draft
    state.add_heatsink_poly_point(1.0, -1.0)
    state.set_mode("select_pads")
    assert state.heatsink_poly_draft == []

    # Collinear draft yields None and clears draft
    state.set_mode("draw_heatsink_poly")
    state.add_heatsink_poly_point(0.0, 0.0)
    state.add_heatsink_poly_point(5.0, 0.0)
    state.add_heatsink_poly_point(10.0, 0.0)
    assert state.finish_heatsink_poly() is None
    assert state.heatsink_poly_draft == []

    # Bbox and outline helpers
    assert heatsink_region_bbox_mm(poly_region) == pytest.approx((10.0, -30.0, 30.0, -10.0))
    assert len(heatsink_region_outline_mm(poly_region)) == 6
    rect_region = {"x_mm": 12.0, "y_mm": -28.0, "width_mm": 4.0, "height_mm": 4.0}
    assert heatsink_region_bbox_mm(rect_region) == pytest.approx((12.0, -28.0, 16.0, -24.0))
    assert len(heatsink_region_outline_mm(rect_region)) == 4

    # Mixed update_heatsink_regions + exact point-in-polygon hit-testing
    vm.update_heatsink_regions([poly_region, rect_region])
    assert len(vm.heatsink_regions) == 2

    # Inside covered L arms (top-left, top-right, bottom-left) -> hits polygon (idx 0)
    assert state.hit_test_heatsink(vm, 18.0, -25.0) == 0
    assert state.hit_test_heatsink(vm, 25.0, -25.0) == 0
    assert state.hit_test_heatsink(vm, 15.0, -15.0) == 0
    # Inside smaller overlapping rect -> prefers smaller area (idx 1)
    assert state.hit_test_heatsink(vm, 14.0, -26.0) == 1
    # Inside the empty 4th quadrant of the L's bounding box -> MUST NOT hit!
    assert state.hit_test_heatsink(vm, 25.0, -15.0) is None


def test_board_view_model_heatsink_side_and_update():
    """Verify BoardViewModel.heatsink_side populates from board and updates cleanly."""
    board, copper_ids, layer_names = _build_custom_hit_test_board()
    vm_default = BoardViewModel.from_board(board, copper_ids, layer_names)
    assert vm_default.heatsink_side == "bottom"

    board.heatsink_side = "top"
    vm_top = BoardViewModel.from_board(board, copper_ids, layer_names)
    assert vm_top.heatsink_side == "top"

    v0 = vm_default.heatsink_version
    assert vm_default.update_heatsink_side("TOP") == "top"
    assert vm_default.heatsink_side == "top"
    assert vm_default.heatsink_version == v0 + 1

    # No-op update does not fail
    assert vm_default.update_heatsink_side("top") == "top"
    assert vm_default.update_heatsink_side("bottom") == "bottom"
    assert vm_default.heatsink_side == "bottom"

    with pytest.raises(ValueError):
        vm_default.update_heatsink_side("invalid")

