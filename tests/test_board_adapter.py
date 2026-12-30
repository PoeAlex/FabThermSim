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

from fabthermsim import pcbnew_shim, upstream_bridge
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


def test_negative_plane_preserves_pth_pads_and_top_bottom_aliases():
    """Verify PTH pads are preserved on boards with negative internal planes and TOP/BOTTOM aliases resolve."""
    doc = _make_sample_doc(layer_count=4, negative_plane_layer=True)
    board = adapt_document_to_board(doc)

    fps = {fp.GetReference(): fp for fp in board.Footprints()}
    j1_pads = {p.GetNumber(): p for p in fps["J1"].Pads()}
    assert "1" in j1_pads
    p_pth = j1_pads["1"]
    assert p_pth.GetAttribute() == pcbnew_shim.PAD_ATTRIB_PTH
    # PTH pad must occupy positive copper layers (F.Cu, In2.Cu, B.Cu), skipping negative In1.Cu
    lset = p_pth.GetLayerSet()
    assert lset.Contains(pcbnew_shim.F_Cu)
    assert not lset.Contains(pcbnew_shim.In1_Cu)
    assert lset.Contains(pcbnew_shim.In2_Cu)
    assert lset.Contains(pcbnew_shim.B_Cu)

    # TOP / BOTTOM canonical aliases resolve even when layers are named Top Layer / Bottom Layer
    doc2 = _make_sample_doc(layer_count=2)
    doc2.stackup = IPC2581Stackup(
        name="Named2L",
        copper_layers=(
            IPC2581CopperLayer(order=0, name="Top Layer", thickness_mm=0.035, side="TOP"),
            IPC2581CopperLayer(order=1, name="Bottom Layer", thickness_mm=0.035, side="BOTTOM"),
        ),
        dielectric_layers=doc2.stackup.dielectric_layers,
        dielectric_gaps_mm=doc2.stackup.dielectric_gaps_mm,
        board_thickness_mm=doc2.stackup.board_thickness_mm,
    )
    board2 = adapt_document_to_board(doc2)
    assert board2.GetLayerID("TOP") == pcbnew_shim.F_Cu
    assert board2.GetLayerID("BOTTOM") == pcbnew_shim.B_Cu


def test_all_component_and_standalone_pads_available_for_selection(monkeypatch):
    """Ensure ThermalPlugin and BoardViewModel expose ICs, passives, testpoints, and standalone pads."""
    from types import SimpleNamespace
    from fabthermsim.board_view_model import BoardViewModel
    from fabthermsim.ipc2581 import parse_ipc2581_bytes
    from fabthermsim.upstream_bridge import get_thermal_plugin

    class _StubWxType:
        def __init__(self, *args, **kwargs):
            pass

    fake_wx = SimpleNamespace(
        Dialog=_StubWxType,
        Panel=_StubWxType,
        EVT_BUTTON=object(),
        EVT_CHOICE=object(),
        EVT_CHECKBOX=object(),
        EVT_CLOSE=object(),
        CallAfter=lambda fn, *a, **k: fn(*a, **k),
        MessageBox=lambda *a, **k: None,
        adv=SimpleNamespace(HyperlinkCtrl=_StubWxType),
    )
    monkeypatch.setitem(sys.modules, "wx", fake_wx)
    monkeypatch.setitem(sys.modules, "wx.adv", fake_wx.adv)
    for key in list(sys.modules):
        if key.endswith("gui_dialogs") or key.endswith("thermal_plugin"):
            sys.modules.pop(key, None)

    xml_text = """<?xml version="1.0" encoding="UTF-8"?>
    <IPC-2581 revision="B">
      <Content roleRef="Owner">
        <StepRef name="SEL_BOARD"/>
        <DictionaryStandard units="MILLIMETER">
          <EntryStandard id="PAD_IC"><RectCenter width="0.8" height="0.4"/></EntryStandard>
          <EntryStandard id="PAD_R"><RectCenter width="1.0" height="1.0"/></EntryStandard>
          <EntryStandard id="PAD_TP"><Circle diameter="1.0"/></EntryStandard>
        </DictionaryStandard>
      </Content>
      <Ecad name="Design">
        <CadHeader units="MILLIMETER"/>
        <CadData>
          <Layer name="Top Layer" layerFunction="CONDUCTOR" side="TOP"/>
          <Layer name="Bottom Layer" layerFunction="CONDUCTOR" side="BOTTOM"/>
          <Step name="SEL_BOARD" type="BOARD">
            <Package name="SOIC2">
              <Pin number="1" x="-1.0" y="0.0"><StandardPrimitiveRef id="PAD_IC"/></Pin>
              <Pin number="2" x="1.0" y="0.0"><StandardPrimitiveRef id="PAD_IC"/></Pin>
            </Package>
            <Component refDes="U1" packageRef="SOIC2" layerRef="TOP">
              <Location x="10.0" y="10.0"/>
            </Component>
            <Component refDes="R1" packageRef="RES" layerRef="BOTTOM">
              <Location x="20.0" y="10.0"/>
            </Component>
            <Component refDes="TP1" packageRef="TP" layerRef="TOP">
              <Location x="30.0" y="10.0"/>
            </Component>
            <LogicalNet name="VCC"><PinRef componentRef="U1" pin="1"/><PinRef componentRef="TP1" pin="1"/></LogicalNet>
            <LogicalNet name="OUT"><PinRef componentRef="U1" pin="2"/><PinRef componentRef="R1" pin="1"/></LogicalNet>
            <LayerFeature layerRef="Top Layer">
              <Set padUsage="TESTPOINT">
                <Pad><Location x="30.0" y="10.0"/><StandardPrimitiveRef id="PAD_TP"/><PinRef componentRef="TP1" pin="1"/></Pad>
              </Set>
              <Set net="VCC" padUsage="NONE">
                <!-- Standalone copper pad with no PinRef and no matching Package/Pin -->
                <Pad><Location x="35.0" y="10.0"/><StandardPrimitiveRef id="PAD_TP"/></Pad>
                <Pad><Location x="38.0" y="10.0"/><StandardPrimitiveRef id="PAD_TP"/></Pad>
              </Set>
            </LayerFeature>
            <LayerFeature layerRef="Bottom Layer">
              <Set padUsage="TOEPRINT">
                <Pad><Location x="20.0" y="10.0"/><StandardPrimitiveRef id="PAD_R"/><PinRef componentRef="R1" pin="1"/></Pad>
              </Set>
            </LayerFeature>
          </Step>
        </CadData>
      </Ecad>
    </IPC-2581>
    """
    doc = parse_ipc2581_bytes(xml_text.encode("utf-8"))
    board = adapt_document_to_board(doc)

    plugin = get_thermal_plugin().ThermalPlugin()
    plugin.defaults()
    plugin.copper_ids = list(board._copper_ids)
    descriptors = plugin._collect_board_pad_descriptors(board)
    names = {d["name"] for d in descriptors}

    assert "U1-1 [VCC]" in names
    assert "U1-2 [OUT]" in names
    assert "R1-1 [OUT]" in names
    assert "TP1-1 [VCC]" in names
    assert "_BOARD-PAD1 [VCC]" in names
    assert "_BOARD-PAD2 [VCC]" in names
    assert len(descriptors) == 6

    vm = BoardViewModel.from_board(board, board_pads=descriptors)
    assert len(vm.pads) == 6
    assert {"U1.1", "U1.2", "R1.1", "TP1.1"}.issubset({p.name for p in vm.pads})


