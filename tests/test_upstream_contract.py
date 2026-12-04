"""Upstream contract test suite for ``upstream/KiCad_Thermal_Sim``.

Run automatically by ``scripts/sync_upstream.py`` after pulling new upstream
releases to detect breaking API changes, new ``pcbnew`` symbol requirements,
or adapter incompatibilities before shipping.
"""

from __future__ import annotations

import ast
import importlib
import importlib.machinery
import inspect
import math
import os
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from fabthermsim import pcbnew_shim
from fabthermsim.board_adapter import (
    FOOTPRINT,
    IPC2581Board,
    PAD,
    PCB_ARC,
    PCB_SHAPE,
    PCB_TRACK,
    PCB_VIA,
    ZONE,
    adapt_document_to_board,
)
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
)
from fabthermsim.upstream_bridge import (
    get_capabilities,
    get_electrical_solver,
    get_geometry_mapper,
    get_headless_api,
    get_native_core,
    get_simulation_core,
    get_stackup_parser,
    get_thermal_plugin,
    get_thermal_report,
    get_upstream_dir,
    get_upstream_module,
    get_visualization,
    init_upstream,
)


@pytest.fixture(autouse=True)
def _force_shim():
    """Verify upstream contract under pure standalone pcbnew_shim."""
    prev = sys.modules.get("pcbnew")
    pcbnew_shim.ensure_pcbnew_shim(force=True)
    try:
        yield
    finally:
        if prev is not None and not getattr(prev, "_is_fabthermsim_shim", False):
            sys.modules["pcbnew"] = prev


def test_upstream_modules_import_and_versions():
    upstream_dir = get_upstream_dir()
    assert upstream_dir.is_dir(), f"Missing upstream submodule at {upstream_dir}"

    for mod_name in (
        "capabilities",
        "native_core",
        "stackup_parser",
        "geometry_mapper",
        "electrical_solver",
        "simulation_core",
        "thermal_solver",
        "visualization",
        "thermal_report",
        "workflow",
        "pwl_parser",
        "headless_api",
    ):
        mod = get_upstream_module(mod_name)
        assert mod is not None

    hapi = get_headless_api()
    assert hasattr(hapi, "PLUGIN_VERSION")
    assert hasattr(hapi, "SCHEMA_VERSION")


def test_native_core_capabilities_contract():
    caps = get_capabilities()
    native = get_native_core()
    assert getattr(caps, "HAS_NUMPY", False) is True
    assert isinstance(getattr(caps, "HAS_SCIPY", False), bool)
    assert getattr(caps, "HAS_MATPLOTLIB", False) is True
    assert getattr(caps, "HAS_NATIVE_CORE", False) is True
    assert getattr(caps, "HAS_NATIVE_MG", False) is True
    assert getattr(caps, "HAS_NATIVE_COMPACT", False) is True
    assert getattr(caps, "HAS_NATIVE_PCG", False) is True
    assert getattr(native, "NATIVE_CORE", None) is not None
    assert int(native.NATIVE_CORE.version) >= 4


