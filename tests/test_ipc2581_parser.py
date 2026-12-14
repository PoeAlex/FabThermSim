"""Comprehensive unit and integration tests for ``fabthermsim.ipc2581``."""

from __future__ import annotations

import gzip
import math
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from fabthermsim.ipc2581 import (
    BoundingBox,
    Point2D,
    parse_ipc2581,
    parse_ipc2581_bytes,
    resolve_layer_span,
    unit_scale_to_mm,
)
from fixtures.ipc2581_samples import (
    MULTI_UNIT_REV_B_XML,
    REV_A_EDGE_CUTS_MISSING_THICKNESS_XML,
    REV_C_MULTILAYER_XML,
)


def test_unit_scale_to_mm_case_insensitive():
    """Verify unit conversion multipliers across supported IPC-2581 unit strings."""
    assert unit_scale_to_mm("MILLIMETER") == pytest.approx(1.0)
    assert unit_scale_to_mm("mm") == pytest.approx(1.0)
    assert unit_scale_to_mm("Inch") == pytest.approx(25.4)
    assert unit_scale_to_mm("micron") == pytest.approx(0.001)
    assert unit_scale_to_mm("UM") == pytest.approx(0.001)
    assert unit_scale_to_mm("mil") == pytest.approx(0.0254)
    with pytest.raises(ValueError):
        unit_scale_to_mm("PARSEC")


def test_rev_c_multilayer_stackup_and_outline():
    """Verify out-of-order StackupLayer sorting, mask subtraction, and Profile cutouts."""
    doc = parse_ipc2581_bytes(REV_C_MULTILAYER_XML.encode("utf-8"), source_path="rev_c.xml")

    assert doc.revision == "C"
    assert doc.units_original == "MILLIMETER"
    assert doc.step_name == "TEST_4L_BOARD"
    assert doc.copper_layer_names() == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]

    assert [c.thickness_mm for c in doc.stackup.copper_layers] == pytest.approx(
        [0.070, 0.035, 0.035, 0.035]
    )
    assert [c.side for c in doc.stackup.copper_layers] == ["TOP", "INTERNAL", "INTERNAL", "BOTTOM"]
    assert [c.polarity for c in doc.stackup.copper_layers] == ["POSITIVE", "NEGATIVE", "POSITIVE", "POSITIVE"]
    assert list(doc.stackup.dielectric_gaps_mm) == pytest.approx([0.200, 1.060, 0.165])
    assert doc.stackup.overall_thickness_mm == pytest.approx(1.620)
    assert doc.stackup.board_thickness_mm == pytest.approx(1.600)
    assert doc.stackup.thickness_fallback_used is False

    # Profile with PolyStepCurve rounded corner and 1 cutout
    assert doc.board_outline is not None
    assert len(doc.board_outline.cutouts) == 1
    assert len(doc.board_outline.points) > 5
    assert doc.board_bbox == pytest.approx(BoundingBox(0.0, 0.0, 50.0, 40.0))


def test_rev_c_components_pads_and_all_primitives():
    """Verify BOM merge, Package/Pin fallback, mask filtering, and all standard/user primitives."""
    doc = parse_ipc2581_bytes(REV_C_MULTILAYER_XML.encode("utf-8"))

    # Component + BOM value merge
    assert "U1" in doc.components
    assert doc.components["U1"].value == "L9960T"
    assert doc.components["U1"].rotation_deg == pytest.approx(90.0)
    assert doc.components["J1"].mount_type == "THMT"

    # Mask layer pads must be filtered out; U1.37 appears only once on F.Cu
    u1_37 = doc.find_pad("U1.37")
    assert len(u1_37) == 1
    p37 = u1_37[0]
    assert p37.net_name == "GND"  # propagated from LogicalNet
    assert p37.shape == "RECT_CHAMFER"
    assert p37.width_mm == pytest.approx(2.0)
    assert p37.height_mm == pytest.approx(1.0)
    assert p37.rotation_deg == pytest.approx(30.0)
    assert p37.chamfer_ratio == pytest.approx(0.25)
    assert p37.chamfer_positions == (1 | 8)  # upperLeft + lowerRight

    # U1.1 omitted <Location>, resolved via Component (25, 20, rot=90) + Package Pin (-2, 0) -> (25, 18)
    u1_1 = doc.find_pad("U1.1")[0]
    assert u1_1.x_mm == pytest.approx(25.0)
    assert u1_1.y_mm == pytest.approx(18.0)
    assert u1_1.rotation_deg == pytest.approx(90.0)
    assert u1_1.usage == "TOEPRINT"

    # RectRound
    p2 = doc.find_pad("U1.2")[0]
    assert p2.shape == "RECT_ROUND"
    assert p2.corner_radius_mm == pytest.approx(0.2)
    assert p2.rotation_deg == pytest.approx(45.0)

    # Oval
    p3 = doc.find_pad("U1.3")[0]
    assert p3.shape == "OVAL"
    assert p3.width_mm == pytest.approx(1.8)
    assert p3.height_mm == pytest.approx(0.9)

    # RectCorner off-center shift: (-0.5..1.5, -0.25..0.75) -> center offset (+0.5, +0.25)
    p4 = doc.find_pad("U1.4")[0]
    assert p4.shape == "RECT_CORNER"
    assert p4.x_mm == pytest.approx(34.5)
    assert p4.y_mm == pytest.approx(20.25)
    assert p4.width_mm == pytest.approx(2.0)
    assert p4.height_mm == pytest.approx(1.0)

    # Donut, Diamond, Octagon, Thermal, Butterfly, UserSpecial Polygon
    assert doc.find_pad("U1.5")[0].shape == "DONUT"
    assert doc.find_pad("U1.5")[0].custom_polygon is not None
    assert len(doc.find_pad("U1.5")[0].custom_polygon.cutouts) == 1
    assert doc.find_pad("U1.6")[0].shape == "DIAMOND"
    assert doc.find_pad("U1.7")[0].shape == "OCTAGON"
    assert doc.find_pad("U1.8")[0].shape == "THERMAL"
    assert doc.find_pad("U1.9")[0].shape == "BUTTERFLY"
    p10 = doc.find_pad("U1.10")[0]
    assert p10.shape == "POLYGON"
    assert p10.custom_polygon is not None
    assert len(p10.custom_polygon.points) == 4

    # Consolidated PTH pad J1.1 spanning F.Cu..B.Cu
    j1_1 = doc.find_pad("J1.1")
    assert len(j1_1) == 1
    assert j1_1[0].plating_status == "PLATED"
    assert j1_1[0].drill_x_mm == pytest.approx(0.8)
    assert j1_1[0].layer_refs == ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu")