def test_make_lset_kicad_swig_noarg_fallback():
    """Verify _make_lset handles KiCad SWIG LSET() that rejects Python lists."""
    from fabthermsim.board_adapter import _make_lset

    class _SwigLset:
        def __init__(self, *args):
            if args:
                raise TypeError("LSET() takes no arguments")
            self.layers = set()

        def AddLayer(self, lid: int) -> None:
            self.layers.add(int(lid))

        def Contains(self, lid: int) -> bool:
            return int(lid) in self.layers

    class _FakePcb:
        LSET = _SwigLset

    lset = _make_lset(_FakePcb(), [0, 1, 31])
    assert lset.Contains(0) and lset.Contains(1) and lset.Contains(31)


def test_polygon_heatsink_exact_scanline_physics_and_multilayer_maps(tmp_path):
    """L-shaped polygon heatsink must mask only the 3 L-arms, leaving the 4th quadrant False."""
    from fabthermsim.upstream_bridge import get_visualization

    doc = _make_sample_doc(layer_count=4)
    # Sample board spans X in [10, 50], Y-down in [10, 40].
    # Define an L-shaped polygon covering 3 quadrants of [12, 32] x [12, 32]:
    #   Q1 (top-left):     [12, 22] x [12, 22] -> True
    #   Q2 (top-right):    [22, 32] x [12, 22] -> True
    #   Q3 (bottom-left):  [12, 22] x [22, 32] -> True
    #   Q4 (bottom-right): [22, 32] x [22, 32] -> False (empty quadrant of bbox!)
    l_poly = [
        [12.0, 12.0],
        [32.0, 12.0],
        [32.0, 22.0],
        [22.0, 22.0],
        [22.0, 32.0],
        [12.0, 32.0],
    ]
    board = adapt_document_to_board(
        doc,
        heatsink_regions=[{"kind": "polygon", "points_mm": l_poly}],
    )
    assert any(getattr(d, "heatsink_polygon_mm", None) is not None for d in board.GetDrawings())

    # Invalid polygons must raise ValueError
    with pytest.raises(ValueError):
        board.add_heatsink_polygon([[0.0, 0.0], [5.0, 0.0]])
    with pytest.raises(ValueError):
        board.add_heatsink_polygon([[0.0, 0.0], [5.0, 0.0], [10.0, 0.0]])

    # Also test add_heatsink_region with rect + polygon forms
    board_mixed = adapt_document_to_board(doc)
    board_mixed.add_heatsink_region({"kind": "polygon", "points_mm": l_poly})
    board_mixed.add_heatsink_region({"x_mm": 35.0, "y_mm": 15.0, "width_mm": 6.0, "height_mm": 6.0})
    assert len(board_mixed.GetDrawings()) >= 2

    geom = get_geometry_mapper()
    hapi = get_headless_api()
    copper_ids, layer_names = hapi._detect_copper_layers(board)
    pads = [p for fp in board.Footprints() for p in fp.Pads()]

    x_min, y_min, res = 10.0, 10.0, 0.5
    rows, cols = 60, 80
    settings = {"use_heatsink": True, "area_mode": "full"}

    state = geom.build_geometry_state(
        board=board,
        copper_ids=copper_ids,
        rows=rows,
        cols=cols,
        x_min=x_min,
        y_min=y_min,
        res=res,
        settings=settings,
        pads_list=pads,
    )

    def _cell(x_mm: float, y_mm: float) -> bool:
        c = int((x_mm - x_min) / res)
        r = int((y_mm - y_min) / res)
        return bool(state.heatsink_mask[r, c])

    # 3 covered arms of the L are True
    assert _cell(17.25, 17.25) is True
    assert _cell(27.25, 17.25) is True
    assert _cell(17.25, 27.25) is True
    # Empty 4th quadrant of the L's bounding box MUST be False
    assert _cell(27.25, 27.25) is False
    # Outside bounding box is False
    assert _cell(40.25, 27.25) is False

    # Verify create_multilayer_maps produces identical exact polygon H_map
    _, _, H_map = geom.create_multilayer_maps(
        board=board,
        copper_ids=copper_ids,
        rows=rows,
        cols=cols,
        x_min=x_min,
        y_min=y_min,
        res=res,
        settings=settings,
        k_fr4=1.0,
        k_cu_layers=[100.0] * len(copper_ids),
        pads_list=pads,
    )
    np.testing.assert_array_equal(H_map > 0.0, state.heatsink_mask)

    # Verify mixed board preserves both polygon L-arms and rectangular heatsink
    state_mixed = geom.build_geometry_state(
        board=board_mixed,
        copper_ids=copper_ids,
        rows=rows,
        cols=cols,
        x_min=x_min,
        y_min=y_min,
        res=res,
        settings=settings,
        pads_list=pads,
    )
    r_q4, c_q4 = int((27.25 - y_min) / res), int((27.25 - x_min) / res)
    r_rect, c_rect = int((18.25 - y_min) / res), int((38.25 - x_min) / res)
    assert bool(state_mixed.heatsink_mask[r_q4, c_q4]) is False
    assert bool(state_mixed.heatsink_mask[r_rect, c_rect]) is True

    # Verify visualization.save_preview_image runs cleanly with polygon heatsink
    from types import SimpleNamespace

    vis = get_visualization()
    vis_settings = {"use_heatsink": True, "area_mode": "full", "res": 0.5}
    grid_spec = SimpleNamespace(
        actual_res_mm=res,
        x_min_mm=x_min,
        y_min_mm=y_min,
        rows=rows,
        cols=cols,
    )
    preview_path = vis.save_preview_image(
        board,
        copper_ids,
        board.GetBoundingBox(),
        pads,
        vis_settings,
        layer_names,
        board.get_stackup_info(),
        geom.get_pad_pixels,
        geom.create_multilayer_maps,
        lambda _b, cids, _si, _s: {"copper_thickness_mm_used": [0.035] * len(cids)},
        out_dir=str(tmp_path),
        open_file=False,
        geometry_state=state,
        grid_spec=grid_spec,
    )
    assert preview_path is not None and Path(preview_path).is_file()


