"""Tests for ``scripts/build_release_zip.py``."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import zipfile

from fixtures.ipc2581_samples import REV_C_MULTILAYER_XML


REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = REPO_ROOT / "scripts" / "build_release_zip.py"


def _load_packager_module():
    spec = importlib.util.spec_from_file_location("build_release_zip", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["build_release_zip"] = module
    spec.loader.exec_module(module)
    return module


def test_read_project_and_upstream_versions() -> None:
    import fabthermsim

    mod = _load_packager_module()
    version = mod.read_project_version(REPO_ROOT / "pyproject.toml")
    assert version == "0.2.5"
    assert fabthermsim.__version__ == version
    upstream_ver = mod.read_upstream_version(REPO_ROOT / "upstream" / "KiCad_Thermal_Sim")
    assert upstream_ver != "unknown"
    assert "." in upstream_ver


def test_build_release_zip_minimal_runtime_layout_and_checksum(tmp_path: Path) -> None:
    mod = _load_packager_module()
    summary = mod.build_release_zip(repo_root=REPO_ROOT, output_dir=tmp_path)

    version = summary["version"]
    top = f"FabThermSim-v{version}"
    zip_path = Path(summary["zip_path"])
    sha_path = Path(summary["sha256_path"])

    assert zip_path.is_file()
    assert zip_path.name == f"{top}.zip"
    assert sha_path.is_file()
    assert sha_path.name == "SHA256SUMS.txt"

    expected_sha = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    assert summary["sha256"] == expected_sha
    assert sha_path.read_text(encoding="utf-8").strip() == f"{expected_sha}  {zip_path.name}"

    with zipfile.ZipFile(zip_path, "r") as zf:
        names = set(zf.namelist())

        # Every entry must live under FabThermSim-v<version>/
        assert all(name.startswith(f"{top}/") for name in names)

        # Required clean runtime layout
        expected_entries = [
            "README.md",
            "LICENSE",
            "requirements.txt",
            "FabThermSim.py",
            "FabThermSim.pyw",
            "assets/fabthermsim.png",
            "fabthermsim/__init__.py",
            "fabthermsim/__main__.py",
            "fabthermsim/api.py",
            "fabthermsim/board_adapter.py",
            "fabthermsim/board_canvas.py",
            "fabthermsim/board_view_model.py",
            "fabthermsim/cli.py",
            "fabthermsim/gui.py",
            "fabthermsim/pcbnew_shim.py",
            "fabthermsim/upstream_bridge.py",
            "fabthermsim/ipc2581/__init__.py",
            "fabthermsim/ipc2581/models.py",
            "fabthermsim/ipc2581/parser.py",
            "fabthermsim/ipc2581/primitives.py",
            "fabthermsim/ipc2581/stackup.py",
            "engine/KiCad_Thermal_Sim/__init__.py",
            "engine/KiCad_Thermal_Sim/capabilities.py",
            "engine/KiCad_Thermal_Sim/electrical_solver.py",
            "engine/KiCad_Thermal_Sim/geometry_mapper.py",
            "engine/KiCad_Thermal_Sim/gui_dialogs.py",
            "engine/KiCad_Thermal_Sim/headless_api.py",
            "engine/KiCad_Thermal_Sim/native_core.py",
            "engine/KiCad_Thermal_Sim/pwl_parser.py",
            "engine/KiCad_Thermal_Sim/simulation_core.py",
            "engine/KiCad_Thermal_Sim/stackup_parser.py",
            "engine/KiCad_Thermal_Sim/thermal_plugin.py",
            "engine/KiCad_Thermal_Sim/thermal_report.py",
            "engine/KiCad_Thermal_Sim/thermal_solver.py",
            "engine/KiCad_Thermal_Sim/visualization.py",
            "engine/KiCad_Thermal_Sim/workflow.py",
            "engine/KiCad_Thermal_Sim/LICENSE.txt",
            "engine/KiCad_Thermal_Sim/ThermalSim_icon.png",
        ]
        for rel in expected_entries:
            assert f"{top}/{rel}" in names, f"Missing expected entry: {rel}"

        # Prebuilt native libraries must be included if present in workspace
        native_bin_dir = REPO_ROOT / "upstream" / "KiCad_Thermal_Sim" / "native" / "bin"
        if native_bin_dir.is_dir():
            for bin_file in native_bin_dir.iterdir():
                if bin_file.is_file() and bin_file.suffix.lower() in {".dll", ".so", ".dylib"}:
                    rel_bin = f"engine/KiCad_Thermal_Sim/native/bin/{bin_file.name}"
                    assert f"{top}/{rel_bin}" in names
                    assert rel_bin in summary["metadata"]["native_binaries_included"]

        # Repo/dev files and non-runtime engine files MUST be excluded
        forbidden_exact = {
            f"{top}/pyproject.toml",
            f"{top}/UPSTREAM_SYNC.md",
            f"{top}/RELEASE_METADATA.json",
            f"{top}/engine/KiCad_Thermal_Sim/dependency_installer.py",
            f"{top}/engine/KiCad_Thermal_Sim/thermalsim_cli.py",
            f"{top}/engine/KiCad_Thermal_Sim/__main__.py",
            f"{top}/engine/KiCad_Thermal_Sim/AGENTS.md",
            f"{top}/engine/KiCad_Thermal_Sim/CLAUDE.md",
            f"{top}/engine/KiCad_Thermal_Sim/README.md",
            f"{top}/engine/KiCad_Thermal_Sim/benchmark_fast_engine.py",
            f"{top}/engine/KiCad_Thermal_Sim/benchmark_real_board.py",
            f"{top}/engine/KiCad_Thermal_Sim/build_pcm_package.py",
            f"{top}/engine/KiCad_Thermal_Sim/run_tests.py",
            f"{top}/engine/KiCad_Thermal_Sim/native/CMakeLists.txt",
            f"{top}/engine/KiCad_Thermal_Sim/native/thermalsim_core.cpp",
        }
        assert names.isdisjoint(forbidden_exact), f"Forbidden files found: {names & forbidden_exact}"

        for name in names:
            rel_inside = name[len(top) + 1 :]
            assert not rel_inside.startswith("scripts/"), f"Unexpected scripts/ entry: {name}"
            assert not rel_inside.startswith("src/"), f"Unexpected src/ wrapper entry: {name}"
            assert not rel_inside.startswith("tests/"), f"Unexpected tests/ entry: {name}"
            assert not rel_inside.startswith("upstream/"), f"Unexpected upstream/ entry: {name}"
            assert not rel_inside.startswith(".github/"), f"Unexpected .github/ entry: {name}"
            assert "/.git" not in name and not rel_inside.startswith(".git")
            assert "/__pycache__/" not in name
            assert not name.endswith((".pyc", ".pyo", ".pyd"))
            assert "/schema/" not in name
            assert "/tests/" not in name
            assert "/docs/" not in name
            assert "/dist/" not in name
            assert not name.endswith("CMakeLists.txt")
            assert not name.endswith("thermalsim_core.cpp")

        # End-user README must document universal native acceleration & must not contain developer/git instructions
        readme_text = zf.read(f"{top}/README.md").decode("utf-8")
        assert "FabThermSim.py" in readme_text
        assert "python3 FabThermSim.py inspect" in readme_text
        assert "sync-info" in readme_text
        assert "Native C++/OpenMP v6" in readme_text
        assert "Zero-SciPy" in readme_text
        assert "thermalsim_core.dll" in readme_text
        assert "libthermalsim_core.so" in readme_text
        assert "libthermalsim_core.dylib" in readme_text
        assert "--heatsink-side" in readme_text
        assert "pip install -r requirements.txt" in readme_text
        for dev_term in ("git clone", "sync_upstream", "pytest", "submodule"):
            assert dev_term not in readme_text.lower()

        # requirements.txt must list core runtime packages (zero scipy) and optional wxPython comment
        req_text = zf.read(f"{top}/requirements.txt").decode("utf-8")
        assert "numpy" in req_text
        assert "scipy" not in req_text.lower()
        assert "matplotlib" in req_text
        assert "wxPython" in req_text


def test_extracted_release_zip_runs_without_pythonpath_or_pcbnew(tmp_path: Path) -> None:
    mod = _load_packager_module()
    dist_dir = tmp_path / "dist"
    extract_dir = tmp_path / "extracted"
    summary = mod.build_release_zip(repo_root=REPO_ROOT, output_dir=dist_dir)

    with zipfile.ZipFile(summary["zip_path"], "r") as zf:
        zf.extractall(extract_dir)

    release_root = extract_dir / f"FabThermSim-v{summary['version']}"
    launcher = release_root / "FabThermSim.py"
    assert launcher.is_file()

    board_xml = tmp_path / "sample_board.xml"
    board_xml.write_text(REV_C_MULTILAYER_XML, encoding="utf-8")

    clean_env = dict(os.environ)
    clean_env.pop("PYTHONPATH", None)
    clean_env["THERMALSIM_HEADLESS"] = "1"

    # Run sync-info from outside the repo with no PYTHONPATH
    sync_proc = subprocess.run(
        [sys.executable, str(launcher), "sync-info"],
        cwd=str(tmp_path),
        env=clean_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert sync_proc.returncode == 0, sync_proc.stderr
    sync_payload = json.loads(sync_proc.stdout)
    assert sync_payload["status"] == "ok"
    assert sync_payload["pcbnew_shim_active"] is True
    assert Path(sync_payload["upstream_dir"]).resolve() == (
        release_root / "engine" / "KiCad_Thermal_Sim"
    ).resolve()
    assert sync_payload["capabilities"]["has_numpy"] is True
    assert isinstance(sync_payload["capabilities"]["has_scipy"], bool)
    assert isinstance(sync_payload["capabilities"]["has_native_csr"], bool)

    # Run inspect on an IPC-2581 board with no PYTHONPATH and no pcbnew
    inspect_proc = subprocess.run(
        [sys.executable, str(launcher), "inspect", str(board_xml)],
        cwd=str(tmp_path),
        env=clean_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert inspect_proc.returncode == 0, inspect_proc.stderr
    inspect_payload = json.loads(inspect_proc.stdout)
    assert inspect_payload["command"] == "inspect"
    assert inspect_payload["board"]["width_mm"] > 0.0
    assert inspect_payload["stackup"]["layer_count"] == 4
    assert len(inspect_payload["footprints"]) == 2
    assert any(c["name"].startswith("U1.") for c in inspect_payload["thermal_candidates"])


def test_build_release_zip_synthetic_tree_without_git_or_native_bin(tmp_path: Path) -> None:
    mod = _load_packager_module()
    fake_repo = tmp_path / "repo"
    out_dir = tmp_path / "dist"

    (fake_repo / "src" / "fabthermsim" / "__pycache__").mkdir(parents=True)
    (fake_repo / "scripts").mkdir(parents=True)
    upstream = fake_repo / "upstream" / "KiCad_Thermal_Sim"
    (upstream / "schema").mkdir(parents=True)
    (upstream / "native").mkdir(parents=True)
    (upstream / "tests" / "unit").mkdir(parents=True)
    (upstream / "docs").mkdir(parents=True)

    (fake_repo / "pyproject.toml").write_text('[project]\nname = "fabthermsim"\nversion = "9.9.9"\n', encoding="utf-8")
    (fake_repo / "README.md").write_text("# Dev README\n", encoding="utf-8")
    (fake_repo / "UPSTREAM_SYNC.md").write_text("# Sync\n", encoding="utf-8")
    (fake_repo / "LICENSE").write_text("MIT\n", encoding="utf-8")

    (fake_repo / "src" / "fabthermsim" / "__init__.py").write_text('__version__ = "9.9.9"\n', encoding="utf-8")
    (fake_repo / "src" / "fabthermsim" / "__pycache__" / "junk.pyc").write_bytes(b"pyc")

    (fake_repo / "scripts" / "build_native.py").write_text("# build\n", encoding="utf-8")
    (fake_repo / "scripts" / "sync_upstream.py").write_text("# sync\n", encoding="utf-8")
    (fake_repo / "scripts" / "build_release_zip.py").write_text("# zip\n", encoding="utf-8")

    (upstream / "__init__.py").write_text("# upstream\n", encoding="utf-8")
    (upstream / "headless_api.py").write_text('PLUGIN_VERSION = "0.6.0"\n', encoding="utf-8")
    (upstream / "run_tests.py").write_text("# dev only\n", encoding="utf-8")
    (upstream / "thermalsim_cli.py").write_text("# upstream cli\n", encoding="utf-8")
    (upstream / "dependency_installer.py").write_text("# installer\n", encoding="utf-8")
    (upstream / "schema" / "job.schema.json").write_text("{}\n", encoding="utf-8")
    (upstream / "native" / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.16)\n", encoding="utf-8")
    (upstream / "native" / "thermalsim_core.cpp").write_text("// cpp\n", encoding="utf-8")
    (upstream / "LICENSE.txt").write_text("MIT\n", encoding="utf-8")
    (upstream / "tests" / "unit" / "test_foo.py").write_text("# excluded\n", encoding="utf-8")
    (upstream / "docs" / "guide.md").write_text("# excluded\n", encoding="utf-8")

    summary = mod.build_release_zip(repo_root=fake_repo, output_dir=out_dir)
    assert summary["version"] == "9.9.9"
    assert summary["metadata"]["commit_sha"] == "unknown"
    assert summary["metadata"]["upstream_submodule_sha"] == "unknown"
    assert summary["metadata"]["upstream_version"] == "0.6.0"
    assert summary["metadata"]["native_binaries_included"] == []

    with zipfile.ZipFile(summary["zip_path"], "r") as zf:
        names = set(zf.namelist())
        assert "FabThermSim-v9.9.9/FabThermSim.py" in names
        assert "FabThermSim-v9.9.9/requirements.txt" in names
        assert "FabThermSim-v9.9.9/fabthermsim/__init__.py" in names
        assert "FabThermSim-v9.9.9/engine/KiCad_Thermal_Sim/headless_api.py" in names
        assert "FabThermSim-v9.9.9/pyproject.toml" not in names
        assert "FabThermSim-v9.9.9/UPSTREAM_SYNC.md" not in names
        assert "FabThermSim-v9.9.9/RELEASE_METADATA.json" not in names
        assert "FabThermSim-v9.9.9/engine/KiCad_Thermal_Sim/run_tests.py" not in names
        assert "FabThermSim-v9.9.9/engine/KiCad_Thermal_Sim/thermalsim_cli.py" not in names
        assert "FabThermSim-v9.9.9/engine/KiCad_Thermal_Sim/dependency_installer.py" not in names
        assert "FabThermSim-v9.9.9/engine/KiCad_Thermal_Sim/schema/job.schema.json" not in names
        assert "FabThermSim-v9.9.9/engine/KiCad_Thermal_Sim/native/CMakeLists.txt" not in names
        assert "FabThermSim-v9.9.9/engine/KiCad_Thermal_Sim/native/thermalsim_core.cpp" not in names
        assert "FabThermSim-v9.9.9/engine/KiCad_Thermal_Sim/tests/unit/test_foo.py" not in names
        assert "FabThermSim-v9.9.9/engine/KiCad_Thermal_Sim/docs/guide.md" not in names
        assert "FabThermSim-v9.9.9/fabthermsim/__pycache__/junk.pyc" not in names


def test_fabthermsim_launcher_direct_gui_and_cli_dispatch(
    tmp_path: Path, monkeypatch
) -> None:
    mod = _load_packager_module()
    dist_dir = tmp_path / "dist"
    extract_dir = tmp_path / "extracted"
    summary = mod.build_release_zip(repo_root=REPO_ROOT, output_dir=dist_dir)

    with zipfile.ZipFile(summary["zip_path"], "r") as zf:
        zf.extractall(extract_dir)

    release_root = extract_dir / f"FabThermSim-v{summary['version']}"
    launcher_path = release_root / "FabThermSim.py"
    assert launcher_path.is_file()

    # Run --help via subprocess with no PYTHONPATH
    clean_env = dict(os.environ)
    clean_env.pop("PYTHONPATH", None)
    help_proc = subprocess.run(
        [sys.executable, str(launcher_path), "--help"],
        cwd=str(tmp_path),
        env=clean_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert help_proc.returncode == 0
    assert "inspect" in help_proc.stdout

    # Load launcher module and test 0-arg, 1-file-arg, and CLI subcommand dispatch
    spec = importlib.util.spec_from_file_location("fabthermsim_launcher", launcher_path)
    assert spec is not None and spec.loader is not None
    launcher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(launcher)

    gui_calls = []
    cli_calls = []

    import fabthermsim.gui as gui_mod
    import fabthermsim.cli as cli_mod

    monkeypatch.setattr(gui_mod, "main", lambda argv=None: (gui_calls.append(list(argv or [])), 0)[1])
    monkeypatch.setattr(cli_mod, "main", lambda argv=None: (cli_calls.append(list(argv or [])), 0)[1])

    assert launcher.main([]) == 0
    assert gui_calls == [[]]
    assert cli_calls == []

    assert launcher.main(["path/to/board.xml"]) == 0
    assert gui_calls == [[], ["path/to/board.xml"]]
    assert cli_calls == []

    assert launcher.main(["inspect", "path/to/board.xml"]) == 0
    assert launcher.main(["--help"]) == 0
    assert launcher.main(["gui", "path/to/board.xml"]) == 0
    assert cli_calls == [
        ["inspect", "path/to/board.xml"],
        ["--help"],
        ["gui", "path/to/board.xml"],
    ]

    # Missing wxPython prints install hint and pauses when on Windows interactive console
    monkeypatch.setattr(gui_mod, "main", lambda argv=None: 1)
    monkeypatch.setattr(launcher.os, "name", "nt")
    monkeypatch.setattr(launcher.sys, "stdin", type("FakeTTY", (), {"isatty": lambda self: True})())
    prompted = []
    monkeypatch.setattr("builtins.input", lambda msg="": prompted.append(msg) or "")
    assert launcher.main([]) == 1
    assert prompted == ["Press Enter to exit..."]


def test_build_release_zip_native_bin_dir_cli_and_filtering(tmp_path: Path) -> None:
    import pytest

    mod = _load_packager_module()
    staging = tmp_path / "native_staging"
    staging.mkdir()
    (staging / "thermalsim_core.dll").write_bytes(b"MZ-fake-dll")
    (staging / "libthermalsim_core.so").write_bytes(b"\x7fELF-fake-so")
    (staging / "libthermalsim_core.dylib").write_bytes(b"\xca\xfe\xba\xbe-fake-dylib")
    # Non-distributable files in staging dir must be ignored
    (staging / "thermalsim_core.pdb").write_bytes(b"pdb")
    (staging / "thermalsim_core.cpp").write_text("// cpp\n", encoding="utf-8")

    out_dir = tmp_path / "out"
    rc = mod.main([
        "--repo-root",
        str(REPO_ROOT),
        "--output-dir",
        str(out_dir),
        "--version",
        "9.8.7",
        "--native-bin-dir",
        str(staging),
    ])
    assert rc == 0

    zip_path = out_dir / "FabThermSim-v9.8.7.zip"
    assert zip_path.is_file()
    with zipfile.ZipFile(zip_path, "r") as zf:
        names = set(zf.namelist())
        top = "FabThermSim-v9.8.7"
        assert zf.read(f"{top}/engine/KiCad_Thermal_Sim/native/bin/thermalsim_core.dll") == b"MZ-fake-dll"
        assert zf.read(f"{top}/engine/KiCad_Thermal_Sim/native/bin/libthermalsim_core.so") == b"\x7fELF-fake-so"
        assert zf.read(f"{top}/engine/KiCad_Thermal_Sim/native/bin/libthermalsim_core.dylib") == b"\xca\xfe\xba\xbe-fake-dylib"
        assert f"{top}/engine/KiCad_Thermal_Sim/native/bin/thermalsim_core.pdb" not in names
        assert f"{top}/engine/KiCad_Thermal_Sim/native/bin/thermalsim_core.cpp" not in names

    with pytest.raises(FileNotFoundError):
        mod.build_release_zip(
            repo_root=REPO_ROOT,
            output_dir=out_dir,
            native_bin_dir=tmp_path / "does_not_exist",
        )
