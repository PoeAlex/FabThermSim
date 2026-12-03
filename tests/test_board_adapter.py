"""Unit tests for ``pcbnew_shim``, ``board_adapter``, and ``upstream_bridge``."""

from __future__ import annotations

import math
from pathlib import Path
import sys
import zipfile

import numpy as np
import pytest

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from fabthermsim import pcbnew_shim
from fabthermsim.board_adapter import IPC2581Board, adapt_document_to_board
from fabthermsim.ipc2581 import (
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
    parse_ipc2581,
)
from fabthermsim.upstream_bridge import (
    get_geometry_mapper,
    get_headless_api,
    get_stackup_parser,
    get_upstream_info,
    load_board,
)


@pytest.fixture(autouse=True)
def _force_clean_pcbnew_shim():
    """Ensure tests run strictly against the pure-Python pcbnew shim."""
    prev = sys.modules.get("pcbnew")
    pcbnew_shim.ensure_pcbnew_shim(force=True)
    try:
        yield
    finally:
        if prev is not None and not getattr(prev, "_is_fabthermsim_shim", False):
            sys.modules["pcbnew"] = prev


def _make_sample_doc(
    *,
    layer_count: int = 4,
    negative_plane_layer: bool = False,
    source_path: str = "",
) -> IPC2581Document:
    """Build a rich synthetic IPC-2581 document in Y-up mm."""
    if layer_count == 2:
        copper_layers = (
            IPC2581CopperLayer(order=0, name="TOP", thickness_mm=0.035, side="TOP", polarity="POSITIVE"),
            IPC2581CopperLayer(order=1, name="BOTTOM", thickness_mm=0.035, side="BOTTOM", polarity="POSITIVE"),
        )
        diel_layers = (
            IPC2581DielectricLayer(order=0, name="CORE", layer_type="core", thickness_mm=1.53, sequence=1),
        )
        gaps = (1.53,)
        layers = {
            "TOP": IPC2581LayerDef(name="TOP", layer_function="CONDUCTOR", polarity="POSITIVE", side="TOP"),
            "BOTTOM": IPC2581LayerDef(name="BOTTOM", layer_function="CONDUCTOR", polarity="POSITIVE", side="BOTTOM"),
        }
        top_name, bot_name = "TOP", "BOTTOM"
    else:
        in1_pol = "NEGATIVE" if negative_plane_layer else "POSITIVE"
        copper_layers = (
            IPC2581CopperLayer(order=0, name="F.Cu", thickness_mm=0.070, side="TOP", polarity="POSITIVE"),
            IPC2581CopperLayer(order=1, name="In1.Cu", thickness_mm=0.035, side="INTERNAL", polarity=in1_pol),
            IPC2581CopperLayer(order=2, name="In2.Cu", thickness_mm=0.035, side="INTERNAL", polarity="POSITIVE"),
            IPC2581CopperLayer(order=3, name="B.Cu", thickness_mm=0.070, side="BOTTOM", polarity="POSITIVE"),
        )
        diel_layers = (
            IPC2581DielectricLayer(order=0, name="D1", layer_type="prepreg", thickness_mm=0.20, sequence=1),
            IPC2581DielectricLayer(order=1, name="D2", layer_type="core", thickness_mm=1.00, sequence=3),
            IPC2581DielectricLayer(order=2, name="D3", layer_type="prepreg", thickness_mm=0.20, sequence=5),
        )
        gaps = (0.20, 1.00, 0.20)
        layers = {
            "F.Cu": IPC2581LayerDef(name="F.Cu", layer_function="CONDUCTOR", polarity="POSITIVE", side="TOP"),
            "In1.Cu": IPC2581LayerDef(name="In1.Cu", layer_function="CONDUCTOR", polarity=in1_pol, side="INTERNAL"),
            "In2.Cu": IPC2581LayerDef(name="In2.Cu", layer_function="CONDUCTOR", polarity="POSITIVE", side="INTERNAL"),
            "B.Cu": IPC2581LayerDef(name="B.Cu", layer_function="CONDUCTOR", polarity="POSITIVE", side="BOTTOM"),
        }
        top_name, bot_name = "F.Cu", "B.Cu"

    stackup = IPC2581Stackup(
        name="TestStack",
        copper_layers=copper_layers,
        dielectric_layers=diel_layers,
        dielectric_gaps_mm=gaps,
        board_thickness_mm=1.61,
        overall_thickness_mm=1.63,
    )

    # Board outline in Y-up: X in [10, 50], Y in [-40, -10] -> Y-down: Y in [10, 40]
    outline = Polygon2D(
        points=(
            Point2D(10.0, -40.0),
            Point2D(50.0, -40.0),
            Point2D(50.0, -10.0),
            Point2D(10.0, -10.0),
        )
    )
    bbox = BoundingBox(10.0, -40.0, 50.0, -10.0)

    components = {
        "U1": IPC2581Component(refdes="U1", value="REG", package_ref="QFN", layer_ref=top_name, x_mm=25.0, y_mm=-20.0),
        "J1": IPC2581Component(refdes="J1", value="CONN", package_ref="HDR2", layer_ref=top_name, x_mm=40.0, y_mm=-20.0),
    }

    pads = (
        # Top SMD thermal pad at (25, -20) Y-up -> (25, 20) Y-down, 4x6 mm rotated 90 deg
        IPC2581Pad(
            component_ref="U1",
            pin="1",
            net_name="VIN",
            layer_refs=(top_name,),
            x_mm=25.0,
            y_mm=-20.0,
            rotation_deg=90.0,
            shape="RECT_ROUND",
            width_mm=4.0,
            height_mm=6.0,
            corner_radius_mm=0.4,
        ),
        # Bottom SMD pad at (25, -30) Y-up -> (25, 30) Y-down
        IPC2581Pad(
            component_ref="U1",
            pin="2",
            net_name="GND",
            layer_refs=(bot_name,),
            x_mm=25.0,
            y_mm=-30.0,
            shape="CIRCLE",
            width_mm=2.0,
            height_mm=2.0,
        ),
        # PTH pad on J1 at (40, -20) Y-up -> (40, 20) Y-down
        IPC2581Pad(
            component_ref="J1",
            pin="1",
            net_name="VIN",
            layer_refs=tuple(c.name for c in copper_layers),
            x_mm=40.0,
            y_mm=-20.0,
            shape="OVAL",
            width_mm=2.4,
            height_mm=1.8,
            drill_x_mm=1.0,
            drill_y_mm=1.0,
            plating_status="PLATED",
        ),
        # NPTH mechanical pad on J1 (must NOT produce copper or via conductance)
        IPC2581Pad(
            component_ref="J1",
            pin="MH1",
            net_name="",
            layer_refs=tuple(c.name for c in copper_layers),
            x_mm=45.0,
            y_mm=-15.0,
            shape="CIRCLE",
            width_mm=3.2,
            height_mm=3.2,
            drill_x_mm=3.2,
            drill_y_mm=3.2,
            plating_status="NONPLATED",
        ),
    )

    traces = (
        IPC2581Trace(
            layer_ref=top_name,
            start=Point2D(25.0, -20.0),
            end=Point2D(40.0, -20.0),
            width_mm=2.0,
            net_name="VIN",
        ),
    )

    # Quarter-circle CCW arc in Y-up from (30, -25) to (35, -20) around (30, -20)
    mid_ang = -0.25 * math.pi
    arcs = (
        IPC2581Arc(
            layer_ref=top_name,
            start=Point2D(30.0, -25.0),
            end=Point2D(35.0, -20.0),
            center=Point2D(30.0, -20.0),
            mid=Point2D(30.0 + 5.0 * math.cos(mid_ang), -20.0 + 5.0 * math.sin(mid_ang)),
            clockwise=False,
            width_mm=1.0,
            net_name="VIN",
        ),
    )

    vias_list = [
        # Through via
        IPC2581ViaOrHole(
            name="V1",
            x_mm=25.0,
            y_mm=-20.0,
            drill_x_mm=0.3,
            drill_y_mm=0.3,
            outer_diameter_mm=0.6,
            plating_status="VIA",
            layer_refs=tuple(c.name for c in copper_layers),
            net_name="VIN",
        ),
    ]
    if layer_count >= 4:
        # Blind via F.Cu -> In1.Cu
        vias_list.append(
            IPC2581ViaOrHole(
                name="V_BLIND",
                x_mm=15.0,
                y_mm=-25.0,
                drill_x_mm=0.25,
                drill_y_mm=0.25,
                outer_diameter_mm=0.5,
                plating_status="VIA",
                layer_refs=("F.Cu", "In1.Cu"),
                net_name="GND",
            )
        )

    # NPTH mechanical hole (must NEVER become a PCB_VIA!)
    holes = (
        IPC2581ViaOrHole(
            name="MH_BOARD",
            x_mm=14.0,
            y_mm=-14.0,
            drill_x_mm=3.2,
            drill_y_mm=3.2,
            outer_diameter_mm=0.0,
            plating_status="NONPLATED",
            layer_refs=tuple(c.name for c in copper_layers),
        ),
    )

    # Copper zone on bottom layer with a cutout hole in the middle
    zone_outer = (
        Point2D(12.0, -38.0),
        Point2D(48.0, -38.0),
        Point2D(48.0, -12.0),
        Point2D(12.0, -12.0),
    )
    zone_hole = (
        Point2D(28.0, -28.0),
        Point2D(34.0, -28.0),
        Point2D(34.0, -22.0),
        Point2D(28.0, -22.0),
    )
    zones_list = [
        IPC2581Zone(
            layer_ref=bot_name,
            polygon=Polygon2D(points=zone_outer, cutouts=(zone_hole,)),
            bbox=BoundingBox(12.0, -38.0, 48.0, -12.0),
            net_name="GND",
            polarity="POSITIVE",
        )
    ]

    if negative_plane_layer and layer_count >= 4:
        # Anti-pad clearance circle/square on negative In1.Cu plane at (20, -20)
        anti_pad = Polygon2D(
            points=(
                Point2D(18.0, -22.0),
                Point2D(22.0, -22.0),
                Point2D(22.0, -18.0),
                Point2D(18.0, -18.0),
            )
        )
        zones_list.append(
            IPC2581Zone(
                layer_ref="In1.Cu",
                polygon=anti_pad,
                bbox=BoundingBox(18.0, -22.0, 22.0, -18.0),
                net_name="",
                polarity="POSITIVE",  # Positive feature on NEGATIVE layer == clearance!
            )
        )

    # Eco1 heatsink shape in Y-up: X in [20, 30], Y in [-25, -15] -> Y-down: Y in [15, 25]
    eco1 = (
        IPC2581DocumentShape(
            layer_ref="User.Eco1",
            kind="RECT",
            bbox=BoundingBox(20.0, -25.0, 30.0, -15.0),
            filled=True,
        ),
    )

    nets = {
        "VIN": IPC2581Net(name="VIN", net_code=1, pin_refs=(("U1", "1"), ("J1", "1"))),
        "GND": IPC2581Net(name="GND", net_code=2, pin_refs=(("U1", "2"),)),
    }

    return IPC2581Document(
        source_path=source_path,
        revision="C",
        units_original="MILLIMETER",
        step_name="TEST",
        stackup=stackup,
        layers=layers,
        board_outline=outline,
        board_bbox=bbox,
        components=components,
        pads=pads,
        traces=traces,
        arcs=arcs,
        vias=tuple(vias_list),
        holes=holes,
        zones=tuple(zones_list),
        eco1_shapes=eco1,
        nets=nets,
    )