def test_native_ipc2581_eco1_polygon_rasterized_exactly():
    """Native User.Eco1 polygon in IPC2581Document must not overfill its bounding box."""
    base = _make_sample_doc(layer_count=2)
    # L-shape in Y-up: X in [12, 32], Y in [-32, -12] -> Y-down: [12, 32] x [12, 32]
    # Empty 4th quadrant in Y-down is [22, 32] x [22, 32] (Y-up: [-32, -22])
    l_yup = Polygon2D(
        points=(
            Point2D(12.0, -12.0),
            Point2D(32.0, -12.0),
            Point2D(32.0, -22.0),
            Point2D(22.0, -22.0),
            Point2D(22.0, -32.0),
            Point2D(12.0, -32.0),
        )
    )
    doc = IPC2581Document(
        step_name=base.step_name,
        source_path=base.source_path,
        layers=base.layers,
        stackup=base.stackup,
        board_outline=base.board_outline,
        board_bbox=base.board_bbox,
        components=base.components,
        pads=base.pads,
        traces=base.traces,
        arcs=base.arcs,
        vias=base.vias,
        zones=base.zones,
        nets=base.nets,
        eco1_shapes=(
            IPC2581DocumentShape(
                layer_ref="User.Eco1",
                kind="POLYGON",
                bbox=BoundingBox(12.0, -32.0, 32.0, -12.0),
                polygon=l_yup,
                filled=True,
            ),
        ),
    )
    board = adapt_document_to_board(doc)
    geom = get_geometry_mapper()
    hapi = get_headless_api()
    copper_ids, _ = hapi._detect_copper_layers(board)
    state = geom.build_geometry_state(
        board=board,
        copper_ids=copper_ids,
        rows=60,
        cols=80,
        x_min=10.0,
        y_min=10.0,
        res=0.5,
        settings={"use_heatsink": True, "area_mode": "full"},
        pads_list=[],
    )
    assert bool(state.heatsink_mask[int((17.25 - 10.0) / 0.5), int((17.25 - 10.0) / 0.5)]) is True
    assert bool(state.heatsink_mask[int((17.25 - 10.0) / 0.5), int((27.25 - 10.0) / 0.5)]) is True
    assert bool(state.heatsink_mask[int((27.25 - 10.0) / 0.5), int((17.25 - 10.0) / 0.5)]) is True
    assert bool(state.heatsink_mask[int((27.25 - 10.0) / 0.5), int((27.25 - 10.0) / 0.5)]) is False


def _make_symmetric_2l_doc(*, pad_layer: str) -> IPC2581Document:
    """Create a symmetric 2-layer 24x24 mm IPC-2581 board with one SMD pad on ``pad_layer``."""
    return IPC2581Document(
        step_name="SYM_2L",
        source_path=None,
        layers={
            "F.Cu": IPC2581LayerDef(name="F.Cu", layer_function="CONDUCTOR", side="TOP", polarity="POSITIVE"),
            "B.Cu": IPC2581LayerDef(name="B.Cu", layer_function="CONDUCTOR", side="BOTTOM", polarity="POSITIVE"),
        },
        stackup=IPC2581Stackup(
            name="Stack2L",
            board_thickness_mm=1.0,
            overall_thickness_mm=1.0,
            copper_layers=(
                IPC2581CopperLayer(order=0, name="F.Cu", thickness_mm=0.035, side="TOP", polarity="POSITIVE"),
                IPC2581CopperLayer(order=1, name="B.Cu", thickness_mm=0.035, side="BOTTOM", polarity="POSITIVE"),
            ),
            dielectric_layers=(
                IPC2581DielectricLayer(order=0, name="DIEL", layer_type="core", thickness_mm=0.93, sequence=1),
            ),
            dielectric_gaps_mm=(0.93,),
        ),
        board_outline=Polygon2D(
            points=(Point2D(0.0, -24.0), Point2D(24.0, -24.0), Point2D(24.0, 0.0), Point2D(0.0, 0.0))
        ),
        board_bbox=BoundingBox(0.0, -24.0, 24.0, 0.0),
        components={
            "U1": IPC2581Component(
                refdes="U1",
                value="MOSFET",
                package_ref="SO8",
                layer_ref=pad_layer,
                x_mm=12.0,
                y_mm=-12.0,
                mirror=(pad_layer == "B.Cu"),
            )
        },
        pads=(
            IPC2581Pad(
                component_ref="U1",
                pin="1",
                net_name="HEAT",
                layer_refs=(pad_layer,),
                x_mm=12.0,
                y_mm=-12.0,
                shape="RECT",
                width_mm=4.0,
                height_mm=4.0,
                plating_status="NONE",
                usage="TOEPRINT",
            ),
        ),
        traces=(),
        arcs=(),
        vias=(),
        zones=(),
        nets={"HEAT": IPC2581Net(name="HEAT", net_code=1)},
    )


