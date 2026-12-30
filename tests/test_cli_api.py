"""End-to-end tests for ``fabthermsim.api``, ``fabthermsim.cli``, and ``fabthermsim.__main__``."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import zipfile

import pytest

import fabthermsim
from fabthermsim import api, cli, pcbnew_shim


SAMPLE_4L_IPC2581_XML = """<?xml version="1.0" encoding="UTF-8"?>
<IPC-2581 xmlns="http://webstds.ipc.org/2581" revision="C">
  <Content roleRef="Owner">
    <FunctionMode mode="ASSEMBLY"/>
    <StepRef name="SIM_BOARD"/>
    <DictionaryLineDesc units="MILLIMETER">
      <EntryLineDesc id="TRACE_2MM">
        <LineDesc lineWidth="2.0" lineEnd="ROUND"/>
      </EntryLineDesc>
    </DictionaryLineDesc>
    <DictionaryStandard units="MILLIMETER">
      <EntryStandard id="PAD_TH">
        <RectCenter width="4.0" height="4.0"/>
      </EntryStandard>
      <EntryStandard id="PAD_SIG">
        <RectCenter width="2.0" height="2.0"/>
      </EntryStandard>
      <EntryStandard id="PAD_PTH">
        <Circle diameter="2.4"/>
      </EntryStandard>
      <EntryStandard id="VIA_PAD">
        <Circle diameter="0.8"/>
      </EntryStandard>
    </DictionaryStandard>
  </Content>
  <Bom name="BOM">
    <BomHeader revision="1.0" assembly="SIM"/>
    <BomItem OEMDesignNumberRef="REG" quantity="1" category="ELECTRICAL">
      <RefDes name="U1" packageRef="QFN_PKG" layerRef="F.Cu" populate="true"/>
      <Characteristics category="ELECTRICAL">
        <Textual definitionSource="SIM" textualCharacteristicName="Value" textualCharacteristicValue="VREG_5A"/>
      </Characteristics>
    </BomItem>
    <BomItem OEMDesignNumberRef="HDR" quantity="1" category="ELECTRICAL">
      <RefDes name="J1" packageRef="HDR_PKG" layerRef="F.Cu" populate="true"/>
      <Characteristics category="ELECTRICAL">
        <Textual definitionSource="SIM" textualCharacteristicName="Value" textualCharacteristicValue="CONN_IN"/>
      </Characteristics>
    </BomItem>
  </Bom>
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
      <Layer name="DRILL_THRU" layerFunction="DRILL" polarity="POSITIVE" side="ALL">
        <Span fromLayer="F.Cu" toLayer="B.Cu"/>
      </Layer>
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
      <Step name="SIM_BOARD" type="BOARD">
        <Datum x="0.0" y="0.0"/>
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
        <Package name="QFN_PKG">
          <Pin number="1" electricalType="ELECTRICAL" type="SURFACE">
            <Location x="-3.0" y="0.0"/>
            <StandardPrimitiveRef id="PAD_SIG"/>
          </Pin>
          <Pin number="37" electricalType="ELECTRICAL" type="SURFACE">
            <Location x="0.0" y="0.0"/>
            <StandardPrimitiveRef id="PAD_TH"/>
          </Pin>
        </Package>
        <Package name="HDR_PKG">
          <Pin number="1" electricalType="ELECTRICAL" type="THRU">
            <Location x="0.0" y="0.0"/>
            <StandardPrimitiveRef id="PAD_PTH"/>
          </Pin>
        </Package>
        <Component refDes="U1" packageRef="QFN_PKG" layerRef="F.Cu" mountType="SMT">
          <Location x="24.0" y="15.0"/>
        </Component>
        <Component refDes="J1" packageRef="HDR_PKG" layerRef="F.Cu" mountType="THMT">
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
          <Set net="VIN" polarity="POSITIVE" padUsage="TOEPRINT">
            <Pad>
              <Location x="6.0" y="15.0"/>
              <StandardPrimitiveRef id="PAD_PTH"/>
              <PinRef componentRef="J1" pin="1"/>
            </Pad>
            <Pad>
              <Location x="21.0" y="15.0"/>
              <StandardPrimitiveRef id="PAD_SIG"/>
              <PinRef componentRef="U1" pin="1"/>
            </Pad>
            <Features>
              <Line startX="6.0" startY="15.0" endX="21.0" endY="15.0">
                <LineDescRef id="TRACE_2MM"/>
              </Line>
            </Features>
          </Set>
          <Set net="GND" polarity="POSITIVE" padUsage="TOEPRINT">
            <Pad>
              <Location x="24.0" y="15.0"/>
              <StandardPrimitiveRef id="PAD_TH"/>
              <PinRef componentRef="U1" pin="37"/>
            </Pad>
          </Set>
          <Set net="GND" padUsage="VIA">
            <Pad>
              <Location x="24.0" y="15.0"/>
              <StandardPrimitiveRef id="VIA_PAD"/>
            </Pad>
          </Set>
        </LayerFeature>
        <LayerFeature layerRef="In1.Cu">
          <Set net="GND" padUsage="VIA">
            <Pad>
              <Location x="24.0" y="15.0"/>
              <StandardPrimitiveRef id="VIA_PAD"/>
            </Pad>
          </Set>
        </LayerFeature>
        <LayerFeature layerRef="In2.Cu">
          <Set net="GND" padUsage="VIA">
            <Pad>
              <Location x="24.0" y="15.0"/>
              <StandardPrimitiveRef id="VIA_PAD"/>
            </Pad>
          </Set>
        </LayerFeature>
        <LayerFeature layerRef="B.Cu">
          <Set net="VIN" polarity="POSITIVE">
            <Pad>
              <Location x="6.0" y="15.0"/>
              <StandardPrimitiveRef id="PAD_PTH"/>
              <PinRef componentRef="J1" pin="1"/>
            </Pad>
          </Set>
          <Set net="GND" padUsage="VIA">
            <Pad>
              <Location x="24.0" y="15.0"/>
              <StandardPrimitiveRef id="VIA_PAD"/>
            </Pad>
          </Set>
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
        <LayerFeature layerRef="DRILL_THRU">
          <Set net="VIN">
            <Hole name="J1_1" diameter="1.0" platingStatus="PLATED" x="6.0" y="15.0"/>
          </Set>
          <Set net="GND">
            <Hole name="V_GND" diameter="0.4" platingStatus="VIA" x="24.0" y="15.0"/>
          </Set>
        </LayerFeature>
      </Step>
    </CadData>
  </Ecad>