def test_rev_c_traces_arcs_vias_holes_zones_and_eco1():
    """Verify traces, CW/CCW arcs, through/blind/buried vias, NPTH, slots, negative zones, and Eco1."""
    doc = parse_ipc2581_bytes(REV_C_MULTILAYER_XML.encode("utf-8"))

    # Traces: 1 Line + 2 segments from Polyline
    assert len(doc.traces) == 3
    assert doc.traces[0].width_mm == pytest.approx(0.20)
    assert doc.traces[0].net_name == "VIN"

    # Arcs: CCW and CW midpoints
    assert len(doc.arcs) == 2
    arc_ccw, arc_cw = doc.arcs
    assert arc_ccw.clockwise is False
    # Center (25, 25), start (25, 20) -> -90 deg, end (30, 25) -> 0 deg, CCW mid = -45 deg
    assert arc_ccw.mid.x_mm == pytest.approx(25.0 + 5.0 * math.cos(-math.pi / 4.0))
    assert arc_ccw.mid.y_mm == pytest.approx(25.0 + 5.0 * math.sin(-math.pi / 4.0))

    assert arc_cw.clockwise is True
    # Center (30, 20), start (30, 25) -> +90 deg, end (35, 20) -> 0 deg, CW mid = +45 deg
    assert arc_cw.mid.x_mm == pytest.approx(30.0 + 5.0 * math.cos(math.pi / 4.0))
    assert arc_cw.mid.y_mm == pytest.approx(20.0 + 5.0 * math.sin(math.pi / 4.0))

    # Vias: through, blind, buried
    vias_by_name = {v.name: v for v in doc.vias}
    assert set(vias_by_name) == {"V_THRU", "V_BLIND", "V_BURIED"}
    assert vias_by_name["V_THRU"].layer_refs == ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu")
    assert vias_by_name["V_THRU"].outer_diameter_mm == pytest.approx(0.6)
    assert vias_by_name["V_BLIND"].layer_refs == ("F.Cu", "In1.Cu")
    assert vias_by_name["V_BURIED"].layer_refs == ("In1.Cu", "In2.Cu")

    # Holes: PTH1 (PLATED), MNT1 (NONPLATED), SLOT_SHIELD (PLATED slot)
    holes_by_name = {h.name: h for h in doc.holes}
    assert holes_by_name["MNT1"].plating_status == "NONPLATED"
    assert holes_by_name["MNT1"].drill_x_mm == pytest.approx(3.2)
    assert holes_by_name["PTH1"].component_ref == "J1"
    assert holes_by_name["PTH1"].pin == "1"
    assert holes_by_name["SLOT_SHIELD"].is_slot is True
    assert holes_by_name["SLOT_SHIELD"].rotation_deg == pytest.approx(90.0)
    assert holes_by_name["SLOT_SHIELD"].drill_x_mm == pytest.approx(1.6)
    assert holes_by_name["SLOT_SHIELD"].drill_y_mm == pytest.approx(0.8)

    # Zones: F.Cu contour with cutout + In1.Cu negative polarity polygon
    assert len(doc.zones) == 2
    z_fcu, z_in1 = doc.zones
    assert z_fcu.layer_ref == "F.Cu"
    assert z_fcu.polarity == "POSITIVE"
    assert len(z_fcu.polygon.cutouts) == 1
    assert z_in1.layer_ref == "In1.Cu"
    assert z_in1.polarity == "NEGATIVE"

    # Eco1 heatsink shape
    assert len(doc.eco1_shapes) == 1
    hs = doc.eco1_shapes[0]
    assert hs.layer_ref == "User.Eco1"
    assert hs.bbox == pytest.approx(BoundingBox(15.0, 15.0, 35.0, 25.0))

    # Nets from LogicalNet, PhyNetGroup, and Set/@net
    assert set(doc.nets) == {"VIN", "GND", "VOUT"}
    assert doc.nets["VOUT"].phy_net_points == (("F.Cu", 30.0, 20.0),)