def test_pcbnew_shim_units_and_geometry():
    assert pcbnew_shim.is_shim_active()
    assert pcbnew_shim.FromMM(1.13) == 1_130_000
    assert math.isclose(pcbnew_shim.ToMM(2_500_000), 2.5)
    assert pcbnew_shim.IsCopperLayer(pcbnew_shim.F_Cu)
    assert pcbnew_shim.IsCopperLayer(pcbnew_shim.In30_Cu)
    assert pcbnew_shim.IsCopperLayer(pcbnew_shim.B_Cu)
    assert not pcbnew_shim.IsCopperLayer(pcbnew_shim.Eco1_User)
    assert pcbnew_shim.CopperLayerToOrdinal(pcbnew_shim.F_Cu) < pcbnew_shim.CopperLayerToOrdinal(pcbnew_shim.In1_Cu)
    assert pcbnew_shim.CopperLayerToOrdinal(pcbnew_shim.In1_Cu) < pcbnew_shim.CopperLayerToOrdinal(pcbnew_shim.B_Cu)

    rect = pcbnew_shim.EDA_RECT(1_000_000, 2_000_000, 3_000_000, 4_000_000)
    assert rect.Contains(pcbnew_shim.VECTOR2I(2_500_000, 4_000_000))
    assert not rect.Contains(pcbnew_shim.VECTOR2I(500_000, 4_000_000))

    ang = pcbnew_shim.EDA_ANGLE(45.0, pcbnew_shim.DEGREES_T)
    assert math.isclose(ang.AsDegrees(), 45.0)
    assert math.isclose(ang.AsRadians(), math.radians(45.0))