</IPC-2581>
"""


@pytest.fixture(autouse=True)
def _clean_pcbnew_shim():
    """Force pure-Python pcbnew shim so tests verify standalone operation without KiCad."""
    prev = sys.modules.get("pcbnew")
    pcbnew_shim.ensure_pcbnew_shim(force=True)
    try:
        yield
    finally:
        if prev is not None and not getattr(prev, "_is_fabthermsim_shim", False):
            sys.modules["pcbnew"] = prev


@pytest.fixture
def board_xml(tmp_path: Path) -> Path:
    path = tmp_path / "sample_board.xml"
    path.write_text(SAMPLE_4L_IPC2581_XML, encoding="utf-8")
    return path


@pytest.fixture
def board_zip(tmp_path: Path, board_xml: Path) -> Path:
    zip_path = tmp_path / "sample_board.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.write(board_xml, arcname="sample_board.xml")
    return zip_path


@pytest.fixture
def pwl_csv(tmp_path: Path) -> Path:
    pwl_path = tmp_path / "pulse_pwl.txt"
    pwl_path.write_text("0.0 1.0\n0.4 4.0\n1.0 4.0\n", encoding="utf-8")
    return pwl_path


def test_package_exports_and_upstream_info():
    assert fabthermsim.__version__ == "0.2.5"
    info = api.get_upstream_info()
    assert info["plugin_version"] in {"0.5.6", "0.5.7", "0.5.8", "0.5.9", "0.6.0", "0.6.1", "0.6.2"}
    assert info["pcbnew_shim_active"] is True
    assert info["capabilities"]["has_numpy"] is True
    assert isinstance(info["capabilities"]["has_scipy"], bool)
    assert isinstance(info["capabilities"]["has_native_csr"], bool)


def test_api_inspect_xml_and_zip_and_overrides(board_xml: Path, board_zip: Path):
    summary = api.inspect_board(board_xml)
    assert summary["command"] == "inspect"
    assert summary["board"]["width_mm"] == pytest.approx(40.0)
    assert summary["board"]["height_mm"] == pytest.approx(30.0)
    assert summary["stackup"]["layer_count"] == 4
    assert summary["stackup"]["layers"] == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    assert summary["thermal_pad_eco1"]["present"] is False
    assert any(c["name"] == "U1.37" for c in summary["thermal_candidates"])

    # Zipped IPC-2581 works identically
    zip_summary = api.inspect_board(board_zip)
    assert zip_summary["stackup"]["layer_count"] == 4
    assert len(zip_summary["footprints"]) == 2

    # Heatsink region injection + stackup override
    hs_summary = api.inspect_board(
        board_xml,
        heatsink_regions=[{"x_mm": 10.0, "y_mm": 5.0, "width_mm": 20.0, "height_mm": 20.0}],
        stackup_override={"board_thickness_mm": 2.4, "copper_thickness_mm": 0.070},
    )
    assert hs_summary["thermal_pad_eco1"]["present"] is True
    assert hs_summary["thermal_pad_eco1"]["shape_count"] == 1
    assert hs_summary["stackup"]["total_thickness_mm"] == pytest.approx(2.4, rel=0.05)


def test_api_validate_job_valid_and_invalid(board_xml: Path):
    ok = api.validate_job(
        board_xml,
        {
            "power_pads": [{"name": "U1.37", "power": "2.0"}],
            "res": 1.0,
            "steady_state": True,
        },
    )
    assert ok["valid"] is True
    assert ok["errors"] == []

    bad = api.validate_job(
        board_xml,
        {
            "power_pads": [{"name": "U99.1", "power": "2.0"}],
            "res": 1.0,
        },
    )
    assert bad["valid"] is False
    assert len(bad["errors"]) >= 1

    fine = api.validate_job(
        board_xml,
        {
            "power_pads": [{"name": "U1.37", "power": "2.0"}],
            "res": 0.01,
            "steady_state": True,
            "grid_detail_level": "custom",
            "grid_node_budget": 50_000_000,
        },
    )
    assert fine["valid"] is True
    assert fine["errors"] == []
    assert fine["normalized_config"]["res"] == pytest.approx(0.01)
    assert fine["grid"]["requested_res_mm"] == pytest.approx(0.01)
    assert fine["grid"]["actual_res_mm"] == pytest.approx(0.01)

    with pytest.raises(ValueError):
        api.normalize_heatsink_regions([{"x_mm": 0, "y_mm": 0, "width_mm": -1, "height_mm": 5}])


def test_api_steady_state_and_heatsink_and_artifacts(board_xml: Path, tmp_path: Path):
    out_plain = tmp_path / "run_plain"
    res_plain = api.run_simulation(
        board_xml,
        {
            "power_pads": {"U1.37": 3.0},
            "steady_state": True,
            "res": 1.0,
            "amb": 25.0,
            "compute_self_rth": True,
        },
        out_dir=out_plain,
        generate_plots=True,
        generate_html=True,
    )
    assert res_plain["status"] == "ok"
    assert res_plain["temperatures"]["max_c"] > 26.0
    assert len(res_plain["pad_rth"]) == 1
    assert res_plain["pad_rth"][0]["rth_self_k_w"] is not None
    assert Path(res_plain["artifacts"]["summary_json"]).is_file()
    assert Path(res_plain["artifacts"]["report_html"]).is_file()
    assert Path(res_plain["artifacts"]["preview_png"]).is_file()
    assert Path(res_plain["artifacts"]["heatmap_png"]).is_file()

    # Now add a programmatic heatsink region underneath the board
    out_hs = tmp_path / "run_heatsink"
    res_hs = api.run_simulation(
        board_xml,
        {
            "power_pads": {"U1.37": 3.0},
            "steady_state": True,
            "res": 1.0,
            "amb": 25.0,
            "pad_sink_mode": "heatsink",
            "heatsink_rth_kw": 2.0,
            "pad_k": 5.0,
            "pad_th": 0.5,
            "pad_contact_factor": 0.8,
        },
        out_dir=out_hs,
        generate_plots=False,
        generate_html=False,
        heatsink_regions=[{"x_mm": 15.0, "y_mm": -25.0, "width_mm": 18.0, "height_mm": 20.0}],
    )
    assert res_hs["status"] == "ok"
    assert res_hs["heatsink"]["enabled"] is True
    assert res_hs["heatsink"]["mode"] == "heatsink"
    assert res_hs["heatsink"]["temp_c"] > 25.0
    assert res_hs["temperatures"]["max_c"] < res_plain["temperatures"]["max_c"]


def test_api_transient_pwl_and_dc_joule_heating(board_xml: Path, pwl_csv: Path, tmp_path: Path):
    out_tr = tmp_path / "run_transient"
    res_tr = api.run_simulation(
        board_xml,
        {
            "power_pads": {"U1.37": str(pwl_csv)},
            "steady_state": False,
            "time": 1.0,
            "res": 1.0,
            "amb": 25.0,
            "snapshots": True,
            "snap_count": 2,
        },
        out_dir=out_tr,
        generate_plots=False,
        generate_html=True,
    )
    assert res_tr["status"] == "ok"
    assert res_tr["solver"]["steady_state"] is False
    assert res_tr["temperatures"]["max_c"] > 25.0
    assert Path(res_tr["artifacts"]["report_html"]).is_file()

    # DC current-flow Joule heating from J1.1 -> U1.1 (connected via 2mm VIN trace)
    out_dc = tmp_path / "run_dc"
    res_dc = api.run_simulation(
        board_xml,
        {
            "power_pads": {"U1.37": 1.0},
            "steady_state": True,
            "res": 0.5,
            "amb": 25.0,
            "current_enabled": True,
            "electro_thermal_coupling": True,
            "current_flows": [
                {
                    "name": "VIN_FEED",
                    "from": ["J1.1"],
                    "to": ["U1.1"],
                    "current_a": 8.0,
                }
            ],
        },
        out_dir=out_dc,
        generate_plots=True,
        generate_html=True,
    )
    assert res_dc["status"] == "ok"
    assert res_dc["electrical"] is not None
    assert res_dc["electrical"]["total_loss_w"] > 0.0
    assert Path(res_dc["artifacts"]["joule_map_png"]).is_file()
    assert Path(res_dc["artifacts"]["current_density_png"]).is_file()


def test_api_sweep_and_compare(board_xml: Path, tmp_path: Path):
    sweep_dir = tmp_path / "sweep"
    sweep = api.run_parameter_sweep(
        board_xml,
        {"power_pads": {"U1.37": 2.0}, "steady_state": True, "res": 1.0},
        param="h_conv",
        values=[10.0, 30.0],
        out_dir=sweep_dir,
        generate_plots=False,
    )
    assert sweep["status"] == "ok"
    assert sweep["best_value"] == pytest.approx(30.0)
    assert len(sweep["runs"]) == 2
    assert (sweep_dir / "sweep_summary.json").is_file()

    cmp_res = api.compare_runs(sweep_dir / "run_000", sweep_dir / "run_001")
    assert cmp_res["status"] == "ok"
    assert cmp_res["delta_max_temp_c"] < 0.0


def test_cli_commands_and_exit_codes(
    board_xml: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
):
    # 1. sync-info
    rc = cli.main(["sync-info", "--pretty"])
    assert rc == 0
    sync_payload = json.loads(capsys.readouterr().out)
    assert sync_payload["command"] == "sync-info"
    assert sync_payload["plugin_version"] in {"0.5.6", "0.5.7", "0.5.8", "0.5.9", "0.6.0", "0.6.1", "0.6.2"}

    # 2. inspect
    rc = cli.main(["inspect", str(board_xml)])
    assert rc == 0
    insp = json.loads(capsys.readouterr().out)
    assert insp["command"] == "inspect"
    assert insp["stackup"]["layer_count"] == 4

    # 3. validate (invalid pad -> exit 2)
    rc = cli.main(["validate", str(board_xml), "--pad", "U99.1=2W"])
    assert rc == 2
    val_err = json.loads(capsys.readouterr().out)
    assert val_err["valid"] is False

    # 3b. validate with 0.01 mm resolution -> exit 0
    rc_fine = cli.main(
        [
            "validate",
            str(board_xml),
            "--pad",
            "U1.37=2.0W",
            "--res",
            "0.01",
            "--detail",
            "custom",
            "--node-budget",
            "50000000",
        ]
    )
    assert rc_fine == 0
    val_fine = json.loads(capsys.readouterr().out)
    assert val_fine["valid"] is True
    assert val_fine["normalized_config"]["res"] == pytest.approx(0.01)
    assert val_fine["grid"]["requested_res_mm"] == pytest.approx(0.01)

    # 4. bad --heatsink-rect syntax -> exit 2
    rc = cli.main(["run", str(board_xml), "--pad", "U1.37=2W", "--heatsink-rect", "1,2,0,5"])
    assert rc == 2
    cli_err = json.loads(capsys.readouterr().out)
    assert cli_err["status"] == "validation_error"

    # 5. run with --heatsink-rect and --current-flow
    run_a = tmp_path / "cli_run_a"
    rc = cli.main(
        [
            "run",
            str(board_xml),
            "--pad",
            "U1.37=2.0W",
            "--current-flow",
            "J1.1->U1.1:5A",
            "--heatsink-rect",
            "15,-25,18,20",
            "--sink-mode",
            "heatsink",
            "--heatsink-rth",
            "4.0",
            "--res",
            "1.0",
            "--no-plots",
            "--no-html",
            "--out",
            str(run_a),
        ]
    )
    assert rc == 0
    run_a_json = json.loads(capsys.readouterr().out)
    assert run_a_json["status"] == "ok"
    assert run_a_json["heatsink"]["enabled"] is True
    assert run_a_json["electrical"]["total_loss_w"] > 0.0

    # 6. run with tight limit -> exit 3 (limit_violation)
    run_b = tmp_path / "cli_run_b"
    rc = cli.main(
        [
            "run",
            str(board_xml),
            "--pad",
            "U1.37=4.0W",
            "--res",
            "1.0",
            "--limit-board",
            "25.1",
            "--no-plots",
            "--no-html",
            "--out",
            str(run_b),
        ]
    )
    assert rc == 3
    run_b_json = json.loads(capsys.readouterr().out)
    assert run_b_json["status"] == "limit_violation"
    assert run_b_json["limits_check"]["passed"] is False

    # 7. sweep
    sweep_out = tmp_path / "cli_sweep"
    rc = cli.main(
        [
            "sweep",
            str(board_xml),
            "--pad",
            "U1.37=2.0W",
            "--res",
            "1.0",
            "--param",
            "amb",
            "--values",
            "20,30",
            "--out",
            str(sweep_out),
        ]
    )
    assert rc == 0
    sweep_json = json.loads(capsys.readouterr().out)
    assert sweep_json["best_value"] == pytest.approx(20.0)

    # 8. compare
    rc = cli.main(["compare", str(run_a), str(run_b)])
    assert rc == 0
    cmp_json = json.loads(capsys.readouterr().out)
    assert cmp_json["command"] == "compare"
    assert "delta_max_temp_c" in cmp_json

    # 9. gui missing wxPython -> exit 1 with install instructions on stderr
    monkeypatch.setitem(sys.modules, "wx", None)
    rc = cli.main(["gui"])
    captured = capsys.readouterr()
    assert rc == 1
    assert "pip install" in captured.err


def test_cli_subprocess_without_pcbnew(board_xml: Path):
    """Run ``python -m fabthermsim inspect`` in a fresh process with ``pcbnew`` blocked."""
    repo_root = Path(__file__).resolve().parent.parent
    env = dict(os.environ)
    env["PYTHONPATH"] = str(repo_root / "src")
    # Pre-block any system pcbnew module before invoking CLI main
    code = (
        "import sys; sys.modules['pcbnew'] = None; "
        "from fabthermsim.cli import main; "
        f"sys.exit(main(['inspect', {str(board_xml)!r}]))"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(repo_root),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["command"] == "inspect"
    assert payload["capabilities"]["pcbnew_shim_active"] if "pcbnew_shim_active" in payload["capabilities"] else True
    assert payload["stackup"]["layer_count"] == 4


def test_polygon_heatsink_api_normalization_and_cli_simulation(
    board_xml: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    """Verify polygon heatsink normalization, bbox/area helpers, API, and CLI --heatsink-poly."""
    # 1. Mixed rect + polygon normalization (backwards compatible rect dict + polygon variants)
    l_pts = [
        [10.0, -25.0],
        [30.0, -25.0],
        [30.0, -15.0],
        [20.0, -15.0],
        [20.0, -5.0],
        [10.0, -5.0],
    ]
    norm = api.normalize_heatsink_regions(
        [
            {"x_mm": 1.0, "y_mm": -10.0, "width_mm": 5.0, "height_mm": 4.0},
            (2.0, -8.0, 3.0, 2.0),
            {"kind": "polygon", "points_mm": l_pts},
            {"points": [(0, 0), (4, 0), (4, 4), (0, 0)]},
            [(0, 0), (6, 0), (0, 6)],
        ]
    )
    assert norm[0] == {"x_mm": 1.0, "y_mm": -10.0, "width_mm": 5.0, "height_mm": 4.0}
    assert norm[1] == {"x_mm": 2.0, "y_mm": -8.0, "width_mm": 3.0, "height_mm": 2.0}
    assert norm[2] == {"kind": "polygon", "points_mm": l_pts}
    assert norm[3] == {"kind": "polygon", "points_mm": [[0.0, 0.0], [4.0, 0.0], [4.0, 4.0]]}
    assert norm[4] == {"kind": "polygon", "points_mm": [[0.0, 0.0], [6.0, 0.0], [0.0, 6.0]]}

    assert api.heatsink_region_bbox_mm(norm[2]) == pytest.approx((10.0, -25.0, 30.0, -5.0))
    assert api.heatsink_region_area_mm2(norm[2]) == pytest.approx(300.0)
    assert api.heatsink_region_bbox_mm(norm[0]) == pytest.approx((1.0, -10.0, 6.0, -6.0))
    assert api.heatsink_region_area_mm2(norm[0]) == pytest.approx(20.0)

    # Invalid polygons must raise ValueError
    with pytest.raises(ValueError):
        api.normalize_heatsink_regions([{"kind": "polygon", "points_mm": [[0, 0], [1, 0]]}])
    with pytest.raises(ValueError):
        api.normalize_heatsink_regions([{"kind": "polygon", "points_mm": [[0, 0], [5, 0], [10, 0]]}])
    with pytest.raises(ValueError):
        api.normalize_heatsink_regions([{"kind": "polygon", "points_mm": [[0, 0], [float("nan"), 1], [1, 1]]}])

    # 2. inspect_board & validate_job recognize polygon heatsink on User.Eco1
    insp = api.inspect_board(board_xml, heatsink_regions=[norm[2]])
    assert insp["thermal_pad_eco1"]["present"] is True
    assert insp["thermal_pad_eco1"]["shape_count"] >= 1

    val = api.validate_job(
        board_xml,
        {"power_pads": [{"name": "U1.37", "power": 2.0}], "use_heatsink": True},
        heatsink_regions=[norm[2]],
    )
    assert val["valid"] is True

    # 3. Bad --heatsink-poly syntax -> exit 2
    for bad_spec in ("0,0;10,0", "0,0;5,0;10,0", "0,0;abc,1;2,2"):
        rc_bad = cli.main(
            ["run", str(board_xml), "--pad", "U1.37=2W", "--heatsink-poly", bad_spec]
        )
        assert rc_bad == 2
        err_json = json.loads(capsys.readouterr().out)
        assert err_json["status"] == "validation_error"

    # 4. Steady-state simulation via CLI with --heatsink-poly runs cleanly
    out_poly = tmp_path / "cli_poly_run"
    rc = cli.main(
        [
            "run",
            str(board_xml),
            "--pad",
            "U1.37=2.5W",
            "--heatsink-poly",
            "10,-25;30,-25;30,-15;20,-15;20,-5;10,-5",
            "--sink-mode",
            "heatsink",
            "--heatsink-rth",
            "3.5",
            "--res",
            "1.0",
            "--no-plots",
            "--no-html",
            "--out",
            str(out_poly),
        ]
    )
    assert rc == 0
    run_json = json.loads(capsys.readouterr().out)
    assert run_json["status"] == "ok"
    assert run_json["heatsink"]["enabled"] is True
    assert run_json["temperatures"]["max_c"] > 25.0
    assert (out_poly / "summary.json").is_file()


def test_heatsink_side_api_cli_asymmetric_convection_and_sweep(tmp_path: Path, capsys):
    """Verify heatsink_side normalization, asymmetric convection, sweep, and CLI --heatsink-side."""
    assert api.normalize_heatsink_side() == "bottom"
    assert api.normalize_heatsink_side("bottom") == "bottom"
    assert api.normalize_heatsink_side(" TOP ") == "top"
    with pytest.raises(ValueError):
        api.normalize_heatsink_side("left")

    # Symmetric 2-layer IPC-2581 XML with bottom heat source pad (B.Cu)
    sym_xml = """<?xml version="1.0" encoding="UTF-8"?>