def test_multi_unit_step_repeat_and_fallback_stackup():
    """Verify micron+inch mixed units, StepRepeat expansion, and missing-Stackup fallback."""
    doc = parse_ipc2581_bytes(MULTI_UNIT_REV_B_XML.encode("utf-8"))

    assert doc.revision == "B"
    assert doc.step_name == "PANEL"
    assert doc.copper_layer_names() == ["Top", "Bottom"]
    assert doc.stackup.thickness_fallback_used is True
    assert doc.stackup.board_thickness_mm == pytest.approx(1.6)
    assert doc.board_bbox == pytest.approx(BoundingBox(0.0, 0.0, 60.0, 30.0))

    # 2 repeated instances from nx=2, dx=25mm
    assert len(doc.components) == 2
    assert len(doc.pads) == 2
    assert len(doc.traces) == 2

    # DictionaryStandard in INCH: 0.100 in = 2.54 mm, 0.050 in = 1.27 mm
    for pad in doc.pads:
        assert pad.width_mm == pytest.approx(2.54)
        assert pad.height_mm == pytest.approx(1.27)

    xs = sorted(p.x_mm for p in doc.pads)
    assert xs == pytest.approx([5.0, 30.0])
    assert doc.traces[0].width_mm == pytest.approx(0.25)


def test_rev_a_inch_units_edge_cuts_fallback_and_eco1():
    """Verify Rev A INCH scaling, missing thicknesses fallback, Edge.Cuts outline, and ECO1 circle."""
    doc = parse_ipc2581_bytes(REV_A_EDGE_CUTS_MISSING_THICKNESS_XML.encode("utf-8"))

    assert doc.revision == "A"
    assert doc.stackup.thickness_fallback_used is True
    assert [c.thickness_mm for c in doc.stackup.copper_layers] == pytest.approx([0.035, 0.035])
    assert doc.stackup.board_thickness_mm == pytest.approx(1.6)
    assert doc.board_bbox == pytest.approx(BoundingBox(0.0, 0.0, 50.8, 25.4))

    assert len(doc.eco1_shapes) == 1
    assert doc.eco1_shapes[0].kind == "CIRCLE"
    assert doc.eco1_shapes[0].diameter_mm == pytest.approx(12.7)
    assert doc.eco1_shapes[0].center == pytest.approx(Point2D(25.4, 12.7))


def test_zip_cvg_and_gzip_containers(tmp_path: Path):
    """Verify .xml, .cvg, .zip, and gzipped IPC-2581 containers all parse identically."""
    xml_path = tmp_path / "board.xml"
    cvg_path = tmp_path / "board.cvg"
    zip_path = tmp_path / "board.zip"
    cvg_zip_path = tmp_path / "board_compressed.cvg"
    gz_path = tmp_path / "board.xml.gz"

    payload = REV_C_MULTILAYER_XML.encode("utf-8")
    xml_path.write_bytes(payload)
    cvg_path.write_bytes(payload)

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("__MACOSX/._ignore.xml", b"<bad/>")
        zf.writestr("design.xml", payload)

    with zipfile.ZipFile(cvg_zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("design.cvg", payload)

    with gzip.open(gz_path, "wb") as gz:
        gz.write(payload)

    for p in (xml_path, cvg_path, zip_path, cvg_zip_path, gz_path):
        doc = parse_ipc2581(p)
        assert doc.copper_layer_names() == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
        assert len(doc.find_pad("U1.37")) == 1


def test_error_handling_and_span_helper(tmp_path: Path):
    """Verify clean errors on missing/malformed inputs and span helper edge cases."""
    with pytest.raises(FileNotFoundError):
        parse_ipc2581(tmp_path / "missing.xml")

    bad_xml = tmp_path / "bad.xml"
    bad_xml.write_text("<IPC-2581><unclosed>", encoding="utf-8")
    with pytest.raises(ValueError):
        parse_ipc2581(bad_xml)

    no_step = tmp_path / "empty_step.xml"
    no_step.write_text("<IPC-2581 revision='C'><Ecad/></IPC-2581>", encoding="utf-8")
    with pytest.raises(ValueError):
        parse_ipc2581(no_step)

    assert resolve_layer_span("In2.Cu", "F.Cu", ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]) == (
        "F.Cu",
        "In1.Cu",
        "In2.Cu",
    )


def test_stackup_inch_override_mirror_pad_and_userspecial_composite():
    """Verify Stackup units override, mirrored pad Xform, composite UserSpecial, and to_stackup_dict."""
    xml_text = """<?xml version="1.0" encoding="UTF-8"?>
    <IPC-2581 revision="C">
      <Ecad name="Design">
        <CadHeader units="MILLIMETER"/>
        <CadData>
          <Layer name="F.Cu" layerFunction="CONDUCTOR" side="TOP"/>
          <Layer name="DIEL" layerFunction="DIELCORE" side="INTERNAL"/>
          <Layer name="B.Cu" layerFunction="CONDUCTOR" side="BOTTOM"/>
          <Stackup name="InchStack" units="INCH" overallThickness="0.062">
            <StackupLayer layerOrGroupRef="F.Cu" thickness="0.0014" sequence="0"/>
            <StackupLayer layerOrGroupRef="DIEL" thickness="0.0592" sequence="1"/>
            <StackupLayer layerOrGroupRef="B.Cu" thickness="0.0014" sequence="2"/>
          </Stackup>
          <Step name="BOARD" type="BOARD">
            <LayerFeature layerRef="F.Cu">
              <Set net="SIG">
                <Pad>
                  <Location x="10.0" y="10.0"/>
                  <Xform rotation="45.0" mirror="true"/>
                  <RectCenter width="2.0" height="1.0"/>
                  <PinRef componentRef="D1" pin="1"/>
                </Pad>
                <Features>
                  <Location x="5.0" y="5.0"/>
                  <UserSpecial>
                    <Line startX="0.0" startY="0.0" endX="4.0" endY="0.0">
                      <LineDesc lineWidth="0.25"/>
                    </Line>
                    <Arc startX="4.0" startY="0.0" endX="4.0" endY="4.0" centerX="4.0" centerY="2.0" clockwise="false">
                      <LineDesc lineWidth="0.25"/>
                    </Arc>
                  </UserSpecial>
                </Features>
              </Set>
            </LayerFeature>
          </Step>
        </CadData>
      </Ecad>
    </IPC-2581>
    """
    doc = parse_ipc2581_bytes(xml_text.encode("utf-8"))
    assert doc.stackup.board_thickness_mm == pytest.approx(0.062 * 25.4)
    assert doc.stackup.copper_layers[0].thickness_mm == pytest.approx(0.0014 * 25.4)
    sdict = doc.stackup.to_stackup_dict()
    assert len(sdict["copper"]) == 2
    assert len(sdict["dielectric_gaps_mm"]) == 1

    pad = doc.find_pad("D1.1")[0]
    assert pad.mirror is True
    assert pad.rotation_deg == pytest.approx(45.0)
    assert len(doc.traces) == 1
    assert doc.traces[0].start == pytest.approx(Point2D(5.0, 5.0))
    assert doc.traces[0].end == pytest.approx(Point2D(9.0, 5.0))
    assert len(doc.arcs) == 1
    assert doc.arcs[0].center == pytest.approx(Point2D(9.0, 7.0))