def test_board_heatsink_side_attribute_and_validation():
    """Verify IPC2581Board.heatsink_side defaults, constructor, setter, and validation."""
    doc = _make_symmetric_2l_doc(pad_layer="F.Cu")
    board_default = adapt_document_to_board(doc)
    assert board_default.heatsink_side == "bottom"

    board_top = adapt_document_to_board(doc, heatsink_side="TOP")
    assert board_top.heatsink_side == "top"

    board_default.heatsink_side = "top"
    assert board_default.heatsink_side == "top"

    with pytest.raises(ValueError):
        adapt_document_to_board(doc, heatsink_side="left")
    with pytest.raises(ValueError):
        board_default.heatsink_side = "sideways"


@pytest.mark.parametrize("compute_engine", ["fast_native", "legacy"])
@pytest.mark.parametrize("pad_sink_mode", ["fixed", "heatsink"])
@pytest.mark.parametrize("steady_state", [True, False])
def test_top_heatsink_exact_z_mirror_symmetry(
    compute_engine: str,
    pad_sink_mode: str,
    steady_state: bool,
):
    """Verify exact (<1e-4 C) Z-mirror physics parity for heatsink_side='top' vs 'bottom'."""
    l_poly = {
        "kind": "polygon",
        "points_mm": [
            [4.0, 4.0],
            [20.0, 4.0],
            [20.0, 14.0],
            [14.0, 14.0],
            [14.0, 20.0],
            [4.0, 20.0],
        ],
    }
    board_top_src = adapt_document_to_board(
        _make_symmetric_2l_doc(pad_layer="F.Cu"),
        heatsink_regions=[l_poly],
        heatsink_side="bottom",
    )
    board_bot_src = adapt_document_to_board(
        _make_symmetric_2l_doc(pad_layer="B.Cu"),
        heatsink_regions=[l_poly],
        heatsink_side="top",
    )

    hapi = get_headless_api()
    common_cfg = {
        "power_pads": [{"name": "U1.1", "power": 2.0}],
        "steady_state": steady_state,
        "time": 5.0,
        "amb": 25.0,
        "res": 1.0,
        "use_heatsink": True,
        "pad_sink_mode": pad_sink_mode,
        "pad_sink_temp_use_ambient": False,
        "pad_sink_temp_c": 30.0,
        "heatsink_rth_kw": 3.0,
        "heatsink_mass_g": 20.0,
        "pad_k": 3.0,
        "pad_th": 1.0,
        "pad_contact_factor": 0.4,
        "compute_engine": compute_engine,
    }

    res_bot_hs = hapi.run_headless_simulation(
        board_top_src,
        {**common_cfg, "h_conv": 10.0, "h_conv_bottom": 5.0, "heatsink_side": "bottom"},
        generate_plots=False,
        generate_html=False,
    )
    res_top_hs = hapi.run_headless_simulation(
        board_bot_src,
        {**common_cfg, "h_conv": 5.0, "h_conv_bottom": 10.0, "heatsink_side": "top"},
        generate_plots=False,
        generate_html=False,
    )

    assert res_bot_hs["status"] == "ok"
    assert res_top_hs["status"] == "ok"
    assert res_bot_hs["heatsink_side"] == "bottom"
    assert res_top_hs["heatsink_side"] == "top"
    assert res_top_hs["heatsink"]["side"] == "top"

    layers_1 = res_bot_hs["temperatures"]["layers"]
    layers_2 = res_top_hs["temperatures"]["layers"]
    assert [l["name"] for l in layers_1] == ["F.Cu", "B.Cu"]
    assert [l["name"] for l in layers_2] == ["F.Cu", "B.Cu"]

    # Case 2 F.Cu (top, cooled by top heatsink) == Case 1 B.Cu (bottom, cooled by bottom heatsink)
    assert layers_2[0]["max_c"] == pytest.approx(layers_1[1]["max_c"], abs=1e-4)
    assert layers_2[0]["mean_c"] == pytest.approx(layers_1[1]["mean_c"], abs=1e-4)
    assert layers_2[0]["min_c"] == pytest.approx(layers_1[1]["min_c"], abs=1e-4)

    # Case 2 B.Cu (bottom, heated pad) == Case 1 F.Cu (top, heated pad)
    assert layers_2[1]["max_c"] == pytest.approx(layers_1[0]["max_c"], abs=1e-4)
    assert layers_2[1]["mean_c"] == pytest.approx(layers_1[0]["mean_c"], abs=1e-4)
    assert layers_2[1]["min_c"] == pytest.approx(layers_1[0]["min_c"], abs=1e-4)

    # Pad R_th / Z_th metrics (including R_th,Top->Bot and R_th,TIM split) match
    rth_1 = res_bot_hs["pad_rth"][0]
    rth_2 = res_top_hs["pad_rth"][0]
    assert rth_2["t_avg_c"] == pytest.approx(rth_1["t_avg_c"], abs=1e-4)
    assert rth_2["t_max_c"] == pytest.approx(rth_1["t_max_c"], abs=1e-4)
    assert rth_2["rth_top_to_bottom_k_w"] == pytest.approx(rth_1["rth_top_to_bottom_k_w"], abs=1e-4)
    assert rth_2["rth_tim_k_w"] == pytest.approx(rth_1["rth_tim_k_w"], abs=1e-4)

    if pad_sink_mode == "heatsink":
        assert res_top_hs["heatsink"]["temp_c"] == pytest.approx(
            res_bot_hs["heatsink"]["temp_c"], abs=1e-4
        )