<IPC-2581 xmlns="http://webstds.ipc.org/2581" revision="C">
  <Content roleRef="Owner">
    <FunctionMode mode="ASSEMBLY"/>
    <StepRef name="SYM_BOT"/>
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
      <Step name="SYM_BOT" type="BOARD">
        <Profile><Contour><Polygon>
          <PolyBegin x="0.0" y="0.0"/>
          <PolyStepSegment x="24.0" y="0.0"/>
          <PolyStepSegment x="24.0" y="24.0"/>
          <PolyStepSegment x="0.0" y="24.0"/>
        </Polygon></Contour></Profile>
        <Component refDes="U1" packageRef="PKG" layerRef="B.Cu" mountType="SMT" mirror="true">
          <Location x="12.0" y="12.0"/>
        </Component>
        <LayerFeature layerRef="B.Cu">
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
    bot_board_xml = tmp_path / "sym_bot_pad.xml"
    bot_board_xml.write_text(sym_xml, encoding="utf-8")

    # load_board preserves heatsink_side="top" and api.validate_job picks it up
    loaded_top = api.load_board(bot_board_xml, heatsink_side="top")
    assert loaded_top.heatsink_side == "top"
    val = api.validate_job(
        loaded_top,
        {"power_pads": [{"name": "U1.1", "power": 2.0}], "use_heatsink": True},
        heatsink_regions=[{"x_mm": 4.0, "y_mm": -20.0, "width_mm": 16.0, "height_mm": 16.0}],
    )
    assert val["valid"] is True
    assert val["normalized_config"]["heatsink_side"] == "top"

    # Asymmetric convection (h_conv=20 top, h_conv_bottom=5 bottom) + bottom pad + top heatsink
    out_asym = tmp_path / "asym_top"
    res_asym_top = api.run_simulation(
        bot_board_xml,
        {
            "power_pads": [{"name": "U1.1", "power": 3.0}],
            "steady_state": True,
            "amb": 25.0,
            "h_conv": 20.0,
            "h_conv_bottom": 5.0,
            "res": 1.0,
            "use_heatsink": True,
            "pad_sink_mode": "fixed",
            "pad_sink_temp_use_ambient": True,
            "heatsink_side": "top",
        },
        out_dir=out_asym,
        generate_plots=True,
        generate_html=True,
        heatsink_regions=[{"x_mm": 4.0, "y_mm": -20.0, "width_mm": 16.0, "height_mm": 16.0}],
    )
    assert res_asym_top["status"] == "ok"
    assert res_asym_top["heatsink_side"] == "top"
    assert res_asym_top["heatsink"]["side"] == "top"
    layers = res_asym_top["temperatures"]["layers"]
    assert [l["name"] for l in layers] == ["F.Cu", "B.Cu"]
    # F.Cu (top, with top heatsink) is strongly cooled relative to B.Cu (bottom, heated pad)
    assert layers[0]["max_c"] < layers[1]["max_c"]
    assert res_asym_top["pad_rth"][0]["rth_top_to_bottom_k_w"] > 0.0
    assert res_asym_top["pad_rth"][0]["rth_tim_k_w"] > 0.0
    assert (out_asym / "thermal_report.html").is_file()
    assert (out_asym / "summary.json").is_file()
    saved_summary = json.loads((out_asym / "summary.json").read_text(encoding="utf-8"))
    assert saved_summary["heatsink_side"] == "top"
    assert saved_summary["heatsink"]["side"] == "top"

    # Compare vs bottom heatsink with identical bottom pad -> top heatsink cools F.Cu more!
    res_asym_bot = api.run_simulation(
        bot_board_xml,
        {
            "power_pads": [{"name": "U1.1", "power": 3.0}],
            "steady_state": True,
            "amb": 25.0,
            "h_conv": 20.0,
            "h_conv_bottom": 5.0,
            "res": 1.0,
            "use_heatsink": True,
            "pad_sink_mode": "fixed",
            "pad_sink_temp_use_ambient": True,
            "heatsink_side": "bottom",
        },
        heatsink_regions=[{"x_mm": 4.0, "y_mm": -20.0, "width_mm": 16.0, "height_mm": 16.0}],
        generate_plots=False,
        generate_html=False,
    )
    # With heatsink on bottom directly under the bottom pad, B.Cu is cooler than with heatsink on top
    assert res_asym_bot["temperatures"]["layers"][1]["max_c"] < layers[1]["max_c"]

    # Parameter sweep preserves heatsink_side="top"
    sweep_res = api.run_parameter_sweep(
        bot_board_xml,
        {
            "power_pads": [{"name": "U1.1", "power": 2.0}],
            "steady_state": True,
            "amb": 25.0,
            "res": 1.0,
            "use_heatsink": True,
            "pad_sink_mode": "heatsink",
            "heatsink_side": "top",
        },
        param="heatsink_rth_kw",
        values=[1.0, 5.0],
        heatsink_regions=[{"x_mm": 4.0, "y_mm": -20.0, "width_mm": 16.0, "height_mm": 16.0}],
    )
    assert sweep_res["status"] == "ok"
    assert sweep_res["runs"][0]["max_temp_c"] < sweep_res["runs"][1]["max_temp_c"]

    # CLI validate / run / sweep with --heatsink-side top
    rc_val = cli.main(
        [
            "validate",
            str(bot_board_xml),
            "--pad",
            "U1.1=2W",
            "--heatsink-rect",
            "4,-20,16,16",
            "--heatsink-side",
            "top",
        ]
    )
    assert rc_val == 0
    val_json = json.loads(capsys.readouterr().out)
    assert val_json["normalized_config"]["heatsink_side"] == "top"

    rc_run = cli.main(
        [
            "run",
            str(bot_board_xml),
            "--pad",
            "U1.1=2.5W",
            "--heatsink-rect",
            "4,-20,16,16",
            "--heatsink-side",
            "top",
            "--sink-mode",
            "heatsink",
            "--heatsink-rth",
            "2.0",
            "--res",
            "1.0",
            "--no-plots",
            "--no-html",
        ]
    )
    assert rc_run == 0
    cli_json = json.loads(capsys.readouterr().out)
    assert cli_json["heatsink_side"] == "top"
    assert cli_json["heatsink"]["side"] == "top"
    assert cli_json["temperatures"]["layers"][0]["max_c"] < cli_json["temperatures"]["layers"][1]["max_c"]

    # Invalid --heatsink-side -> exit code 2
    rc_bad = cli.main(["run", str(bot_board_xml), "--heatsink-side", "middle"])
    assert rc_bad == 2
    capsys.readouterr()

    # CLI gui --heatsink-side top dispatches cleanly to gui.launch_gui
    from fabthermsim import gui as gui_mod

    called: dict = {}

    def _fake_launch_gui(board_path=None, heatsink_regions=None, stackup_override=None, heatsink_side="bottom"):
        called["board_path"] = board_path
        called["heatsink_side"] = heatsink_side
        return 0

    orig_launch = gui_mod.launch_gui
    gui_mod.launch_gui = _fake_launch_gui
    try:
        rc_gui = cli.main(["gui", str(bot_board_xml), "--heatsink-side", "top"])
        assert rc_gui == 0
        assert called["heatsink_side"] == "top"
    finally:
        gui_mod.launch_gui = orig_launch