def test_real_kicad_cli_export_an4867_and_esp32(tmp_path: Path):
    """Export real KiCad PCBs via kicad-cli (when available) and validate parsed parity."""
    kicad_cli = shutil.which("kicad-cli")
    boards_dir = os.environ.get("FABTHERMSIM_REAL_BOARDS_DIR")
    if not kicad_cli or not boards_dir:
        pytest.skip("Set FABTHERMSIM_REAL_BOARDS_DIR and install kicad-cli to run real KiCad board parity tests")
    an4867 = Path(boards_dir) / "AN4867_L9960_ThermalTest" / "AN4867_L9960.kicad_pcb"
    esp32 = Path(boards_dir) / "ESP32_RGB" / "ESP32_RGB.kicad_pcb"
    if not an4867.exists():
        pytest.skip(f"Sample KiCad board not found at {an4867}")

    out_xml = tmp_path / "an4867.xml"
    out_zip = tmp_path / "an4867.zip"
    subprocess.run(
        [kicad_cli, "pcb", "export", "ipc2581", "-o", str(out_xml), str(an4867)],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        [kicad_cli, "pcb", "export", "ipc2581", "--compress", "-o", str(out_zip), str(an4867)],
        check=True,
        capture_output=True,
    )

    doc_xml = parse_ipc2581(out_xml)
    doc_zip = parse_ipc2581(out_zip)

    assert doc_xml.copper_layer_names() == ["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"]
    assert doc_xml.stackup.board_thickness_mm == pytest.approx(1.6)
    assert list(doc_xml.stackup.dielectric_gaps_mm) == pytest.approx([0.2, 0.36, 0.2, 0.36, 0.2])
    assert doc_xml.board_bbox == pytest.approx(BoundingBox(100.0, -180.0, 180.0, -100.0))
    assert len(doc_xml.pads) == 37
    assert len(doc_xml.vias) == 35
    assert len(doc_xml.zones) == 6
    assert len(doc_xml.eco1_shapes) == 1
    assert doc_xml.find_pad("U1.37")[0].net_name == "GND"
    assert len(doc_zip.pads) == len(doc_xml.pads)

    if esp32.exists():
        esp_xml = tmp_path / "esp32.xml"
        subprocess.run(
            [kicad_cli, "pcb", "export", "ipc2581", "-o", str(esp_xml), str(esp32)],
            check=True,
            capture_output=True,
        )
        esp_doc = parse_ipc2581(esp_xml)
        assert esp_doc.copper_layer_names() == ["F.Cu", "B.Cu"]
        assert len(esp_doc.traces) > 200
        assert len(esp_doc.vias) == 15
        j2_sh = esp_doc.find_pad("J2.SH")
        assert len(j2_sh) == 4
        assert all(p.plating_status == "PLATED" for p in j2_sh)
        assert all(p.rotation_deg == pytest.approx(0.0) for p in j2_sh)
        assert all(p.drill_x_mm == pytest.approx(0.6) and p.drill_y_mm == pytest.approx(1.2) for p in j2_sh)


