# Changelog

All notable changes to **FabThermSim** are documented in this file.

## [0.2.3] - 2026-12-14

### Added
- **IPC-2581 Sub-Cell Outlines & Cutouts**: Implemented `IPC2581Board.GetBoardPolygonOutlines()` and `GetBoardEdgesBoundingBox()` so non-rectangular `<Profile>` contours and cutouts map accurately to sub-cell board fractions.
- **Self-Contained Demo Board & Public-Release Documentation**: Added `examples/demo_board.xml`, `docs/images/demo_heatmap.png`, `CONTRIBUTING.md`, `CHANGELOG.md`, and `.github/ISSUE_TEMPLATE/bug_report.yml`.
- **Packaging & Test Hygiene**: Updated `requires-python` to `>=3.10`, added `[project.urls]` in `pyproject.toml`, and replaced hardcoded local sample board paths in tests with optional `FABTHERMSIM_REAL_BOARDS_DIR`.

### Fixed
- **Top-Side Heatsink (`heatsink_side="top"`)**: Extended Z-mirror wrappers in `upstream_bridge.py` to support `indexed_grid.build_indexed_operator` / `build_compressed_system`, blind-via `_barrels`, `junction_couplings`, `pad_probes`, transient `config.junctions`, `config.feedback`, and `SolverResult.T_peak`.

## [0.2.2] - 2026-12-12

### Added
- **Synced `KiCad_Thermal_Sim v0.6.2`**:
  - **Faster & Leaner Solver**: Spacing-aware multigrid coarsening (~40–50% fewer PCG iterations), lossless indexed column compression (`indexed_grid.py`) with dictionary-level Thomas factorization, fused native PCG direction updates, and active-edge native polygon rasterization.
  - **Improved Board & Transient Physics**: Sub-cell board outlines/cutouts & `Eco1.User` contacts, narrow trace copper fractions, via barrel height & heat capacity, anisotropic FR4 / custom material overrides, incremental transient electro-thermal feedback, optional 0D die thermal capacity (`junction_capacity_j_k`), fixed-offset sink `R_th,self`, and peak-vs-final transient reporting.
  - **GUI & Workflow**: Decimal comma support, Undo/Redo, reversible Group/Ungroup, persistent Pad Picker selection while filtering, quick flow pair/swap, automatic transient mode for PWL profiles, stackup cross-section preview, and memory pressure preflight warnings.

## [0.2.1] - 2026-12-11

### Added
- **Synced `KiCad_Thermal_Sim v0.6.1`**:
  - **Closed Enclosure Mode (`environment_mode` / `--environment-mode`)**: Couples top (`h_conv`) and uncovered bottom (`h_conv_bottom`) surfaces directly to the 0D enclosure/heatsink sink node (or fixed enclosure temperature) so 100% of PCB heat flows through the enclosure (`T_hs = T_amb + R_th,hs * P_total`), working both with and without a TIM pad, with TIM-pad vs. internal convection breakdown in the HTML report and `summary.json`.
  - **Specific Blocking Input Feedback**: Per-field GUI validation and detailed preflight messages identify exact invalid fields, missing pad names, unbalanced current nets (with amp imbalance), invalid power/PWL sources, and unwritable output paths.
  - **Automatic Settings Snapshot per Run**: Every GUI and headless simulation run automatically saves `thermal_sim_settings.json` inside its output directory alongside the report and results.

## [0.2.0] - 2026-12-10

### Added
- **Synced `KiCad_Thermal_Sim v0.6.0`**:
  - Multi-pad heat-source groups (`Area` / `Equal` distribution) with optional **`R_th,jc`** coupled as a **0D junction node** directly in the thermal solver (eliminating artificial `T_j < T_pad,max` uniform-flux artifacts; `R_th,jc` remains fully optional).
  - HTML report overhaul: visual stackup diagram, **Custom Stackup** header pill, interactive per-pad transient temperature chart (**Hotspot / Average / Junction (`T_j`)** toggle, legend filtering, and CSV export), and editable self-saving report notes (`Ctrl+S`, file-handle caching, auto-save).
  - In-dialog **Report Notes** tab (stays editable while solving via the inline footer progress bar), **Edit Report** live-save server, and **Custom Stackup** thickness override tab.
- **FabThermSim GUI & IPC-2581 Improvements**:
  - Default simulation output folder automatically resolves to the loaded IPC-2581 board's directory.
  - Resizable main workspace splitter and full `stack_info` propagation into the **Stackup** tab.
  - Deduplication of IPC-2581 vias and holes across `PadStack` and `DRILL` layers.