def test_upstream_function_signatures_contract():
    hapi = get_headless_api()
    gm = get_geometry_mapper()
    es = get_electrical_solver()
    sc = get_simulation_core()
    sp = get_stackup_parser()
    wf = get_upstream_module("workflow")
    vis = get_visualization()
    rep = get_thermal_report()

    # headless_api
    for fn_name in (
        "inspect_board",
        "validate_job",
        "run_headless_simulation",
        "run_parameter_sweep",
        "compare_runs",
    ):
        assert callable(getattr(hapi, fn_name))

    assert "board_or_path" in inspect.signature(hapi.inspect_board).parameters
    assert "job_config" in inspect.signature(hapi.validate_job).parameters
    run_params = inspect.signature(hapi.run_headless_simulation).parameters
    for p in ("board_or_path", "job_config", "out_dir", "generate_plots", "generate_html"):
        assert p in run_params

    # geometry_mapper
    gm_params = inspect.signature(gm.build_geometry_state).parameters
    for p in ("board", "copper_ids", "rows", "cols", "x_min", "y_min", "res", "settings", "pads_list"):
        assert p in gm_params
    assert callable(gm.get_pad_grid_mask)
    assert callable(gm.get_pad_copper_layer_indices)
    assert callable(gm.get_pad_primary_layer_id)

    # electrical_solver
    es_params = inspect.signature(es.solve_electrical_heating).parameters
    for p in ("board", "terminals", "config", "equipotential_buses"):
        assert p in es_params
    assert hasattr(es, "CurrentTerminal")
    assert hasattr(es, "ElectricalConfig")

    # simulation_core & stackup_parser
    assert callable(sc.derive_stackup_thicknesses)
    assert "board" in inspect.signature(sp.parse_stackup_from_board_file).parameters

    # workflow, visualization, thermal_report
    assert hasattr(wf, "GeometryCache")
    assert hasattr(wf, "BoardSnapshot")
    assert hasattr(wf, "geometry_cache_key")
    assert callable(vis.save_preview_image)
    assert callable(vis.save_joule_loss_map)
    assert callable(vis.save_current_density_map)
    assert callable(vis.show_results_top_bot)
    assert callable(rep.write_html_report)


def test_pcbnew_shim_covers_all_upstream_runtime_symbols():
    """Inspect upstream AST for every ``pcbnew.<attr>`` attribute access."""
    upstream_dir = get_upstream_dir()
    shim_mod = sys.modules["pcbnew"]

    # Non-runtime or optional symbols (e.g. plugin ActionPlugin / real KiCad only)
    ignored_attrs = {"GetBuildVersion"}

    used_attrs = set()
    for py_file in sorted(upstream_dir.glob("*.py")):
        if py_file.name.startswith("benchmark_"):
            continue
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == "pcbnew"
            ):
                used_attrs.add(node.attr)

    missing = sorted(
        attr for attr in used_attrs
        if attr not in ignored_attrs and not hasattr(shim_mod, attr)
    )
    assert not missing, f"pcbnew_shim is missing symbols used by upstream: {missing}"