def test_board_adapter_y_flip_layers_and_stackup():
    doc = _make_sample_doc(layer_count=2)
    board = adapt_document_to_board(doc)

    # Y-up [-40, -10] -> Y-down [10, 40]
    bbox = board.GetBoundingBox()
    assert bbox.GetX() == 10_000_000
    assert bbox.GetY() == 10_000_000
    assert bbox.GetWidth() == 40_000_000
    assert bbox.GetHeight() == 30_000_000

    # Non-KiCad names ("TOP", "BOTTOM") mapped to F_Cu (0) and B_Cu (31)
    assert board.GetLayerID("TOP") == pcbnew_shim.F_Cu
    assert board.GetLayerID("BOTTOM") == pcbnew_shim.B_Cu
    assert board.GetLayerName(pcbnew_shim.F_Cu) == "TOP"
    assert board.GetLayerName(pcbnew_shim.B_Cu) == "BOTTOM"

    stackup_parser = get_stackup_parser()
    st = stackup_parser.parse_stackup_from_board_file(board)
    assert st["copper_ids"] == [pcbnew_shim.F_Cu, pcbnew_shim.B_Cu]
    assert st["dielectric_gaps_mm"] == [1.53]
    assert math.isclose(st["board_thickness_mm"], 1.61)

    # Stackup override
    board_ovr = adapt_document_to_board(
        doc,
        stackup_override={
            "board_thickness_mm": 2.0,
            "copper_thickness_mm": 0.105,
            "dielectric_gaps_mm": [1.79],
        },
    )
    st_ovr = stackup_parser.parse_stackup_from_board_file(board_ovr)
    assert math.isclose(st_ovr["board_thickness_mm"], 2.0)
    assert [c["thickness_mm"] for c in st_ovr["copper"]] == [0.105, 0.105]
    assert st_ovr["dielectric_gaps_mm"] == [1.79]