def test_altium_package_pin_linking_nested_sets_and_layer_aliases():
    """Verify Altium-style unlinked LayerFeature pads, nested Sets, TOP/Top Layer naming, and padUsage variants."""
    xml_text = """<?xml version="1.0" encoding="UTF-8"?>
    <IPC-2581 revision="B">
      <Content roleRef="Owner">
        <StepRef name="ALTIUM_BOARD"/>
        <DictionaryStandard units="MILLIMETER">
          <EntryStandard id="SMD_0805"><RectCenter width="1.2" height="1.4"/></EntryStandard>
          <EntryStandard id="TP_CIR"><Circle diameter="1.0"/></EntryStandard>
        </DictionaryStandard>
      </Content>
      <Ecad name="AltiumExport">
        <CadHeader units="MILLIMETER"/>
        <CadData>
          <Layer name="Top Layer" layerFunction="CONDUCTOR" side="TOP"/>
          <Layer name="DIEL1" layerFunction="DIELCORE" side="INTERNAL"/>
          <Layer name="Bottom Layer" layerFunction="CONDUCTOR" side="BOTTOM"/>
          <Stackup name="Stack2L">
            <StackupLayer layerOrGroupRef="Top Layer" thickness="0.035" sequence="0"/>
            <StackupLayer layerOrGroupRef="DIEL1" thickness="1.53" sequence="1"/>
            <StackupLayer layerOrGroupRef="Bottom Layer" thickness="0.035" sequence="2"/>
          </Stackup>
          <Step name="ALTIUM_BOARD" type="BOARD">
            <Package name="IC_2PIN">
              <Pin number="1"><Location x="-1.0" y="0.0"/><StandardPrimitiveRef id="SMD_0805"/></Pin>
              <Pin name="2"><Location x="1.0" y="0.0"/><StandardPrimitiveRef id="SMD_0805"/></Pin>
            </Package>
            <Package name="R_0805">
              <Pin number="1"><Location x="-1.0" y="0.0"/><StandardPrimitiveRef id="SMD_0805"/></Pin>
              <Pin number="2"><Location x="1.0" y="0.0"/><StandardPrimitiveRef id="SMD_0805"/></Pin>
            </Package>
            <Component refDes="U1" packageRef="IC_2PIN" layerRef="TOP" mountType="SMT">
              <Location x="20.0" y="10.0"/>
              <Xform rotation="90.0"/>
            </Component>
            <Component refDes="R1" packageRef="R_0805" layerRef="BOTTOM" mountType="SMT">
              <Location x="30.0" y="10.0"/>
              <Xform mirror="true"/>
            </Component>
            <Component refDes="TP1" packageRef="TP_PKG" layerRef="TOP" mountType="SMT">
              <Location x="40.0" y="10.0"/>
            </Component>
            <LogicalNet name="VCC">
              <PinRef componentRef="U1" pin="1"/>
              <PinRef componentRef="R1" pin="1"/>
              <PinRef componentRef="TP1" pin="1"/>
            </LogicalNet>
            <LogicalNet name="GND">
              <PinRef componentRef="U1" pin="2"/>
              <PinRef componentRef="R1" pin="2"/>
            </LogicalNet>
            <LayerFeature layerRef="Top Layer">
              <!-- Nested Set: outer net propagates to inner Set pads without PinRef -->
              <Set net="VCC">
                <Set padUsage="TOEPRINT">
                  <Pad>
                    <Location x="20.0" y="9.0"/>
                    <StandardPrimitiveRef id="SMD_0805"/>
                  </Pad>
                </Set>
              </Set>
              <Set padUsage="TERMINATION">
                <Pad>
                  <Location x="20.0" y="11.0"/>
                  <StandardPrimitiveRef id="SMD_0805"/>
                </Pad>
              </Set>
              <Set padUsage="TESTPOINT">
                <Pad>
                  <Location x="40.0" y="10.0"/>
                  <StandardPrimitiveRef id="TP_CIR"/>
                  <PinRef componentRef="TP1" pin="1"/>
                </Pad>
              </Set>
            </LayerFeature>
            <LayerFeature layerRef="bottom layer">
              <!-- Mirrored R1 at (30, 10): pin 1 (-1,0)->(31,10), pin 2 (+1,0)->(29,10) -->
              <Set padUsage="NONE">
                <Pad>
                  <Location x="31.0" y="10.0"/>
                  <StandardPrimitiveRef id="SMD_0805"/>
                </Pad>
                <Pad>
                  <Location x="29.0" y="10.0"/>
                  <StandardPrimitiveRef id="SMD_0805"/>
                </Pad>
              </Set>
            </LayerFeature>
          </Step>
        </CadData>
      </Ecad>
    </IPC-2581>
    """
    doc = parse_ipc2581_bytes(xml_text.encode("utf-8"))
    assert doc.copper_layer_names() == ["Top Layer", "Bottom Layer"]
    assert len(doc.pads) == 5

    u1_1 = doc.find_pad("U1.1")[0]
    u1_2 = doc.find_pad("U1.2")[0]
    r1_1 = doc.find_pad("R1.1")[0]
    r1_2 = doc.find_pad("R1.2")[0]
    tp1_1 = doc.find_pad("TP1.1")[0]

    assert u1_1.net_name == "VCC"
    assert u1_1.layer_refs == ("Top Layer",)
    assert u1_2.net_name == "GND"
    assert u1_2.usage == "TERMINATION"
    assert r1_1.net_name == "VCC"
    assert r1_1.layer_refs == ("Bottom Layer",)
    assert r1_2.net_name == "GND"
    assert tp1_1.usage == "TESTPOINT"


