# Contributing to FabThermSim

Thank you for your interest in contributing to **FabThermSim**!

## Architecture Rule (Strategy C)

`FabThermSim` tracks [`PoeAlex/KiCad_Thermal_Sim`](https://github.com/PoeAlex/KiCad_Thermal_Sim) as an **unmodified git submodule** under `upstream/KiCad_Thermal_Sim/`:

- **Do not edit files inside `upstream/KiCad_Thermal_Sim/`** in FabThermSim pull requests.
- Solver/engine improvements belong upstream in `KiCad_Thermal_Sim`; IPC-2581 parsing, `pcbnew` compatibility shimming, board adaptation, and standalone CLI/GUI features belong under `src/fabthermsim/`.
- See [UPSTREAM_SYNC.md](UPSTREAM_SYNC.md) for the submodule sync workflow.

## Development Setup

```bash
git clone --recursive https://github.com/PoeAlex/FabThermSim.git
cd FabThermSim

# Build the optional (recommended) native C++/OpenMP acceleration core
python3 scripts/build_native.py

# Install in editable mode with test dependencies
pip install -e ".[dev]"
```

## Running Tests & Checks

```bash
# Run the full test suite (headless, no KiCad required)
THERMALSIM_HEADLESS=1 pytest -v

# Verify upstream submodule cleanliness and contract tests
python3 scripts/sync_upstream.py --dry-run --offline
```

To also run optional parity tests against local `.kicad_pcb` boards when `kicad-cli` is installed, set `FABTHERMSIM_REAL_BOARDS_DIR` to the directory containing those boards.

## Pull Requests

1. Keep changes focused and include unit tests under `tests/`.
2. Ensure `pytest -v` passes and `git -C upstream/KiCad_Thermal_Sim status --porcelain` is empty.
3. For IPC-2581 parser fixes, add a minimal synthetic XML fixture in `tests/` reproducing the vendor dialect or edge case.