def test_pad_shapes_rotations_npth_and_custom_hittest():
    gm = get_geometry_mapper()

    # Chamfered rect with mirror=True and custom polygon pad
    doc = _make_sample_doc(layer_count=4)
    diamond_poly = Polygon2D(
        points=(
            Point2D(16.0, -20.0),
            Point2D(18.0, -22.0),
            Point2D(20.0, -20.0),
            Point2D(18.0, -18.0),
        )
    )
    extra_pads = doc.pads + (
        IPC2581Pad(
            component_ref="U1",
            pin="3",
            net_name="GND",
            layer_refs=("F.Cu",),
            x_mm=18.0,
            y_mm=-20.0,
            shape="POLYGON",
            width_mm=4.0,
            height_mm=4.0,
            custom_polygon=diamond_poly,
        ),
        IPC2581Pad(
            component_ref="U1",
            pin="4",
            net_name="GND",
            layer_refs=("F.Cu",),
            x_mm=12.0,
            y_mm=-20.0,
            shape="RECT_CHAMFER",
            width_mm=4.0,
            height_mm=4.0,
            chamfer_ratio=0.25,
            chamfer_positions=1,  # UL -> mirrored across X -> UR (2)
            mirror=True,
        ),
    )
    doc.pads = extra_pads
    board = adapt_document_to_board(doc)

    fps = {fp.GetReference(): fp for fp in board.Footprints()}
    u1_pads = {p.GetNumber(): p for p in fps["U1"].Pads()}
    j1_pads = {p.GetNumber(): p for p in fps["J1"].Pads()}

    # Rotated pad 4x6 rotated 90 deg -> bbox width=6mm, height=4mm
    p1 = u1_pads["1"]
    assert p1.GetPosition() == pcbnew_shim.VECTOR2I(25_000_000, 20_000_000)
    assert math.isclose(p1.GetOrientationDegrees(), 90.0)
    bb1 = p1.GetBoundingBox()
    assert bb1.GetWidth() == 6_000_000
    assert bb1.GetHeight() == 4_000_000

    # Bottom SMD pad maps exclusively to B_Cu
    p2 = u1_pads["2"]
    c_ids = [0, 1, 2, 31]
    assert gm.get_pad_copper_layer_indices(p2, c_ids) == [3]

    # Diamond custom polygon HitTest
    p3 = u1_pads["3"]
    assert p3.GetShape() == pcbnew_shim.PAD_SHAPE_CUSTOM
    assert p3.HitTest(pcbnew_shim.VECTOR2I(18_000_000, 20_000_000))
    assert not p3.HitTest(pcbnew_shim.VECTOR2I(16_100_000, 18_100_000))

    # Mirrored chamfered rect
    p4 = u1_pads["4"]
    assert p4.GetShape() == pcbnew_shim.PAD_SHAPE_CHAMFERED_RECT
    assert p4.GetChamferPositions() == 2

    # NPTH pad produces empty copper layers
    assert j1_pads["MH1"].GetAttribute() == pcbnew_shim.PAD_ATTRIB_NPTH
    assert gm.get_pad_copper_layer_indices(j1_pads["MH1"], c_ids) == []