def test_board_adapter_duck_typing_and_end_to_end_contract(tmp_path: Path):
    """Run a full thermal + DC-current + preview + HTML report workflow via upstream."""
    doc = IPC2581Document(
        revision="C",
        units_original="MILLIMETER",
        step_name="CONTRACT",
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
        board_outline=Polygon2D(
            points=(
                Point2D(0.0, -30.0),
                Point2D(40.0, -30.0),
                Point2D(40.0, 0.0),
                Point2D(0.0, 0.0),
            )
        ),
        board_bbox=BoundingBox(0.0, -30.0, 40.0, 0.0),
        components={
            "U1": IPC2581Component(refdes="U1", value="FET", package_ref="SO8", layer_ref="F.Cu", x_mm=10.0, y_mm=-15.0),
            "J1": IPC2581Component(refdes="J1", value="HDR", package_ref="P2", layer_ref="F.Cu", x_mm=30.0, y_mm=-15.0),
        },
        pads=(
            IPC2581Pad(
                component_ref="U1",
                pin="1",
                net_name="PWR",
                layer_refs=("F.Cu",),
                x_mm=10.0,
                y_mm=-15.0,
                shape="RECT_CENTER",
                width_mm=3.0,
                height_mm=3.0,
            ),
            IPC2581Pad(
                component_ref="J1",
                pin="1",
                net_name="PWR",
                layer_refs=("F.Cu", "B.Cu"),
                x_mm=30.0,
                y_mm=-15.0,
                shape="CIRCLE",
                width_mm=2.0,
                height_mm=2.0,
                drill_x_mm=1.0,
                drill_y_mm=1.0,
                plating_status="PLATED",
            ),
        ),
        traces=(
            IPC2581Trace(
                layer_ref="F.Cu",
                start=Point2D(10.0, -15.0),
                end=Point2D(20.0, -15.0),
                width_mm=1.0,
                net_name="PWR",
            ),
        ),
        arcs=(
            IPC2581Arc(
                layer_ref="F.Cu",
                start=Point2D(20.0, -15.0),
                end=Point2D(22.0, -13.0),
                center=Point2D(20.0, -13.0),
                mid=Point2D(20.0 + 2.0 * math.cos(-0.25 * math.pi), -13.0 + 2.0 * math.sin(-0.25 * math.pi)),
                clockwise=False,
                width_mm=1.0,
                net_name="PWR",
            ),
        ),
        vias=(
            IPC2581ViaOrHole(
                name="V1",
                x_mm=22.0,
                y_mm=-13.0,
                drill_x_mm=0.3,
                drill_y_mm=0.3,
                outer_diameter_mm=0.6,
                plating_status="VIA",
                layer_refs=("F.Cu", "B.Cu"),
                net_name="PWR",
            ),
        ),
        zones=(
            IPC2581Zone(
                layer_ref="B.Cu",
                polygon=Polygon2D(
                    points=(
                        Point2D(2.0, -28.0),
                        Point2D(38.0, -28.0),
                        Point2D(38.0, -2.0),
                        Point2D(2.0, -2.0),
                    )
                ),
                bbox=BoundingBox(2.0, -28.0, 38.0, -2.0),
                net_name="PWR",
            ),
        ),
        eco1_shapes=(
            IPC2581DocumentShape(
                layer_ref="User.Eco1",
                kind="RECT",
                bbox=BoundingBox(5.0, -25.0, 35.0, -5.0),
                filled=True,
            ),
        ),
        nets={"PWR": IPC2581Net(name="PWR", net_code=1)},
    )

    board = adapt_document_to_board(doc)
    assert isinstance(board, IPC2581Board)
    assert isinstance(board.Footprints()[0], FOOTPRINT)
    assert isinstance(board.Footprints()[0].Pads()[0], PAD)
    assert any(isinstance(t, PCB_TRACK) for t in board.Tracks())
    assert any(isinstance(t, PCB_ARC) for t in board.Tracks())
    assert any(isinstance(t, PCB_VIA) for t in board.Tracks())
    assert isinstance(board.Zones()[0], ZONE)
    assert isinstance(board.GetDrawings()[0], PCB_SHAPE)

    hapi = get_headless_api()
    insp = hapi.inspect_board(board)
    assert insp["stackup"]["layer_count"] == 2
    assert insp["thermal_pad_eco1"]["present"] is True

    out_dir = tmp_path / "contract_out"
    res = hapi.run_headless_simulation(
        board,
        {
            "power_pads": {"U1.1": 1.5},
            "steady_state": True,
            "res": 0.5,
            "use_heatsink": True,
            "pad_sink_mode": "heatsink",
            "current_enabled": True,
            "current_flows": [{"from": ["U1.1"], "to": ["J1.1"], "total_current_a": 3.0}],
        },
        out_dir=out_dir,
        generate_plots=True,
        generate_html=True,
    )
    assert res["status"] == "ok"
    assert res["electrical"]["total_loss_w"] > 0.0
    assert res["heatsink"]["enabled"] is True
    assert Path(res["artifacts"]["heatmap_png"]).is_file()
    assert Path(res["artifacts"]["preview_png"]).is_file()
    assert Path(res["artifacts"]["report_html"]).is_file()