def test_package_pin_pad_synthesis_when_layer_feature_only_has_testpoints():
    """Verify component pads are synthesized from Component + Package/Pin when omitted from LayerFeature."""
    xml_text = """<?xml version="1.0" encoding="UTF-8"?>
    <IPC-2581 revision="B">
      <Content roleRef="Owner">
        <StepRef name="SYNTH_BOARD"/>
        <DictionaryStandard units="MILLIMETER">
          <EntryStandard id="SMD_PAD"><RectCenter width="1.0" height="0.6"/></EntryStandard>
          <EntryStandard id="TH_PAD"><Circle diameter="1.6"/></EntryStandard>
          <EntryStandard id="TP_PAD"><Circle diameter="1.0"/></EntryStandard>
        </DictionaryStandard>
      </Content>
      <Ecad name="ECAD">
        <CadHeader units="MILLIMETER"/>
        <CadData>
          <Layer name="Top Layer" layerFunction="CONDUCTOR" side="TOP"/>
          <Layer name="Bottom Layer" layerFunction="CONDUCTOR" side="BOTTOM"/>
          <Step name="SYNTH_BOARD" type="BOARD">
            <PadStackDef name="PS_TH">
              <PadstackHoleDef name="H1" diameter="0.8" platingStatus="PLATED"/>
              <PadstackPadDef layerRef="TOP" padUse="REGULAR"><StandardPrimitiveRef id="TH_PAD"/></PadstackPadDef>
              <PadstackPadDef layerRef="BOTTOM" padUse="REGULAR"><StandardPrimitiveRef id="TH_PAD"/></PadstackPadDef>
            </PadStackDef>
            <Package name="MIXED_2">
              <Pin number="1" x="-2.0" y="0.0"><StandardPrimitiveRef id="SMD_PAD"/></Pin>
              <Pin name="2" padstackDefRef="PS_TH"><Location x="2.0" y="0.0"/></Pin>
            </Package>
            <Component refDes="U1" packageRef="MIXED_2" layerRef="TOP">
              <Location x="25.0" y="15.0"/>
            </Component>
            <Component refDes="TP1" packageRef="TP_ONLY" layerRef="TOP">
              <Location x="5.0" y="5.0"/>
            </Component>
            <LogicalNet name="VIN"><PinRef componentRef="U1" pin="1"/><PinRef componentRef="TP1" pin="1"/></LogicalNet>
            <LogicalNet name="GND"><PinRef componentRef="U1" pin="2"/></LogicalNet>
            <LayerFeature layerRef="Top Layer">
              <Set padUsage="TESTPOINT">
                <Pad>
                  <Location x="5.0" y="5.0"/>
                  <StandardPrimitiveRef id="TP_PAD"/>
                  <PinRef componentRef="TP1" pin="1"/>
                </Pad>
              </Set>
            </LayerFeature>
          </Step>
        </CadData>
      </Ecad>
    </IPC-2581>
    """
    doc = parse_ipc2581_bytes(xml_text.encode("utf-8"))
    assert len(doc.pads) == 3

    p1 = doc.find_pad("U1.1")[0]
    p2 = doc.find_pad("U1.2")[0]
    tp = doc.find_pad("TP1.1")[0]

    assert p1.x_mm == pytest.approx(23.0)
    assert p1.y_mm == pytest.approx(15.0)
    assert p1.net_name == "VIN"
    assert p1.layer_refs == ("Top Layer",)

    assert p2.x_mm == pytest.approx(27.0)
    assert p2.y_mm == pytest.approx(15.0)
    assert p2.net_name == "GND"
    assert p2.plating_status == "PLATED"
    assert p2.drill_x_mm == pytest.approx(0.8)
    assert p2.layer_refs == ("Top Layer", "Bottom Layer")
    assert tp.usage == "TESTPOINT"


def test_allegro_padstack_and_rev_c_padstack_instance_and_phynetpoint():
    """Verify Allegro <PadStack>, Rev C <PadstackDef>/<PadstackInstance>, and <PhyNetPoint> linkage."""
    xml_text = """<?xml version="1.0" encoding="UTF-8"?>
    <IPC-2581 revision="C">
      <Content roleRef="Owner">
        <StepRef name="MIXED_DIALECTS"/>
        <DictionaryStandard units="MILLIMETER">
          <EntryStandard id="PTH_CIR"><Circle diameter="1.8"/></EntryStandard>
          <EntryStandard id="ANTI_CIR"><Circle diameter="2.4"/></EntryStandard>
          <EntryStandard id="SMD_RECT"><RectCenter width="1.2" height="0.6"/></EntryStandard>
          <EntryStandard id="VIA_CIR"><Circle diameter="0.6"/></EntryStandard>
        </DictionaryStandard>
      </Content>
      <Ecad name="Design">
        <CadHeader units="MILLIMETER"/>
        <CadData>
          <Layer name="L1" layerFunction="CONDUCTOR" side="TOP"/>
          <Layer name="In1" layerFunction="PLANE" polarity="NEGATIVE" side="INTERNAL"/>
          <Layer name="L4" layerFunction="CONDUCTOR" side="BOTTOM"/>
          <Stackup name="S4">
            <StackupLayer layerOrGroupRef="L1" thickness="0.035" sequence="0"/>
            <StackupLayer layerOrGroupRef="In1" thickness="0.035" sequence="1"/>
            <StackupLayer layerOrGroupRef="L4" thickness="0.035" sequence="2"/>
          </Stackup>
          <Step name="MIXED_DIALECTS" type="BOARD">
            <Component refDes="J1" packageRef="HDR1" layerRef="L1" mountType="THMT">
              <Location x="10.0" y="10.0"/>
            </Component>
            <Component refDes="U2" packageRef="QFN2" layerRef="L1" mountType="SMT">
              <Location x="20.0" y="15.0"/>
            </Component>
            <!-- Allegro-style placed <PadStack> under <Step> -->
            <PadStack name="J1_P1_PS" net="VBUS">
              <Location x="10.0" y="10.0"/>
              <PinRef componentRef="J1" pin="1"/>
              <LayerHole diameter="0.9" platingStatus="PLATED">
                <Span fromLayer="TOP" toLayer="BOTTOM"/>
              </LayerHole>
              <LayerPad layerRef="TOP" padUse="REGULAR"><StandardPrimitiveRef id="PTH_CIR"/></LayerPad>
              <LayerPad layerRef="In1" padUse="ANTIPAD"><StandardPrimitiveRef id="ANTI_CIR"/></LayerPad>
              <LayerPad layerRef="BOTTOM" padUse="REGULAR"><StandardPrimitiveRef id="PTH_CIR"/></LayerPad>
            </PadStack>
            <!-- Allegro-style via <PadStack> -->
            <PadStack name="VIA_PS_1" net="GND" padUsage="VIA">
              <Location x="15.0" y="15.0"/>
              <LayerHole diameter="0.3" platingStatus="VIA"/>
              <LayerPad layerRef="L1" padUse="VIA"><StandardPrimitiveRef id="VIA_CIR"/></LayerPad>
              <LayerPad layerRef="L4" padUse="VIA"><StandardPrimitiveRef id="VIA_CIR"/></LayerPad>
            </PadStack>
            <!-- Rev C lowercase <PadstackDef> + <PadstackInstance> -->
            <PadstackDef name="PS_U2_SMD">
              <PadstackPadDef layerRef="L1" padUse="TOEPRINT"><StandardPrimitiveRef id="SMD_RECT"/></PadstackPadDef>
            </PadstackDef>
            <PadstackInstance padstackDefRef="PS_U2_SMD" net="SCL" padUsage="TOEPRINT">
              <Location x="19.0" y="15.0"/>
              <PinRef componentRef="U2" pin="1"/>
            </PadstackInstance>
            <!-- PhyNetPoint linking unreferenced LayerFeature pad to U2.2 + net SDA -->
            <PhyNetGroup name="BUS">
              <PhyNet name="SDA">
                <PhyNetPoint layerRef="L1" x="21.0" y="15.0" componentRef="U2" pin="2"/>
              </PhyNet>
            </PhyNetGroup>
            <LayerFeature layerRef="L1">
              <Set>
                <Pad>
                  <Location x="21.0" y="15.0"/>
                  <StandardPrimitiveRef id="SMD_RECT"/>
                </Pad>
              </Set>
            </LayerFeature>
          </Step>
        </CadData>
      </Ecad>
    </IPC-2581>
    """
    doc = parse_ipc2581_bytes(xml_text.encode("utf-8"))
    assert len(doc.vias) == 1
    assert doc.vias[0].net_name == "GND"
    assert doc.vias[0].outer_diameter_mm == pytest.approx(0.6)

    j1_1 = doc.find_pad("J1.1")
    assert len(j1_1) == 1
    assert j1_1[0].net_name == "VBUS"
    assert j1_1[0].plating_status == "PLATED"
    assert j1_1[0].drill_x_mm == pytest.approx(0.9)
    assert j1_1[0].layer_refs == ("L1", "In1", "L4")

    u2_1 = doc.find_pad("U2.1")
    u2_2 = doc.find_pad("U2.2")
    assert len(u2_1) == 1 and u2_1[0].net_name == "SCL"
    assert len(u2_2) == 1 and u2_2[0].net_name == "SDA"
    assert len(doc.pads) == 3