def test_geometry_state_vias_arcs_zones_negative_plane_and_heatsink():
    gm = get_geometry_mapper()
    doc = _make_sample_doc(layer_count=4, negative_plane_layer=True)
    board = adapt_document_to_board(
        doc,
        heatsink_regions=[{"x_mm": 35.0, "y_mm": 25.0, "width_mm": 6.0, "height_mm": 6.0}],
    )

    # Confirm NPTH holes did NOT turn into vias (only V1 and V_BLIND)
    via_items = [t for t in board.Tracks() if "VIA" in str(type(t)).upper()]
    assert len(via_items) == 2

    copper_ids = [pcbnew_shim.F_Cu, pcbnew_shim.In1_Cu, pcbnew_shim.In2_Cu, pcbnew_shim.B_Cu]
    res = 0.5
    x_min, y_min = 10.0, 10.0
    rows, cols = 60, 80
    state = gm.build_geometry_state(
        board=board,
        copper_ids=copper_ids,
        rows=rows,
        cols=cols,
        x_min=x_min,
        y_min=y_min,
        res=res,
        settings={"use_heatsink": True},
    )

    def _cell(x_mm: float, y_mm: float):
        c = int((x_mm - x_min) / res)
        r = int((y_mm - y_min) / res)
        return r, c

    # 1. Arc on F.Cu: Y-up center (30, -20), radius 5, mid in Y-up at (33.536, -23.536) -> Y-down (33.536, 23.536)
    r_arc, c_arc = _cell(30.0 + 5.0 * math.cos(math.pi / 4.0), 20.0 + 5.0 * math.sin(math.pi / 4.0))
    assert state.copper_mask[0, r_arc, c_arc]

    # 2. Zone on B.Cu: filled at (15, 15), cutout hole empty at (31, 25)
    r_fill, c_fill = _cell(15.0, 15.0)
    r_hole, c_hole = _cell(31.0, 25.0)
    assert state.copper_mask[3, r_fill, c_fill]
    assert not state.copper_mask[3, r_hole, c_hole]

    # 3. Negative plane on In1.Cu: copper at (15, 15), anti-pad clearance empty at (20, 20)
    assert state.copper_mask[1, r_fill, c_fill]
    r_anti, c_anti = _cell(20.0, 20.0)
    assert not state.copper_mask[1, r_anti, c_anti]

    # 4. Blind via F.Cu -> In1.Cu produces via_map_3d with gap 0 enhanced and gap 2 unenhanced (except V1)
    assert state.via_map_3d is not None
    r_bv, c_bv = _cell(15.0, 25.0)
    assert state.via_map_3d[0, r_bv, c_bv] > 1.0
    assert state.via_map_3d[1, r_bv, c_bv] == pytest.approx(1.0)
    assert state.via_map_3d[2, r_bv, c_bv] == pytest.approx(1.0)

    # 5. NPTH mechanical hole at (14, 14) must have NO via enhancement
    r_npth, c_npth = _cell(14.0, 14.0)
    assert state.via_map_3d[0, r_npth, c_npth] == pytest.approx(1.0)

    # 6. Heatsink mask from both IPC-2581 Eco1 (20..30, 15..25) and programmatic rect (35..41, 25..31)
    r_hs1, c_hs1 = _cell(25.0, 20.0)
    r_hs2, c_hs2 = _cell(38.0, 28.0)
    r_nohs, c_nohs = _cell(12.0, 12.0)
    assert state.heatsink_mask[r_hs1, c_hs1]
    assert state.heatsink_mask[r_hs2, c_hs2]
    assert not state.heatsink_mask[r_nohs, c_nohs]


