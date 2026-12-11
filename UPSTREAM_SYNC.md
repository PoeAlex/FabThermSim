# Upstream Synchronization Guide (Strategy C)

`FabThermSim` tracks [`PoeAlex/KiCad_Thermal_Sim`](https://github.com/PoeAlex/KiCad_Thermal_Sim) as an **unmodified upstream git submodule** at `upstream/KiCad_Thermal_Sim` (tracking branch `master`).

## Core Rules

1. **Zero Local Edits in `upstream/KiCad_Thermal_Sim`**: Never commit patches, hotfixes, or edits inside the submodule. All IPC-2581 parsing, `pcbnew` compatibility shimming, board adaptation, and standalone CLI/GUI wrappers live under `src/fabthermsim/`.
2. **Compiled Native Core Lives in Gitignored `native/bin/`**: `scripts/build_native.py` compiles `upstream/KiCad_Thermal_Sim/native/thermalsim_core.cpp` into `upstream/KiCad_Thermal_Sim/native/bin/` (`*.so` / `*.dll` / `*.dylib`), which is ignored by upstream `.gitignore`, so `git -C upstream/KiCad_Thermal_Sim status` stays completely clean.
3. **Contract-Gated Upgrades**: `tests/test_upstream_contract.py` verifies every upstream module, function signature, and `pcbnew` duck-typed board/primitive expectation required by `FabThermSim`.

## Sync Workflow

### 1. Check Upstream Status (Dry Run)

```bash
python3 scripts/sync_upstream.py --dry-run
```

This checks:
- Submodule cleanliness (`upstream/KiCad_Thermal_Sim` has zero uncommitted changes)
- Pending commits on `origin/master`
- Native C++/OpenMP core availability (`thermalsim_core_version()`)
- `tests/test_upstream_contract.py` and the full `pytest` suite

### 2. Pull Upstream Updates and Verify

```bash
python3 scripts/sync_upstream.py
```

This automates:
1. Ensuring the `FabThermSim` working tree and submodule are clean.
2. Running `git submodule update --remote upstream/KiCad_Thermal_Sim`.
3. Printing an `old_sha..new_sha` commit summary.
4. Rebuilding the C++/OpenMP native core via `scripts/build_native.py` whenever `thermalsim_core.cpp` changed (or if the binary is missing).
5. Running `tests/test_upstream_contract.py` followed by the full `pytest` suite.

### 3. Commit the Updated Submodule Pin

If the sync succeeds and all tests pass:

```bash
git add upstream/KiCad_Thermal_Sim
git commit -m "Bump upstream KiCad_Thermal_Sim to <short-sha>"
```

If an upstream contract test fails after pulling a newer upstream release, update `src/fabthermsim/pcbnew_shim.py`, `src/fabthermsim/board_adapter.py`, or `src/fabthermsim/upstream_bridge.py` to match the new upstream contract—never modify `upstream/KiCad_Thermal_Sim`.

## Current Upstream Baseline

- **Repository**: `https://github.com/PoeAlex/KiCad_Thermal_Sim.git`
- **Tracked Branch**: `master`
- **Initial Pin**: `v0.5.3` (`32e8028`)
- **Current Pin**: `v0.6.1` (`7bea4ef`)
- **Native Core ABI**: `v6` (`thermalsim_core.cpp` with OpenMP)