def test_heatsink_persistence_helpers_cli_flag_and_run_output_copy(
    board_xml: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    """Verify .fabthermsim.json helpers, --heatsink-file CLI overrides, and heatsink_geometry.json output."""
    sidecar = api.default_heatsink_sidecar_path(board_xml)
    assert sidecar == board_xml.parent / "sample_board.fabthermsim.json"

    mixed_regions = [
        {"x_mm": 2.0, "y_mm": -28.0, "width_mm": 8.0, "height_mm": 6.0},
        {
            "kind": "polygon",
            "points_mm": [[15.0, -25.0], [33.0, -25.0], [33.0, -5.0], [15.0, -5.0]],
        },
    ]
    written = api.save_heatsink_geometry(
        sidecar,
        mixed_regions,
        heatsink_side="top",
        board_name=board_xml.name,
    )
    assert written == sidecar
    payload = json.loads(sidecar.read_text(encoding="utf-8"))
    assert payload["schema_version"] == 1
    assert payload["board_name"] == "sample_board.xml"
    assert payload["heatsink_side"] == "top"
    assert len(payload["heatsink_regions"]) == 2

    loaded = api.load_heatsink_geometry(sidecar)
    assert loaded["heatsink_side"] == "top"
    assert loaded["heatsink_regions"] == mixed_regions

    # Invalid JSON / unsupported schema / bad regions raise ValueError
    bad_json = tmp_path / "bad.fabthermsim.json"
    bad_json.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(ValueError):
        api.load_heatsink_geometry(bad_json)

    bad_ver = tmp_path / "bad_ver.fabthermsim.json"
    bad_ver.write_text('{"schema_version": 99, "heatsink_regions": []}', encoding="utf-8")
    with pytest.raises(ValueError):
        api.load_heatsink_geometry(bad_ver)

    # CLI inspect with --heatsink-file loads regions & side
    rc_insp = cli.main(["inspect", str(board_xml), "--heatsink-file", str(sidecar)])
    assert rc_insp == 0
    insp_json = json.loads(capsys.readouterr().out)
    assert insp_json["thermal_pad_eco1"]["present"] is True
    assert insp_json["thermal_pad_eco1"]["shape_count"] == 2

    # CLI validate with --heatsink-file + extra --heatsink-rect + --heatsink-side bottom override
    rc_val = cli.main(
        [
            "validate",
            str(board_xml),
            "--pad",
            "U1.37=2.0W",
            "--heatsink-file",
            str(sidecar),
            "--heatsink-rect",
            "10,-10,5,5",
            "--heatsink-side",
            "bottom",
        ]
    )
    assert rc_val == 0
    val_json = json.loads(capsys.readouterr().out)
    assert val_json["valid"] is True
    assert val_json["normalized_config"]["heatsink_side"] == "bottom"
    assert val_json["normalized_config"]["use_heatsink"] is True

    # Missing --heatsink-file -> exit code 2
    rc_missing = cli.main(
        ["run", str(board_xml), "--pad", "U1.37=2W", "--heatsink-file", str(tmp_path / "nope.json")]
    )
    assert rc_missing == 2
    capsys.readouterr()

    # CLI run with --heatsink-file writes heatsink_geometry.json into out_dir
    out_run = tmp_path / "run_with_hs_file"
    rc_run = cli.main(
        [
            "run",
            str(board_xml),
            "--pad",
            "U1.37=2.5W",
            "--heatsink-file",
            str(sidecar),
            "--sink-mode",
            "heatsink",
            "--heatsink-rth",
            "3.0",
            "--res",
            "1.0",
            "--no-plots",
            "--no-html",
            "--out",
            str(out_run),
        ]
    )
    assert rc_run == 0
    run_json = json.loads(capsys.readouterr().out)
    assert run_json["status"] == "ok"
    assert run_json["heatsink"]["enabled"] is True
    assert run_json["heatsink_side"] == "top"
    archived_hs = out_run / "heatsink_geometry.json"
    assert archived_hs.is_file()
    archived_data = api.load_heatsink_geometry(archived_hs)
    assert archived_data["heatsink_side"] == "top"
    assert archived_data["heatsink_regions"] == mixed_regions

    # CLI sweep with --heatsink-file preserves sidecar side & regions
    out_sweep = tmp_path / "sweep_with_hs_file"
    rc_sweep = cli.main(
        [
            "sweep",
            str(board_xml),
            "--pad",
            "U1.37=2.0W",
            "--heatsink-file",
            str(sidecar),
            "--param",
            "h_conv",
            "--values",
            "10,20",
            "--res",
            "1.0",
            "--out",
            str(out_sweep),
        ]
    )
    assert rc_sweep == 0
    sweep_json = json.loads(capsys.readouterr().out)
    assert sweep_json["status"] == "ok"

    # CLI gui with --heatsink-file passes loaded regions & side to gui.launch_gui
    from fabthermsim import gui as gui_mod

    gui_called: dict = {}

    def _spy_gui(board_path=None, heatsink_regions=None, stackup_override=None, heatsink_side=None):
        gui_called["board_path"] = board_path
        gui_called["heatsink_regions"] = heatsink_regions
        gui_called["heatsink_side"] = heatsink_side
        return 0

    orig_launch_2 = gui_mod.launch_gui
    gui_mod.launch_gui = _spy_gui
    try:
        rc_gui2 = cli.main(
            [
                "gui",
                str(board_xml),
                "--heatsink-file",
                str(sidecar),
                "--heatsink-rect",
                "1,-5,4,4",
            ]
        )
        assert rc_gui2 == 0
        assert gui_called["heatsink_side"] == "top"
        assert len(gui_called["heatsink_regions"]) == 3
    finally:
        gui_mod.launch_gui = orig_launch_2