def test_negative_polarity_feature_on_positive_layer():
    gm = get_geometry_mapper()
    doc = _make_sample_doc(layer_count=2)
    # Add a negative-polarity trace & negative-polarity zone cutout on B.Cu ("BOTTOM")
    doc.zones = doc.zones + (
        IPC2581Zone(
            layer_ref="BOTTOM",
            polygon=Polygon2D(
                points=(
                    Point2D(15.0, -20.0),
                    Point2D(20.0, -20.0),
                    Point2D(20.0, -15.0),
                    Point2D(15.0, -15.0),
                )
            ),
            bbox=BoundingBox(15.0, -20.0, 20.0, -15.0),
            polarity="NEGATIVE",
        ),
    )
    board = adapt_document_to_board(doc)
    state = gm.build_geometry_state(
        board=board,
        copper_ids=[pcbnew_shim.F_Cu, pcbnew_shim.B_Cu],
        rows=60,
        cols=80,
        x_min=10.0,
        y_min=10.0,
        res=0.5,
        settings={},
    )
    # (17.5, 17.5) in Y-down corresponds to (17.5, -17.5) in Y-up -> cleared by NEGATIVE zone!
    r_clr = int((17.5 - 10.0) / 0.5)
    c_clr = int((17.5 - 10.0) / 0.5)
    assert not state.copper_mask[1, r_clr, c_clr]


def test_load_board_zip_and_headless_simulation(tmp_path: Path):
    from fixtures.ipc2581_samples import REV_C_MULTILAYER_XML

    zip_path = tmp_path / "board_bundle.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("board.xml", REV_C_MULTILAYER_XML)

    cvg_path = tmp_path / "board_bundle.cvg"
    cvg_path.write_text(REV_C_MULTILAYER_XML, encoding="utf-8")

    board = load_board(zip_path, force_shim=True)
    assert isinstance(board, IPC2581Board)
    assert board.GetFileName() == str(zip_path)

    # Also test pcbnew.LoadBoard dispatcher directly for .cvg
    import pcbnew
    board_cvg = pcbnew.LoadBoard(str(cvg_path))
    assert isinstance(board_cvg, IPC2581Board)

    hapi = get_headless_api()
    info = get_upstream_info()
    assert info["plugin_version"]
    assert info["capabilities"]["has_numpy"]

    summary = hapi.run_headless_simulation(
        str(zip_path),
        {
            "power_pads": {"U1.37": 2.5},
            "steady_state": True,
            "res": 1.0,
            "use_heatsink": True,
            "pad_sink_mode": "heatsink",
        },
        generate_plots=False,
        generate_html=False,
    )
    assert summary["status"] == "ok"
    assert summary["temperatures"]["max_c"] > 25.0
    assert summary["heatsink"]["enabled"] is True


def test_geometry_cache_key_invalidates_on_file_change(tmp_path: Path):
    from fixtures.ipc2581_samples import REV_C_MULTILAYER_XML
    from fabthermsim.upstream_bridge import get_upstream_module

    xml_copy = tmp_path / "mutable_board.xml"
    xml_copy.write_text(REV_C_MULTILAYER_XML, encoding="utf-8")

    wf = get_upstream_module("workflow")
    b1 = load_board(xml_copy, force_shim=True)
    fp1 = wf.stable_fingerprint((
        b1.GetFileName(),
        xml_copy.stat().st_size,
        xml_copy.stat().st_mtime_ns,
        len(b1.Tracks()),
    ))

    # Append a comment to mutate size + mtime
    xml_copy.write_text(REV_C_MULTILAYER_XML + "\n<!-- modified -->\n", encoding="utf-8")
    b2 = load_board(xml_copy, force_shim=True)
    fp2 = wf.stable_fingerprint((
        b2.GetFileName(),
        xml_copy.stat().st_size,
        xml_copy.stat().st_mtime_ns,
        len(b2.Tracks()),
    ))
    assert fp1 != fp2

    # Heatsink region change also changes board drawings count/bbox
    b3 = load_board(xml_copy, heatsink_regions=[(5.0, 5.0, 20.0, 20.0)], force_shim=True)
    assert len(b3.GetDrawings()) == len(b2.GetDrawings()) + 1