def test_compact_operator_identity_preserved_after_init_upstream(
    monkeypatch: pytest.MonkeyPatch,
):
    """Ensure ``_ORIG_BUILD_STRUCTURED_OPERATOR`` stays aligned with wrapped builders.

    Regression test for Compact-Low-RAM-v4 deactivation in GUI/headless modes:
    if ``upstream_bridge`` wraps ``build_structured_operator`` without updating
    ``_ORIG_BUILD_STRUCTURED_OPERATOR``, ``use_compact_uniform`` becomes ``False``.
    """
    class _DummyBase:
        def __init__(self, *args, **kwargs):
            pass

    class _DummyAdv:
        HyperlinkCtrl = _DummyBase

    stub_wx = SimpleNamespace(
        __spec__=importlib.machinery.ModuleSpec("wx", loader=None),
        Dialog=_DummyBase,
        Frame=_DummyBase,
        Panel=_DummyBase,
        Window=_DummyBase,
        ID_OK=5100,
        ID_CANCEL=5101,
        DEFAULT_DIALOG_STYLE=0,
        RESIZE_BORDER=0,
        adv=_DummyAdv,
    )
    monkeypatch.setitem(sys.modules, "wx", stub_wx)
    monkeypatch.setitem(sys.modules, "wx.adv", _DummyAdv)
    monkeypatch.setenv("THERMALSIM_HEADLESS", "0")

    upstream_mod_names = [
        name
        for name in list(sys.modules)
        if name == "KiCad_Thermal_Sim" or name.startswith("KiCad_Thermal_Sim.")
    ]
    saved_mods = {name: sys.modules.pop(name) for name in upstream_mod_names}

    try:
        # 1. GUI init order: init_upstream(headless=False) imports thermal_plugin via __init__.py
        init_upstream(headless=False, force_shim=True)
        tp_mod = get_thermal_plugin()
        hapi_mod = get_headless_api()
        assert tp_mod.build_structured_operator is tp_mod._ORIG_BUILD_STRUCTURED_OPERATOR
        assert tp_mod.build_heatsink_model is tp_mod._ORIG_BUILD_HEATSINK_MODEL
        assert hapi_mod.build_structured_operator is hapi_mod._ORIG_BUILD_STRUCTURED_OPERATOR
        assert hapi_mod.build_heatsink_model is hapi_mod._ORIG_BUILD_HEATSINK_MODEL

        # 2. Headless-first order, then thermal_plugin imported later
        for name in list(sys.modules):
            if name == "KiCad_Thermal_Sim" or name.startswith("KiCad_Thermal_Sim."):
                sys.modules.pop(name, None)
        monkeypatch.setenv("THERMALSIM_HEADLESS", "1")
        init_upstream(headless=True, force_shim=True)
        hapi_mod = get_headless_api()
        tp_mod = get_thermal_plugin()
        assert tp_mod.build_structured_operator is tp_mod._ORIG_BUILD_STRUCTURED_OPERATOR
        assert tp_mod.build_heatsink_model is tp_mod._ORIG_BUILD_HEATSINK_MODEL
        assert hapi_mod.build_structured_operator is hapi_mod._ORIG_BUILD_STRUCTURED_OPERATOR

        # 3. thermal_plugin imported BEFORE thermal_solver patching runs
        for name in list(sys.modules):
            if name == "KiCad_Thermal_Sim" or name.startswith("KiCad_Thermal_Sim."):
                sys.modules.pop(name, None)
        upstream_parent = str(get_upstream_dir().parent)
        if upstream_parent not in sys.path:
            sys.path.insert(0, upstream_parent)
        importlib.import_module("KiCad_Thermal_Sim.thermal_plugin")
        init_upstream(headless=False, force_shim=True)
        tp_mod = sys.modules["KiCad_Thermal_Sim.thermal_plugin"]
        assert tp_mod.build_structured_operator is tp_mod._ORIG_BUILD_STRUCTURED_OPERATOR
        assert tp_mod.build_heatsink_model is tp_mod._ORIG_BUILD_HEATSINK_MODEL
    finally:
        for name in list(sys.modules):
            if name == "KiCad_Thermal_Sim" or name.startswith("KiCad_Thermal_Sim."):
                sys.modules.pop(name, None)
        sys.modules.update(saved_mods)