def test_altium_unreferenced_tht_pads_duplicated_across_layers():
    """Verify unreferenced THT pads emitted on Top & Bottom without <Hole> link and consolidate cleanly."""
    xml_text = """<?xml version="1.0" encoding="UTF-8"?>
    <IPC-2581 revision="B">
      <Content roleRef="Owner">
        <StepRef name="PCB"/>
        <DictionaryStandard units="MILLIMETER">
          <EntryStandard id="C_TH"><Circle diameter="1.7"/></EntryStandard>
        </DictionaryStandard>
      </Content>
      <Ecad name="E">
        <CadHeader units="MILLIMETER"/>
        <CadData>
          <Layer name="Top Layer" layerFunction="SIGNAL" side="TOP"/>
          <Layer name="Core" layerFunction="DIELCORE" side="INTERNAL"/>
          <Layer name="Bottom Layer" layerFunction="SIGNAL" side="BOTTOM"/>
          <Step name="PCB" type="BOARD">
            <Package name="HDR2">
              <Pin number="1"><Location x="0" y="0"/></Pin>
              <Pin number="2"><Location x="2.54" y="0"/></Pin>
            </Package>
            <Component refDes="J3" packageRef="HDR2" layerRef="TOP"><Location x="5" y="30"/></Component>
            <LogicalNet name="+3V3"><PinRef componentRef="J3" pin="1"/></LogicalNet>
            <LogicalNet name="GND"><PinRef componentRef="J3" pin="2"/></LogicalNet>
            <LayerFeature layerRef="Top Layer">
              <Set><Pad><Location x="5" y="30"/><StandardPrimitiveRef id="C_TH"/></Pad><Pad><Location x="7.54" y="30"/><StandardPrimitiveRef id="C_TH"/></Pad></Set>
            </LayerFeature>
            <LayerFeature layerRef="BOTTOM LAYER">
              <Set><Pad><Location x="5" y="30"/><StandardPrimitiveRef id="C_TH"/></Pad><Pad><Location x="7.54" y="30"/><StandardPrimitiveRef id="C_TH"/></Pad></Set>
            </LayerFeature>
          </Step>
        </CadData>
      </Ecad>
    </IPC-2581>
    """
    doc = parse_ipc2581_bytes(xml_text.encode("utf-8"))
    assert len(doc.pads) == 2
    j3_1 = doc.find_pad("J3.1")[0]
    j3_2 = doc.find_pad("J3.2")[0]
    assert j3_1.net_name == "+3V3"
    assert j3_2.net_name == "GND"
    assert j3_1.layer_refs == ("Top Layer", "Bottom Layer")
    assert j3_2.layer_refs == ("Top Layer", "Bottom Layer")


