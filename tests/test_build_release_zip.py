"""Tests for ``scripts/build_release_zip.py``."""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import zipfile

import pytest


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
    mod = _load_packager_module()
    version = mod.read_project_version(REPO_ROOT / "pyproject.toml")
    assert version == "0.1.0"
    upstream_ver = mod.read_upstream_version(REPO_ROOT / "upstream" / "KiCad_Thermal_Sim")
    assert upstream_ver != "unknown"
    assert "." in upstream_ver


def test_build_release_zip_contents_and_checksum(tmp_path: Path) -> None:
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

    # Verify SHA256SUMS.txt matches actual file digest
    expected_sha = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    assert summary["sha256"] == expected_sha
    sha_line = sha_path.read_text(encoding="utf-8").strip()
    assert sha_line == f"{expected_sha}  {zip_path.name}"

    with zipfile.ZipFile(zip_path, "r") as zf:
        names = set(zf.namelist())

        # All entries live under the single clean top-level folder
        assert all(name.startswith(f"{top}/") for name in names)

        # Required top-level & scripts
        for rel in (
            "pyproject.toml",
            "README.md",
            "UPSTREAM_SYNC.md",
            "LICENSE",
            "RELEASE_METADATA.json",
            "scripts/build_native.py",
            "scripts/sync_upstream.py",
            "scripts/build_release_zip.py",
            "src/fabthermsim/__init__.py",
            "src/fabthermsim/cli.py",
            "src/fabthermsim/api.py",
            "src/fabthermsim/upstream_bridge.py",
            "src/fabthermsim/board_canvas.py",
            "src/fabthermsim/board_view_model.py",
            "upstream/KiCad_Thermal_Sim/__init__.py",
            "upstream/KiCad_Thermal_Sim/headless_api.py",
            "upstream/KiCad_Thermal_Sim/native_core.py",
            "upstream/KiCad_Thermal_Sim/schema/job.schema.json",
            "upstream/KiCad_Thermal_Sim/schema/summary.schema.json",
            "upstream/KiCad_Thermal_Sim/native/CMakeLists.txt",
            "upstream/KiCad_Thermal_Sim/native/thermalsim_core.cpp",
            "upstream/KiCad_Thermal_Sim/LICENSE.txt",
            "upstream/KiCad_Thermal_Sim/ThermalSim_icon.png",
        ):
            assert f"{top}/{rel}" in names, f"Missing expected entry: {rel}"

        # Exclusions must never appear
        for name in names:
            assert "/__pycache__/" not in name
            assert not name.endswith((".pyc", ".pyo", ".pyd"))
            assert "/.git/" not in name and not name.endswith("/.git")
            assert "/upstream/KiCad_Thermal_Sim/tests/" not in name
            assert "/upstream/KiCad_Thermal_Sim/docs/" not in name
            assert "/upstream/KiCad_Thermal_Sim/dist/" not in name
            for excluded_script in (
                "benchmark_fast_engine.py",
                "benchmark_real_board.py",
                "build_pcm_package.py",
                "run_tests.py",
            ):
                assert not name.endswith(f"upstream/KiCad_Thermal_Sim/{excluded_script}")

        # Validate RELEASE_METADATA.json
        metadata = json.loads(zf.read(f"{top}/RELEASE_METADATA.json").decode("utf-8"))
        assert metadata["version"] == version
        assert len(metadata["commit_sha"]) >= 7 and metadata["commit_sha"] != "unknown"
        assert (
            len(metadata["upstream_submodule_sha"]) >= 7
            and metadata["upstream_submodule_sha"] != "unknown"
        )
        assert metadata["upstream_version"] == mod.read_upstream_version(
            REPO_ROOT / "upstream" / "KiCad_Thermal_Sim"
        )
        assert isinstance(metadata["native_binaries_included"], list)
        assert metadata["built_at_utc"].endswith("Z")

        # If native binary exists in workspace, it must be included & recorded
        native_bin_dir = REPO_ROOT / "upstream" / "KiCad_Thermal_Sim" / "native" / "bin"
        if native_bin_dir.is_dir():
            for bin_file in native_bin_dir.iterdir():
                if bin_file.is_file():
                    rel_bin = f"upstream/KiCad_Thermal_Sim/native/bin/{bin_file.name}"
                    assert f"{top}/{rel_bin}" in names
                    assert rel_bin in metadata["native_binaries_included"]


def test_build_release_zip_synthetic_tree_without_git_or_native_bin(tmp_path: Path) -> None:
    mod = _load_packager_module()
    fake_repo = tmp_path / "repo"
    out_dir = tmp_path / "dist"

    # Populate minimal valid repository layout
    (fake_repo / "src" / "fabthermsim" / "__pycache__").mkdir(parents=True)
    (fake_repo / "scripts").mkdir(parents=True)
    upstream = fake_repo / "upstream" / "KiCad_Thermal_Sim"
    (upstream / "schema").mkdir(parents=True)
    (upstream / "native").mkdir(parents=True)
    (upstream / "tests" / "unit").mkdir(parents=True)
    (upstream / "docs").mkdir(parents=True)

    (fake_repo / "pyproject.toml").write_text('[project]\nname = "fabthermsim"\nversion = "9.9.9"\n', encoding="utf-8")
    (fake_repo / "README.md").write_text("# FabThermSim\n", encoding="utf-8")
    (fake_repo / "UPSTREAM_SYNC.md").write_text("# Sync\n", encoding="utf-8")
    (fake_repo / "LICENSE").write_text("MIT\n", encoding="utf-8")

    (fake_repo / "src" / "fabthermsim" / "__init__.py").write_text('__version__ = "9.9.9"\n', encoding="utf-8")
    (fake_repo / "src" / "fabthermsim" / "__pycache__" / "junk.pyc").write_bytes(b"pyc")

    (fake_repo / "scripts" / "build_native.py").write_text("# build\n", encoding="utf-8")
    (fake_repo / "scripts" / "sync_upstream.py").write_text("# sync\n", encoding="utf-8")
    (fake_repo / "scripts" / "build_release_zip.py").write_text("# zip\n", encoding="utf-8")

    (upstream / "__init__.py").write_text("# upstream\n", encoding="utf-8")
    (upstream / "headless_api.py").write_text('PLUGIN_VERSION = "0.5.9"\n', encoding="utf-8")
    (upstream / "run_tests.py").write_text("# dev only\n", encoding="utf-8")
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
    assert summary["metadata"]["upstream_version"] == "0.5.9"
    assert summary["metadata"]["native_binaries_included"] == []

    with zipfile.ZipFile(summary["zip_path"], "r") as zf:
        names = set(zf.namelist())
        assert "FabThermSim-v9.9.9/upstream/KiCad_Thermal_Sim/headless_api.py" in names
        assert "FabThermSim-v9.9.9/upstream/KiCad_Thermal_Sim/run_tests.py" not in names
        assert "FabThermSim-v9.9.9/upstream/KiCad_Thermal_Sim/tests/unit/test_foo.py" not in names
        assert "FabThermSim-v9.9.9/upstream/KiCad_Thermal_Sim/docs/guide.md" not in names
        assert "FabThermSim-v9.9.9/src/fabthermsim/__pycache__/junk.pyc" not in names
