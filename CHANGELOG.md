# Changelog

All notable changes to **FabThermSim** are documented in this file.

## [0.2.5] - 2026-12-30

### Added
- **Tool Version in HTML Report & Summary**: Display `FabThermSim vX.Y.Z (ThermalSim vA.B.C)` in the HTML report header pill and metadata block (`Tool:`) for both GUI and headless runs, and record `fabthermsim_version` in `summary.json`.

### Fixed
- **Polygon Heatsink Mapping with Board Outlines**: Fix `TypeError: ufunc 'bitwise_or' not supported` during geometry mapping when polygon heatsink regions are combined with IPC-2581 board outlines/cutouts or non-grid-aligned board dimensions (re-initialize `state.heatsink_mask` as `bool` in `_rebuild_polygon_heatsink_mask()` before rasterizing zones, rectangles, and polygons, and re-clip against `state.board_fraction`).
- **Standalone Packaging**: Retain Matplotlib `LastResortHE-Regular.ttf` fallback font and `unittest` (required by `pyparsing`) in PyInstaller bundles, disable windowed error modal, and use zstd compression for Linux AppImage.

## [0.2.4] - 2026-12-19

### Added
- **Standalone Desktop Bundles (No Python Required)**:
  - **Windows (x64)**: Per-User Inno Setup installer (`FabThermSim-vX.Y.Z-Windows-x64-Setup.exe`, LZMA2/ultra64, no admin rights required, optional `.ipc2581`/`.cvg` association) and portable ZIP (`FabThermSim-vX.Y.Z-Windows-x64-Portable.zip`).
  - **Linux (x86_64)**: Self-contained AppImage (`FabThermSim-vX.Y.Z-Linux-x86_64.AppImage`, zstd-compressed).
  - **macOS (arm64)**: Standalone `.app` bundle (`FabThermSim-vX.Y.Z-macOS-arm64.zip`).
  - Trimmed PyInstaller `--onedir` spec (`packaging/fabthermsim.spec`) excluding unused `wx`, `matplotlib`, `fontTools`, `numpy`, locale, and sample-data bloat while preserving full `wx.adv`, `matplotlib` Agg PNG plotting, and Native C++/OpenMP v6 acceleration.
  - Automated frozen smoke tests in CI (`wx`, `wx.adv`, `matplotlib`, native ABI v6, and full `examples/demo_board.xml` simulation).
- **Desktop UX Polish**:
  - Custom high-resolution application icon (`assets/fabthermsim.png` and multi-size `assets/fabthermsim.ico`) applied to the main window, Windows EXE/installer, Linux AppImage, and macOS `.app` bundle.
  - Drag-and-drop IPC-2581 / `.kicad_pcb` board loading directly onto the main window.
  - **File → Open Recent** submenu persisting the last 8 opened boards per user.
  - Windowless `FabThermSim.pyw` launcher in the Universal Python ZIP and `[project.gui-scripts]` entrypoint for `fabthermsim-gui` in `pyproject.toml`.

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