def test_duplicate_vias_and_holes_across_padstack_and_drill_layer_deduplicated():
    """Verify duplicate vias/holes emitted in both PadStack/PadstackInstance and DRILL merge cleanly."""
    xml_text = """<?xml version="1.0" encoding="UTF-8"?>
    <IPC-2581 revision="C">
      <Content roleRef="Owner">
        <StepRef name="PCB"/>
        <DictionaryStandard units="MILLIMETER">
          <EntryStandard id="VIA_CIR"><Circle diameter="0.6"/></EntryStandard>
          <EntryStandard id="PTH_CIR"><Circle diameter="1.6"/></EntryStandard>
        </DictionaryStandard>
      </Content>
      <Ecad name="E">
        <CadHeader units="MILLIMETER"/>
        <CadData>
          <Layer name="L1" layerFunction="CONDUCTOR" side="TOP"/>
          <Layer name="In1" layerFunction="CONDUCTOR" side="INTERNAL"/>
          <Layer name="In2" layerFunction="CONDUCTOR" side="INTERNAL"/>
          <Layer name="L4" layerFunction="CONDUCTOR" side="BOTTOM"/>
          <Layer name="DRILL" layerFunction="DRILL" side="ALL"/>
          <Step name="PCB" type="BOARD">
            <Package name="HDR1">
              <Pin number="1"><Location x="0" y="0"/></Pin>
            </Package>
            <Component refDes="J1" packageRef="HDR1" layerRef="L1"><Location x="20.0" y="10.0"/></Component>
            <LogicalNet name="PWR"><PinRef componentRef="J1" pin="1"/></LogicalNet>

            <!-- Through via PadstackDef with only outer pads (inner pads stripped) -->
            <PadstackDef name="PS_THRU_VIA">
              <PadstackHoleDef diameter="0.3" platingStatus="VIA"/>
              <PadstackPadDef layerRef="L1" padUse="VIA"><StandardPrimitiveRef id="VIA_CIR"/></PadstackPadDef>
              <PadstackPadDef layerRef="L4" padUse="VIA"><StandardPrimitiveRef id="VIA_CIR"/></PadstackPadDef>
            </PadstackDef>
            <!-- Emitted at x=5.0024 (crosses 5um bucket boundary vs 5.0026 below) -->
            <PadstackInstance padstackDefRef="PS_THRU_VIA" net="PWR" padUsage="VIA">
              <Location x="5.0024" y="5.0"/>
            </PadstackInstance>

            <!-- Stacked blind + buried vias at identical (12.0, 8.0) with different spans -->
            <PadstackDef name="PS_BLIND_L1_IN1">
              <PadstackHoleDef diameter="0.2" platingStatus="VIA" spanFrom="L1" spanTo="In1"/>
              <PadstackPadDef layerRef="L1" padUse="VIA"><StandardPrimitiveRef id="VIA_CIR"/></PadstackPadDef>
              <PadstackPadDef layerRef="In1" padUse="VIA"><StandardPrimitiveRef id="VIA_CIR"/></PadstackPadDef>
            </PadstackDef>
            <PadstackDef name="PS_BURIED_IN1_IN2">
              <PadstackHoleDef diameter="0.2" platingStatus="VIA" spanFrom="In1" spanTo="In2"/>
              <PadstackPadDef layerRef="In1" padUse="VIA"><StandardPrimitiveRef id="VIA_CIR"/></PadstackPadDef>
              <PadstackPadDef layerRef="In2" padUse="VIA"><StandardPrimitiveRef id="VIA_CIR"/></PadstackPadDef>
            </PadstackDef>
            <PadstackInstance padstackDefRef="PS_BLIND_L1_IN1" net="PWR" padUsage="VIA">
              <Location x="12.0" y="8.0"/>
            </PadstackInstance>
            <PadstackInstance padstackDefRef="PS_BURIED_IN1_IN2" net="PWR" padUsage="VIA">
              <Location x="12.0" y="8.0"/>
            </PadstackInstance>

            <!-- PTH hole in both PadStack and DRILL layer -->
            <PadStack name="PS_J1" net="PWR">
              <Location x="20.0" y="10.0"/>
              <PinRef componentRef="J1" pin="1"/>
              <LayerHole diameter="0.9" platingStatus="PLATED"/>
              <LayerPad layerRef="L1" padUse="REGULAR"><StandardPrimitiveRef id="PTH_CIR"/></LayerPad>
              <LayerPad layerRef="L4" padUse="REGULAR"><StandardPrimitiveRef id="PTH_CIR"/></LayerPad>
            </PadStack>

            <!-- Duplicate DRILL layer holes for the through via and J1.1 PTH -->
            <LayerFeature layerRef="DRILL">
              <Set>
                <Hole name="V_DUP" diameter="0.3" platingStatus="VIA" x="5.0026" y="5.0"/>
                <Hole name="H_DUP" diameter="0.9" platingStatus="PLATED" x="20.0" y="10.0"/>
              </Set>
            </LayerFeature>
          </Step>
        </CadData>
      </Ecad>
    </IPC-2581>
    """
    doc = parse_ipc2581_bytes(xml_text.encode("utf-8"))

    # 1 through via (merged) + 2 stacked blind/buried vias = 3 total
    assert len(doc.vias) == 3
    thru_vias = [v for v in doc.vias if abs(v.x_mm - 5.0025) < 0.01]
    assert len(thru_vias) == 1
    assert thru_vias[0].net_name == "PWR"
    assert thru_vias[0].outer_diameter_mm == pytest.approx(0.6)
    assert thru_vias[0].drill_x_mm == pytest.approx(0.3)
    assert thru_vias[0].layer_refs == ("L1", "In1", "In2", "L4")

    stacked = [v for v in doc.vias if abs(v.x_mm - 12.0) < 0.01]
    assert len(stacked) == 2
    assert {v.layer_refs for v in stacked} == {("L1", "In1"), ("In1", "In2")}

    # Duplicate PTH hole deduplicates to 1 while keeping component_ref and pin
    assert len(doc.holes) == 1
    assert doc.holes[0].component_ref == "J1"
    assert doc.holes[0].pin == "1"
    assert doc.holes[0].drill_x_mm == pytest.approx(0.9)