def test_duplicate_ipc2581_vias_do_not_halve_electrical_via_current():
    """Duplicate via records in IPC-2581 must not double-count via_g_map or halve reported via current."""
    import numpy as np
    from fabthermsim.ipc2581 import parse_ipc2581_bytes
    from fabthermsim.upstream_bridge import get_upstream_module

    es = get_upstream_module("electrical_solver")

    # Two source pads on F.Cu (no top zone), 6 vias (2 on pad1, 4 on pad2) to In1.Cu plane,
    # and a sink pad on In1.Cu. Each via is emitted in BOTH PadstackInstance AND DRILL Hole.
    via_coords = [
        (4.6, 3.55), (5.4, 3.55),
        (4.6, 4.45), (5.4, 4.45),
        (4.6, 5.55), (5.4, 5.55),
    ]
    padstack_instances = "\n".join(
        f'<PadstackInstance padstackDefRef="PS_VIA" net="NET1" padUsage="VIA"><Location x="{vx}" y="{vy}"/></PadstackInstance>'
        for vx, vy in via_coords
    )
    drill_holes = "\n".join(
        f'<Hole name="V{i}" diameter="0.3" platingStatus="VIA" x="{vx}" y="{vy}"/>'
        for i, (vx, vy) in enumerate(via_coords)
    )

    xml_text = f"""<?xml version="1.0" encoding="UTF-8"?>
    <IPC-2581 revision="C">
      <Content roleRef="Owner">
        <StepRef name="PCB"/>
        <DictionaryStandard units="MILLIMETER">
          <EntryStandard id="VIA_CIR"><Circle diameter="0.6"/></EntryStandard>
          <EntryStandard id="SRC_RECT"><RectCenter width="2.0" height="0.9"/></EntryStandard>
          <EntryStandard id="SINK_RECT"><RectCenter width="1.0" height="4.0"/></EntryStandard>
        </DictionaryStandard>
      </Content>
      <Ecad name="E">
        <CadHeader units="MILLIMETER"/>
        <CadData>
          <Layer name="F.Cu" layerFunction="CONDUCTOR" side="TOP"/>
          <Layer name="In1.Cu" layerFunction="CONDUCTOR" side="INTERNAL"/>
          <Layer name="DRILL" layerFunction="DRILL" side="ALL"/>
          <Stackup name="S">
            <StackupGroup name="G">
              <StackupLayer layerOrDielectricRef="F.Cu" thickness="0.035"/>
              <StackupLayer layerOrDielectricRef="D1" thickness="0.2"/>
              <StackupLayer layerOrDielectricRef="In1.Cu" thickness="0.035"/>
            </StackupGroup>
          </Stackup>
          <Step name="PCB" type="BOARD">
            <Package name="PKG_SRC">
              <Pin number="1"><Location x="0" y="0"/></Pin>
              <Pin number="2"><Location x="0" y="2.0"/></Pin>
            </Package>
            <Package name="PKG_SINK">
              <Pin number="1"><Location x="0" y="0"/></Pin>
            </Package>
            <Component refDes="U1" packageRef="PKG_SRC" layerRef="F.Cu"><Location x="5.0" y="3.0"/></Component>
            <Component refDes="J1" packageRef="PKG_SINK" layerRef="In1.Cu"><Location x="9.0" y="4.0"/></Component>
            <LogicalNet name="NET1">
              <PinRef componentRef="U1" pin="1"/>
              <PinRef componentRef="U1" pin="2"/>
              <PinRef componentRef="J1" pin="1"/>
            </LogicalNet>
            <PadstackDef name="PS_SRC">
              <PadstackPadDef layerRef="F.Cu" padUse="TOEPRINT"><StandardPrimitiveRef id="SRC_RECT"/></PadstackPadDef>
            </PadstackDef>
            <PadstackDef name="PS_SINK">
              <PadstackPadDef layerRef="In1.Cu" padUse="TOEPRINT"><StandardPrimitiveRef id="SINK_RECT"/></PadstackPadDef>
            </PadstackDef>
            <PadstackDef name="PS_VIA">
              <PadstackHoleDef diameter="0.3" platingStatus="VIA"/>
              <PadstackPadDef layerRef="F.Cu" padUse="VIA"><StandardPrimitiveRef id="VIA_CIR"/></PadstackPadDef>
              <PadstackPadDef layerRef="In1.Cu" padUse="VIA"><StandardPrimitiveRef id="VIA_CIR"/></PadstackPadDef>
            </PadstackDef>
            <PadstackInstance padstackDefRef="PS_SRC" net="NET1" padUsage="TOEPRINT">
              <Location x="5.0" y="3.0"/><PinRef componentRef="U1" pin="1"/>
            </PadstackInstance>
            <PadstackInstance padstackDefRef="PS_SRC" net="NET1" padUsage="TOEPRINT">
              <Location x="5.0" y="5.0"/><PinRef componentRef="U1" pin="2"/>
            </PadstackInstance>
            <PadstackInstance padstackDefRef="PS_SINK" net="NET1" padUsage="TOEPRINT">
              <Location x="9.0" y="4.0"/><PinRef componentRef="J1" pin="1"/>
            </PadstackInstance>
            {padstack_instances}
            <LayerFeature layerRef="DRILL">
              <Set>{drill_holes}</Set>
            </LayerFeature>
            <LayerFeature layerRef="In1.Cu">
              <Set net="NET1">
                <Features>
                  <Contour>
                    <Polygon>
                      <PolyBegin x="2.0" y="1.0"/>
                      <PolyStepSegment x="10.0" y="1.0"/>
                      <PolyStepSegment x="10.0" y="8.0"/>
                      <PolyStepSegment x="2.0" y="8.0"/>
                      <PolyStepSegment x="2.0" y="1.0"/>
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
    doc = parse_ipc2581_bytes(xml_text.encode("utf-8"))
    assert len(doc.vias) == 6

    board = adapt_document_to_board(doc)
    pads = {f"{fp.GetReference()}.{p.GetNumber()}": p for fp in board.Footprints() for p in fp.Pads()}
    src_p1 = pads["U1.1"]
    src_p2 = pads["U1.2"]
    sink_p = pads["J1.1"]

    cfg = es.ElectricalConfig(
        copper_ids=[0, 31],
        rows=200,
        cols=240,
        x_min=0.0,
        y_min=-10.0,
        res=0.05,
        t_cu=np.array([35e-6, 35e-6]),
        gap_m=[0.2e-3],
        equipotential_pads=True,
    )
    buses = [
        es.EquipotentialBus(
            name="SRC",
            net_name="NET1",
            net_code=1,
            pads=[(src_p1, "U1.1"), (src_p2, "U1.2")],
            total_current_a=18.0,
        )
    ]
    terms = [
        es.CurrentTerminal(sink_p, "J1.1", "NET1", 1, -18.0),
    ]
    res = es.solve_electrical_heating(board, terms, cfg, equipotential_buses=buses)
    assert res.valid, res.errors
    summary = res.net_summaries[0]
    assert len(summary.top_vias) == 6
    assert sum(v.current_a for v in summary.top_vias) == pytest.approx(18.0, rel=1e-3)


@pytest.mark.parametrize("steady_state", [True, False])
def test_top_heatsink_indexed_grid_vias_and_junction_z_mirror_symmetry(
    tmp_path: Path,
    steady_state: bool,
):
    """Verify Z-mirror parity for ``heatsink_side='top'`` with indexed_grid, blind vias, and R_th,jc."""
    hapi = upstream_bridge.get_headless_api()

    def _build_4l_doc(mirrored: bool) -> IPC2581Document:
        cu_specs = [
            ("F.Cu", 0.070, "TOP"),
            ("In1.Cu", 0.035, "INTERNAL"),
            ("In2.Cu", 0.035, "INTERNAL"),
            ("B.Cu", 0.035, "BOTTOM"),
        ]
        gaps = (0.20, 0.80, 0.30)
        if mirrored:
            cu_specs = [
                ("F.Cu", 0.035, "TOP"),
                ("In1.Cu", 0.035, "INTERNAL"),
                ("In2.Cu", 0.035, "INTERNAL"),
                ("B.Cu", 0.070, "BOTTOM"),
            ]
            gaps = tuple(reversed(gaps))

        pad_layer = "B.Cu" if mirrored else "F.Cu"
        via_layers = ("In2.Cu", "B.Cu") if mirrored else ("F.Cu", "In1.Cu")
        trace_layer = "B.Cu" if mirrored else "F.Cu"

        return IPC2581Document(
            revision="C",
            units_original="MILLIMETER",
            step_name="INDEXED_Z_MIRROR",
            stackup=IPC2581Stackup(
                name="4L",
                copper_layers=tuple(
                    IPC2581CopperLayer(order=i, name=nm, thickness_mm=th, side=side)
                    for i, (nm, th, side) in enumerate(cu_specs)
                ),
                dielectric_layers=tuple(
                    IPC2581DielectricLayer(
                        order=i,
                        name=f"D{i + 1}",
                        layer_type="core" if i == 1 else "prepreg",
                        thickness_mm=g,
                        sequence=2 * i + 2,
                    )
                    for i, g in enumerate(gaps)
                ),
                dielectric_gaps_mm=gaps,
                board_thickness_mm=sum(gaps) + sum(th for _, th, _ in cu_specs),
            ),
            layers={
                nm: IPC2581LayerDef(name=nm, layer_function="CONDUCTOR", side=side)
                for nm, _, side in cu_specs
            },
            board_outline=Polygon2D(
                points=(
                    Point2D(0.0, -24.0),
                    Point2D(24.0, -24.0),
                    Point2D(24.0, 0.0),
                    Point2D(0.0, 0.0),
                )
            ),
            board_bbox=BoundingBox(0.0, -24.0, 24.0, 0.0),
            components={
                "U1": IPC2581Component(
                    refdes="U1",
                    value="FET",
                    package_ref="SO8",
                    layer_ref=pad_layer,
                    x_mm=12.0,
                    y_mm=-12.0,
                ),
            },
            pads=(
                IPC2581Pad(
                    component_ref="U1",
                    pin="1",
                    net_name="PWR",
                    layer_refs=(pad_layer,),
                    x_mm=12.0,
                    y_mm=-12.0,
                    shape="RECT_CENTER",
                    width_mm=4.0,
                    height_mm=4.0,
                ),
            ),
            # Narrow trace triggers trace_fraction -> simple_grid=False -> use_indexed=True
            traces=(
                IPC2581Trace(
                    layer_ref=trace_layer,
                    start=Point2D(3.0, -12.0),
                    end=Point2D(21.0, -12.0),
                    width_mm=0.2,
                    net_name="PWR",
                ),
            ),
            # Blind via populates _barrels
            vias=(
                IPC2581ViaOrHole(
                    name="BV1",
                    x_mm=10.5,
                    y_mm=-12.0,
                    drill_x_mm=0.3,
                    drill_y_mm=0.3,
                    outer_diameter_mm=0.6,
                    plating_status="VIA",
                    layer_refs=via_layers,
                    net_name="PWR",
                ),
            ),
            eco1_shapes=(
                IPC2581DocumentShape(
                    layer_ref="User.Eco1",
                    kind="RECT",
                    bbox=BoundingBox(4.0, -20.0, 20.0, -4.0),
                    filled=True,
                ),
            ),
            nets={"PWR": IPC2581Net(name="PWR", net_code=1)},
        )

    base_cfg = {
        "power_pads": [
            {
                "ref": "U1",
                "pad": "1",
                "name": "U1.1",
                "power": 2.5,
                "rth_jc_k_w": 5.0,
                **({} if steady_state else {"junction_capacity_j_k": 0.05}),
            }
        ],
        "steady_state": steady_state,
        "time": 1.0,
        "time_stepping": "uniform",
        "res": 0.5,
        "amb": 25.0,
        "h_conv": 12.0,
        "h_conv_bottom": 6.0,
        "use_heatsink": True,
        "pad_sink_mode": "heatsink",
        "heatsink_rth_kw": 2.0,
        "heatsink_mass_g": 20.0,
        "pad_k": 3.0,
        "pad_th": 0.5,
        "compute_engine": "fast_native",
    }

    doc_orig = _build_4l_doc(mirrored=False)
    doc_mirrored = _build_4l_doc(mirrored=True)

    board_top = adapt_document_to_board(doc_orig, heatsink_side="top")
    res_top = hapi.run_headless_simulation(
        board_top,
        {**base_cfg, "heatsink_side": "top"},
        out_dir=tmp_path / f"top_{steady_state}",
        generate_plots=False,
        generate_html=False,
    )

    # Mirrored twin has bottom-side heatsink and swapped h_conv / h_conv_bottom
    board_bot_mirror = adapt_document_to_board(doc_mirrored, heatsink_side="bottom")
    res_bot_mirror = hapi.run_headless_simulation(
        board_bot_mirror,
        {
            **base_cfg,
            "heatsink_side": "bottom",
            "h_conv": 6.0,
            "h_conv_bottom": 12.0,
        },
        out_dir=tmp_path / f"bot_mirror_{steady_state}",
        generate_plots=False,
        generate_html=False,
    )

    assert res_top["status"] == "ok"
    assert res_bot_mirror["status"] == "ok"
    assert res_top["temperatures"]["max_c"] == pytest.approx(
        res_bot_mirror["temperatures"]["max_c"], abs=1e-3
    )
    assert res_top["temperatures"]["mean_c"] == pytest.approx(
        res_bot_mirror["temperatures"]["mean_c"], abs=1e-3
    )

    layers_top = res_top["temperatures"]["layers"]
    layers_bot = res_bot_mirror["temperatures"]["layers"]
    for i in range(4):
        assert layers_top[i]["max_c"] == pytest.approx(layers_bot[3 - i]["max_c"], abs=1e-3)
        assert layers_top[i]["mean_c"] == pytest.approx(layers_bot[3 - i]["mean_c"], abs=1e-3)

    ps_top = res_top["pad_rth"][0]
    ps_bot = res_bot_mirror["pad_rth"][0]
    assert ps_top["t_j_c"] == pytest.approx(ps_bot["t_j_c"], abs=1e-3)
    if not steady_state:
        assert ps_top["peak_t_j_c"] == pytest.approx(ps_bot["peak_t_j_c"], abs=1e-3)

    # Sanity check: on the original board (pad on F.Cu), top heatsink must be cooler than bottom heatsink
    board_bot_orig = adapt_document_to_board(doc_orig, heatsink_side="bottom")
    res_bot_orig = hapi.run_headless_simulation(
        board_bot_orig,
        {**base_cfg, "heatsink_side": "bottom"},
        out_dir=tmp_path / f"bot_orig_{steady_state}",
        generate_plots=False,
        generate_html=False,
    )
    assert res_bot_orig["status"] == "ok"
    assert res_top["temperatures"]["max_c"] < res_bot_orig["temperatures"]["max_c"] - 5.0


def test_ipc2581_board_polygon_outline_and_cutout_subcell_fraction(tmp_path: Path):
    """Verify ``IPC2581Board.GetBoardPolygonOutlines`` feeds sub-cell outlines and cutouts to upstream."""
    pcb = pcbnew_shim.ensure_pcbnew_shim(force=True)
    gm = upstream_bridge.get_geometry_mapper()
    hapi = upstream_bridge.get_headless_api()

    # L-shaped board: 30x30 mm minus top-right 10x10 mm notch, plus an interior 6x6 mm cutout
    outline = Polygon2D(
        points=(
            Point2D(0.0, -30.0),
            Point2D(30.0, -30.0),
            Point2D(30.0, -10.0),
            Point2D(20.0, -10.0),
            Point2D(20.0, 0.0),
            Point2D(0.0, 0.0),
        ),
        cutouts=(
            (
                Point2D(6.0, -24.0),
                Point2D(12.0, -24.0),
                Point2D(12.0, -18.0),
                Point2D(6.0, -18.0),
            ),
        ),
    )
    doc = IPC2581Document(
        revision="C",
        units_original="MILLIMETER",
        step_name="L_CUTOUT",
        stackup=IPC2581Stackup(
            name="2L",
            copper_layers=(
                IPC2581CopperLayer(order=0, name="F.Cu", thickness_mm=0.035, side="TOP"),
                IPC2581CopperLayer(order=1, name="B.Cu", thickness_mm=0.035, side="BOTTOM"),
            ),
            dielectric_layers=(
                IPC2581DielectricLayer(order=0, name="CORE", layer_type="core", thickness_mm=1.53, sequence=1),
            ),
            dielectric_gaps_mm=(1.53,),
            board_thickness_mm=1.60,
        ),
        layers={
            "F.Cu": IPC2581LayerDef(name="F.Cu", layer_function="CONDUCTOR", side="TOP"),
            "B.Cu": IPC2581LayerDef(name="B.Cu", layer_function="CONDUCTOR", side="BOTTOM"),
        },
        board_outline=outline,
        board_bbox=BoundingBox(0.0, -30.0, 30.0, 0.0),
        components={
            "U1": IPC2581Component(refdes="U1", value="IC", package_ref="SO8", layer_ref="F.Cu", x_mm=10.0, y_mm=-10.0),
        },
        pads=(
            IPC2581Pad(
                component_ref="U1",
                pin="1",
                net_name="VCC",
                layer_refs=("F.Cu",),
                x_mm=10.0,
                y_mm=-10.0,
                shape="RECT_CENTER",
                width_mm=3.0,
                height_mm=3.0,
            ),
        ),
        nets={"VCC": IPC2581Net(name="VCC", net_code=1)},
    )

    board = adapt_document_to_board(doc)
    poly_set = pcb.SHAPE_POLY_SET()
    assert board.GetBoardPolygonOutlines(poly_set) is True
    assert poly_set.OutlineCount() == 1
    assert poly_set.HoleCount(0) == 1

    copper_ids, _ = hapi._detect_copper_layers(board)
    state = gm.build_geometry_state(
        board=board,
        copper_ids=copper_ids,
        rows=30,
        cols=30,
        x_min=0.0,
        y_min=0.0,
        res=1.0,
        settings={},
        pads_list=[],
    )
    assert state.board_fraction is not None
    # Y-down: y in [0, 30]. Notch is x in [20, 30], y in [0, 10] -> row=5, col=25 must be void (0.0)
    assert state.board_fraction[5, 25] == pytest.approx(0.0)
    # Interior cutout is x in [6, 12], y in [18, 24] -> row=21, col=9 must be void (0.0)
    assert state.board_fraction[21, 9] == pytest.approx(0.0)
    # Solid PCB interior at x=10, y=10 -> row=10, col=10 must be 1.0
    assert state.board_fraction[10, 10] == pytest.approx(1.0)

    res = hapi.run_headless_simulation(
        board,
        {"power_pads": {"U1.1": 1.0}, "steady_state": True, "res": 1.0},
        out_dir=tmp_path / "l_cutout_out",
        generate_plots=False,
        generate_html=False,
    )
    assert res["status"] == "ok"
    assert res["temperatures"]["max_c"] > 25.0


def test_polygon_and_rect_heatsink_with_board_outline_and_report_version(tmp_path: Path):
    """Regression: polygon+rect heatsinks with float32 board_fraction must not raise bitwise_or,
    and generated HTML reports + summaries must include the FabThermSim tool version.
    """
    import json
    import fabthermsim

    pcbnew_shim.ensure_pcbnew_shim(force=True)
    gm = upstream_bridge.get_geometry_mapper()
    hapi = upstream_bridge.get_headless_api()

    # L-shaped board: 30x30 mm minus top-right 10x10 mm notch, plus an interior 6x6 mm cutout
    outline = Polygon2D(
        points=(
            Point2D(0.0, -30.0),
            Point2D(30.0, -30.0),
            Point2D(30.0, -10.0),
            Point2D(20.0, -10.0),
            Point2D(20.0, 0.0),
            Point2D(0.0, 0.0),
        ),
        cutouts=(
            (
                Point2D(6.0, -24.0),
                Point2D(12.0, -24.0),
                Point2D(12.0, -18.0),
                Point2D(6.0, -18.0),
            ),
        ),
    )
    doc = IPC2581Document(
        revision="C",
        units_original="MILLIMETER",
        step_name="L_CUTOUT_HS",
        stackup=IPC2581Stackup(
            name="2L",
            copper_layers=(
                IPC2581CopperLayer(order=0, name="F.Cu", thickness_mm=0.035, side="TOP"),
                IPC2581CopperLayer(order=1, name="B.Cu", thickness_mm=0.035, side="BOTTOM"),
            ),
            dielectric_layers=(
                IPC2581DielectricLayer(order=0, name="CORE", layer_type="core", thickness_mm=1.53, sequence=1),
            ),
            dielectric_gaps_mm=(1.53,),
            board_thickness_mm=1.60,
        ),
        layers={
            "F.Cu": IPC2581LayerDef(name="F.Cu", layer_function="CONDUCTOR", side="TOP"),
            "B.Cu": IPC2581LayerDef(name="B.Cu", layer_function="CONDUCTOR", side="BOTTOM"),
        },
        board_outline=outline,
        board_bbox=BoundingBox(0.0, -30.0, 30.0, 0.0),
        components={
            "U1": IPC2581Component(refdes="U1", value="IC", package_ref="SO8", layer_ref="F.Cu", x_mm=10.0, y_mm=-10.0),
        },
        pads=(
            IPC2581Pad(
                component_ref="U1",
                pin="1",
                net_name="VCC",
                layer_refs=("F.Cu",),
                x_mm=10.0,
                y_mm=-10.0,
                shape="RECT_CENTER",
                width_mm=3.0,
                height_mm=3.0,
            ),
        ),
        nets={"VCC": IPC2581Net(name="VCC", net_code=1)},
    )

    board = adapt_document_to_board(doc)
    # Polygon heatsink covering both solid PCB (x in [2,16], y in [16,28]) and the interior cutout (x in [6,12], y in [18,24])
    board.add_heatsink_polygon([(2.0, 16.0), (16.0, 16.0), (16.0, 28.0), (2.0, 28.0)])
    # Also add a polygon overlapping the top-right notch (x in [16,28], y in [2,12])
    board.add_heatsink_polygon([(16.0, 2.0), (28.0, 2.0), (28.0, 12.0), (16.0, 12.0)])
    # Rectangular heatsink on solid PCB interior (x in [2,10], y in [2,10])
    board.add_heatsink_region(2.0, 2.0, 8.0, 8.0)

    copper_ids, _ = hapi._detect_copper_layers(board)
    state = gm.build_geometry_state(
        board=board,
        copper_ids=copper_ids,
        rows=30,
        cols=30,
        x_min=0.0,
        y_min=0.0,
        res=1.0,
        settings={"use_heatsink": True},
        pads_list=[],
    )
    assert state.board_fraction is not None
    # Polygon heatsink inside solid PCB (x=4, y=20 -> row=20, col=4)
    assert state.heatsink_mask[20, 4] > 0.0
    # Rectangular heatsink inside solid PCB (x=5, y=5 -> row=5, col=5)
    assert state.heatsink_mask[5, 5] > 0.0
    # Interior cutout overlapped by polygon heatsink (x=9, y=21 -> row=21, col=9) must be clipped to 0
    assert state.heatsink_mask[21, 9] == pytest.approx(0.0)
    # Top-right notch overlapped by polygon heatsink (x=25, y=5 -> row=5, col=25) must be clipped to 0
    assert state.heatsink_mask[5, 25] == pytest.approx(0.0)
    # Every cell must stay clipped to board_fraction
    assert np.all(state.heatsink_mask <= state.board_fraction + 1e-6)

    out_dir = tmp_path / "l_cutout_hs_out"
    res = hapi.run_headless_simulation(
        board,
        {"power_pads": {"U1.1": 1.0}, "steady_state": True, "use_heatsink": True, "res": 1.0},
        out_dir=out_dir,
        generate_plots=False,
        generate_html=True,
    )
    assert res["status"] == "ok"
    assert res["fabthermsim_version"] == fabthermsim.__version__

    summary_data = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary_data["fabthermsim_version"] == fabthermsim.__version__

    report_html = (out_dir / "thermal_report.html").read_text(encoding="utf-8")
    expected_ver = f"FabThermSim v{fabthermsim.__version__}"
    assert f"<span class='pill pill--accent'>{expected_ver}" in report_html
    assert f"<strong>Tool:</strong> {expected_ver}" in report_html




