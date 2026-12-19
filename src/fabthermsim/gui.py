"""Standalone wxPython desktop application for FabThermSim.

Reuses upstream ``KiCad_Thermal_Sim.gui_dialogs.SettingsDialog``,
``PadPickerDialog``, and ``ThermalPlugin`` simulation/preview/report workflows
while adding a standalone IPC-2581 file loader, board & stackup summary view,
and an interactive "Define Heatsink Region(s)" dialog for IPC-2581 boards
without a ``User.Eco1`` thermal-pad layer.

``wxPython`` is an optional dependency; importing this module in CLI-only
environments succeeds without ``wx`` installed.
"""

from __future__ import annotations

import argparse
import copy
import gc
import inspect
import json
import os
from pathlib import Path
import sys
import traceback
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

from . import api, upstream_bridge
from .board_canvas import create_board_viewer_widget_class
from .board_view_model import BoardSelectionState, BoardViewModel
from .ipc2581 import IPC2581Document, parse_ipc2581


HEATSINK_SIDE_OPTIONS: Tuple[Tuple[str, str], ...] = (
    ("bottom", "Bottom (B.Cu)"),
    ("top", "Top (F.Cu)"),
)


def normalize_heatsink_side(value: Optional[str]) -> str:
    """Normalize a heatsink side value to ``'bottom'`` or ``'top'``."""
    api_fn = getattr(api, "normalize_heatsink_side", None)
    if callable(api_fn):
        return str(api_fn(value))
    raw = str(value or "bottom").strip().lower()
    if raw in ("bottom", "b.cu", "bcu", "bot"):
        return "bottom"
    if raw in ("top", "f.cu", "fcu"):
        return "top"
    raise ValueError(
        f"Unsupported heatsink_side {value!r}; expected 'bottom' or 'top'."
    )


def _heatsink_side_label(side: str) -> str:
    norm = normalize_heatsink_side(side)
    for key, label in HEATSINK_SIDE_OPTIONS:
        if key == norm:
            return label
    return "Bottom (B.Cu)"


def _heatsink_side_index(side: str) -> int:
    norm = normalize_heatsink_side(side)
    for idx, (key, _) in enumerate(HEATSINK_SIDE_OPTIONS):
        if key == norm:
            return idx
    return 0


WX_INSTALL_MESSAGE = (
    "wxPython is required for the FabThermSim desktop GUI.\n"
    "Install it with:\n"
    "  pip install 'fabthermsim[gui]'\n"
    "or:\n"
    "  pip install wxPython"
)


def _find_app_icon_path() -> Optional[Path]:
    """Locate the FabThermSim application icon PNG across dev, ZIP, and frozen layouts."""
    candidates: List[Path] = []
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / "assets" / "fabthermsim.png")
        exe_dir = Path(sys.executable).resolve().parent
        candidates.append(exe_dir / "_internal" / "assets" / "fabthermsim.png")
        candidates.append(exe_dir / "assets" / "fabthermsim.png")

    pkg_dir = Path(__file__).resolve().parent
    candidates.append(pkg_dir.parent.parent / "assets" / "fabthermsim.png")
    candidates.append(pkg_dir.parent / "assets" / "fabthermsim.png")
    try:
        candidates.append(upstream_bridge.get_upstream_dir() / "ThermalSim_icon.png")
    except Exception:
        pass

    for path in candidates:
        if path.is_file():
            return path
    return None


def _recent_boards_config_path() -> Optional[Path]:
    """Return the per-user ``recent_boards.json`` path, or ``None`` if disabled."""
    if os.environ.get("FABTHERMSIM_NO_CONFIG") == "1":
        return None
    if os.name == "nt":
        base = os.environ.get("APPDATA")
        if base:
            return Path(base) / "FabThermSim" / "recent_boards.json"
        return Path.home() / "AppData" / "Roaming" / "FabThermSim" / "recent_boards.json"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "FabThermSim" / "recent_boards.json"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base_dir = Path(xdg) if xdg else (Path.home() / ".config")
    return base_dir / "fabthermsim" / "recent_boards.json"


def _load_recent_boards(max_items: int = 8) -> List[str]:
    """Load the deduplicated list of recently opened board paths."""
    cfg_path = _recent_boards_config_path()
    if cfg_path is None or not cfg_path.is_file():
        return []
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            return []
        result: List[str] = []
        seen = set()
        for item in data:
            if not isinstance(item, str) or not item.strip():
                continue
            if item in seen:
                continue
            seen.add(item)
            result.append(item)
            if len(result) >= max_items:
                break
        return result
    except Exception:
        return []


def _record_recent_board(path: str, max_items: int = 8) -> List[str]:
    """Prepend ``path`` to the recent boards list and persist it best-effort."""
    resolved = str(Path(path).resolve()) if path else ""
    existing = _load_recent_boards(max_items=max_items * 2)
    updated: List[str] = []
    if resolved:
        updated.append(resolved)
    for item in existing:
        if item != resolved:
            updated.append(item)
        if len(updated) >= max_items:
            break
    cfg_path = _recent_boards_config_path()
    if cfg_path is not None:
        try:
            cfg_path.parent.mkdir(parents=True, exist_ok=True)
            cfg_path.write_text(json.dumps(updated, indent=2) + "\n", encoding="utf-8")
        except Exception:
            pass
    return updated


def _import_wx(wx_module: Optional[Any] = None) -> Optional[Any]:
    """Return the active ``wx`` module or ``None`` if ``wxPython`` is unavailable."""
    if wx_module is not None:
        return wx_module
    try:
        import wx  # type: ignore[import-not-found]

        return wx
    except ImportError:
        return None


def _format_pad_descriptor_label(desc: Dict[str, Any]) -> str:
    """Format a pad descriptor as ``name [net]`` without duplicating the net suffix."""
    nm = str(desc.get("name", ""))
    net = str(desc.get("net_name", "") or "")
    if net and f"[{net}]" not in nm:
        return f"{nm} [{net}]"
    return nm


def _count_eco1_drawings(board: Any, eco1_layer_id: Optional[int]) -> int:
    """Count graphic drawings on ``User.Eco1`` on ``board``."""
    if eco1_layer_id is None:
        return 0
    try:
        drawings = list(board.GetDrawings() if hasattr(board, "GetDrawings") else [])
    except Exception:
        return 0
    count = 0
    for item in drawings:
        try:
            if int(item.GetLayer()) == int(eco1_layer_id):
                count += 1
        except Exception:
            continue
    return count


def _count_board_zones(board: Any) -> int:
    """Return the number of non-keepout copper zones on ``board``."""
    try:
        zones = list(board.Zones() if hasattr(board, "Zones") else board.GetZones())
    except Exception:
        return 0
    total = 0
    for zone in zones:
        try:
            if getattr(zone, "GetIsRuleArea", lambda: False)():
                continue
            if getattr(zone, "GetIsKeepout", lambda: False)():
                continue
            total += 1
        except Exception:
            continue
    return total


class StandaloneThermalController:
    """Controller bridging an IPC-2581 board with upstream ``ThermalPlugin`` and dialogs.

    Parameters
    ----------
    wx_module : module, optional
        Optional ``wx`` module override (primarily for headless testing).
    """

    def __init__(self, wx_module: Optional[Any] = None) -> None:
        self.wx = _import_wx(wx_module)
        if self.wx is None:
            raise ImportError(WX_INSTALL_MESSAGE)

        # Ensure upstream modules load in GUI mode with pure-Python pcbnew_shim
        # so KiCad's C++ ActionPlugin/wx image-handler globals are never touched.
        os.environ["THERMALSIM_HEADLESS"] = "0"
        if wx_module is not None and "wx" not in sys.modules:
            sys.modules["wx"] = wx_module

        upstream_bridge.init_upstream(headless=False, force_shim=True)
        self._thermal_plugin_mod = upstream_bridge.get_thermal_plugin()
        self._gui_dialogs_mod = upstream_bridge.get_gui_dialogs()
        self._stackup_parser_mod = upstream_bridge.get_stackup_parser()
        self._sim_core_mod = upstream_bridge.get_simulation_core()

        self._orig_pad_picker_cls = getattr(
            self._gui_dialogs_mod, "PadPickerDialog", None
        )

        self.plugin = self._thermal_plugin_mod.ThermalPlugin()
        self.plugin.defaults()

        self.board_path: Optional[str] = None
        self.document: Optional[IPC2581Document] = None
        self.board: Optional[Any] = None
        self.heatsink_regions: List[Dict[str, Any]] = []
        self.heatsink_side: str = "bottom"
        self.stackup_override: Optional[Dict[str, Any]] = None

        self.copper_ids: List[int] = []
        self.layer_names: List[str] = []
        self.stack_info: Dict[str, Any] = {}
        self.stackup_details: str = ""
        self.bbox: Any = None
        self.suggested_res: float = 0.5
        self.board_pads: List[Dict[str, Any]] = []
        self.board_summary: Dict[str, Any] = {}
        self.view_model: Optional[BoardViewModel] = None
        self.selection_state: Optional[BoardSelectionState] = None
        self.host_window: Optional[Any] = None

    def get_engine_status(self) -> Dict[str, Any]:
        """Return active compute engine capability flags and human-readable status label."""
        info: Dict[str, Any] = {}
        try:
            info = upstream_bridge.get_upstream_info() or {}
        except Exception:
            info = {}
        caps = info.get("capabilities") if isinstance(info, dict) else {}
        if not isinstance(caps, dict):
            caps = {}

        has_native_core = bool(caps.get("has_native_core", False))
        has_native_mg = bool(caps.get("has_native_mg", False))
        has_native_compact = bool(caps.get("has_native_compact", False))
        has_native_pcg = bool(caps.get("has_native_pcg", False))
        has_native_zline = bool(caps.get("has_native_zline", False))
        raw_ver = caps.get("native_core_version")
        native_core_version: Optional[int]
        try:
            native_core_version = int(raw_ver) if raw_ver is not None else None
        except (TypeError, ValueError):
            native_core_version = None

        if has_native_core:
            ver = native_core_version
            if ver is None:
                if has_native_zline:
                    ver = 5
                elif has_native_pcg:
                    ver = 4
                elif has_native_compact:
                    ver = 3
                elif has_native_mg:
                    ver = 2
            ver_txt = f" v{ver}" if ver is not None else ""
            label = f"Engine: Native C++/OpenMP{ver_txt} (multi-core)"
        else:
            label = "Engine: NumPy/SciPy fallback (single-core \u2014 native core unavailable)"

        return {
            "has_native_core": has_native_core,
            "native_core_version": native_core_version,
            "has_native_mg": has_native_mg,
            "has_native_compact": has_native_compact,
            "has_native_pcg": has_native_pcg,
            "has_native_zline": has_native_zline,
            "label": label,
        }

    def _clear_plugin_caches(self) -> None:
        """Reset upstream solver/geometry caches when board or heatsink changes."""
        for attr in ("operator_cache", "factorization_cache", "electrical_cache"):
            cache = getattr(self.plugin, attr, None)
            if cache is not None and hasattr(cache, "clear"):
                cache.clear()
        gcache = getattr(self.plugin, "geometry_cache", None)
        if gcache is not None:
            if hasattr(gcache, "clear"):
                gcache.clear()
            else:
                gcache.key = None
                gcache.value = None
        gc.collect()

    def _estimate_run_nodes(
        self,
        eff_settings: Dict[str, Any],
        focus_pads: Sequence[Any] = (),
    ) -> int:
        """Return estimated solver node count for ``eff_settings`` (0 if unavailable)."""
        if self.bbox is None or not self.copper_ids:
            return 0
        try:
            req_res = float(eff_settings.get("res") or self.suggested_res or 0.5)
            est = self._sim_core_mod.estimate_solver_grid(
                self.bbox,
                req_res,
                eff_settings,
                len(self.copper_ids),
                focus_pads=list(focus_pads),
            )
            return int(getattr(est, "nodes", 0) or 0)
        except Exception:
            return 0

    def _is_large_simulation(
        self,
        eff_settings: Dict[str, Any],
        focus_pads: Sequence[Any] = (),
        *,
        threshold_nodes: int = 5_000_000,
    ) -> Tuple[bool, int]:
        """Return ``(is_large, est_nodes)`` for cache/RAM management before solving."""
        est_nodes = self._estimate_run_nodes(eff_settings, focus_pads)
        if est_nodes >= threshold_nodes:
            return True, est_nodes
        detail = str(eff_settings.get("grid_detail_level") or "").strip().lower()
        try:
            budget = int(eff_settings.get("grid_node_budget") or 0)
        except (TypeError, ValueError):
            budget = 0
        if detail == "custom" and budget >= threshold_nodes and est_nodes == 0:
            return True, est_nodes
        return False, est_nodes

    def _refresh_board_metadata(self) -> None:
        """Extract stackup, pads, bounding box, and summary metadata from ``self.board``."""
        if self.board is None:
            return
        board = self.board
        copper_ids, layer_names = self.plugin._detect_copper_layers(board)
        stack_info = self._stackup_parser_mod.parse_stackup_from_board_file(board)

        copper_ids_stack = (
            stack_info.get("copper_ids") if isinstance(stack_info, dict) else None
        )
        detected_names = dict(zip(copper_ids, layer_names))
        valid_stack_ids = [
            lid for lid in (copper_ids_stack or []) if lid in detected_names
        ]
        if len(valid_stack_ids) >= 2:
            copper_ids = valid_stack_ids
            layer_names = [detected_names[lid] for lid in copper_ids]

        try:
            bbox = board.GetBoundingBox()
        except Exception:
            bbox = board.ComputeBoundingBox(True)

        w_mm = float(bbox.GetWidth()) * 1e-6
        h_mm = float(bbox.GetHeight()) * 1e-6
        x_min_mm = float(bbox.GetX()) * 1e-6
        y_min_mm = float(bbox.GetY()) * 1e-6
        suggested_res = self.plugin._calculate_suggested_resolution(
            w_mm, h_mm, len(copper_ids)
        )

        self.copper_ids = copper_ids
        self.layer_names = layer_names
        self.stack_info = stack_info if isinstance(stack_info, dict) else {}
        self.stackup_details = (
            self._stackup_parser_mod.format_stackup_report_um(self.stack_info)
            if self.stack_info
            else ""
        )
        self.bbox = bbox
        self.suggested_res = float(suggested_res)

        self.plugin.board = board
        self.plugin.copper_ids = copper_ids
        self.plugin.bbox = bbox
        self.plugin.stack_info = self.stack_info
        self.plugin.pads_list = []
        self.plugin.last_zone_refill_s = 0.0

        self.board_pads = self.plugin._collect_board_pad_descriptors(board)

        footprints = list(
            board.Footprints() if hasattr(board, "Footprints") else board.GetFootprints()
        )
        nets = {
            str(p.get("net_name", "")).strip()
            for p in self.board_pads
            if str(p.get("net_name", "")).strip()
        }
        pcb_mod = upstream_bridge.ensure_pcbnew_shim()
        eco1_id = getattr(pcb_mod, "Eco1_User", None)
        total_eco1 = _count_eco1_drawings(board, eco1_id)
        native_eco1 = max(0, total_eco1 - len(self.heatsink_regions))

        setattr(board, "heatsink_side", self.heatsink_side)

        self.board_summary = {
            "board_path": str(self.board_path or ""),
            "board_name": os.path.basename(self.board_path) if self.board_path else "Unsaved board",
            "width_mm": w_mm,
            "height_mm": h_mm,
            "x_min_mm": x_min_mm,
            "y_min_mm": y_min_mm,
            "layer_count": len(copper_ids),
            "layers": list(layer_names),
            "board_thickness_mm": self.stack_info.get("board_thickness_mm"),
            "component_count": len(footprints),
            "pad_count": len(self.board_pads),
            "net_count": len(nets),
            "zone_count": _count_board_zones(board),
            "native_eco1_count": native_eco1,
            "custom_heatsink_count": len(self.heatsink_regions),
            "total_eco1_count": total_eco1,
            "heatsink_side": self.heatsink_side,
            "suggested_res_mm": self.suggested_res,
        }

        self.view_model = BoardViewModel.from_board(
            board,
            copper_ids=copper_ids,
            layer_names=layer_names,
            board_pads=self.board_pads,
            heatsink_regions=self.heatsink_regions,
        )
        if hasattr(self.view_model, "update_heatsink_side"):
            self.view_model.update_heatsink_side(self.heatsink_side)
        else:
            self.view_model.heatsink_side = self.heatsink_side
        if self.selection_state is None:
            self.selection_state = BoardSelectionState.from_view_model(self.view_model)
        else:
            self.selection_state.sync_with_view_model(self.view_model)

    def _load_board_with_side(self, source: Any) -> Any:
        """Call ``upstream_bridge.load_board`` passing ``heatsink_side`` when supported."""
        kwargs: Dict[str, Any] = {
            "heatsink_regions": self.heatsink_regions or None,
            "stackup_override": self.stackup_override,
        }
        try:
            params = inspect.signature(upstream_bridge.load_board).parameters
            if "heatsink_side" in params:
                kwargs["heatsink_side"] = self.heatsink_side
        except (TypeError, ValueError):
            pass
        board = upstream_bridge.load_board(source, **kwargs)
        setattr(board, "heatsink_side", self.heatsink_side)
        return board

    def _save_heatsink_sidecar(self) -> None:
        """Persist current TIM heatsink geometry and side to ``<board_stem>.fabthermsim.json``."""
        if not self.board_path or self.board is None:
            return
        try:
            sidecar_path = api.default_heatsink_sidecar_path(self.board_path)
            api.save_heatsink_geometry(
                sidecar_path,
                self.heatsink_regions,
                heatsink_side=self.heatsink_side,
                board_name=Path(self.board_path).name,
            )
        except OSError:
            pass

    def load_file(
        self,
        board_path: str | Path,
        heatsink_regions: Optional[Sequence[api.HeatsinkRegionInput]] = None,
        stackup_override: Optional[Dict[str, Any]] = None,
        heatsink_side: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Load an IPC-2581 (or KiCad) file and return its board summary.

        Parameters
        ----------
        board_path : str or pathlib.Path
            Path to ``.xml``, ``.cvg``, ``.zip``, or ``.kicad_pcb``.
        heatsink_regions : sequence, optional
            Optional initial heatsink rectangles in KiCad Y-down mm.
        stackup_override : dict, optional
            Optional stackup thickness overrides.
        heatsink_side : str, optional
            Optional heatsink side (``'bottom'`` or ``'top'``).

        Returns
        -------
        dict
            Board summary metadata dictionary.
        """
        path_obj = Path(str(board_path))
        if not path_obj.exists():
            raise FileNotFoundError(f"Board file not found: {path_obj}")

        self.document = None
        self.board = None
        self.view_model = None
        self.plugin.board = None
        self.plugin.bbox = None
        self._clear_plugin_caches()
        self.board_path = str(path_obj)
        sidecar_data: Optional[Dict[str, Any]] = None
        if heatsink_regions is None or heatsink_side is None:
            sidecar_path = api.default_heatsink_sidecar_path(path_obj)
            if sidecar_path.is_file():
                try:
                    sidecar_data = api.load_heatsink_geometry(sidecar_path)
                except (OSError, ValueError):
                    sidecar_data = None

        if heatsink_regions is not None:
            self.heatsink_regions = api.normalize_heatsink_regions(heatsink_regions)
        elif sidecar_data is not None:
            self.heatsink_regions = list(sidecar_data["heatsink_regions"])
        else:
            self.heatsink_regions = []

        self.stackup_override = dict(stackup_override) if stackup_override else None
        if heatsink_side is not None:
            self.heatsink_side = normalize_heatsink_side(heatsink_side)
        elif sidecar_data is not None:
            self.heatsink_side = sidecar_data["heatsink_side"]
        else:
            self.heatsink_side = "bottom"

        if upstream_bridge.is_ipc2581_path(path_obj):
            self.document = parse_ipc2581(path_obj)
            self.board = self._load_board_with_side(self.document)
        else:
            self.document = None
            self.board = self._load_board_with_side(path_obj)

        self._refresh_board_metadata()
        return dict(self.board_summary)

    def set_heatsink_side(self, side: Optional[str]) -> Dict[str, Any]:
        """Set active heatsink side (``'bottom'`` or ``'top'``) and sync board/view model."""
        norm = normalize_heatsink_side(side)
        self.heatsink_side = norm
        self._clear_plugin_caches()
        if self.board is not None:
            setattr(self.board, "heatsink_side", norm)
        if self.view_model is not None:
            if hasattr(self.view_model, "update_heatsink_side"):
                self.view_model.update_heatsink_side(norm)
            else:
                self.view_model.heatsink_side = norm
                self.view_model.heatsink_version += 1
        self._save_heatsink_sidecar()
        if self.board_summary:
            self.board_summary["heatsink_side"] = norm
            return dict(self.board_summary)
        return {"heatsink_side": norm}

    def set_heatsink_regions(
        self, regions: Sequence[api.HeatsinkRegionInput]
    ) -> Dict[str, Any]:
        """Replace custom heatsink rectangles/polygons on the loaded board and refresh metadata."""
        if self.board is None:
            raise RuntimeError("Load a PCB file before defining heatsink regions.")

        self.heatsink_regions = api.normalize_heatsink_regions(regions)
        self._clear_plugin_caches()

        if self.document is not None:
            self.board = self._load_board_with_side(self.document)
        elif self.board_path:
            self.board = self._load_board_with_side(self.board_path)

        self._refresh_board_metadata()
        self._save_heatsink_sidecar()
        return dict(self.board_summary)

    def add_heatsink_region(
        self, region: api.HeatsinkRegionInput
    ) -> Dict[str, Any]:
        """Append one custom heatsink rectangle or polygon and refresh the loaded board."""
        norm = api.normalize_heatsink_regions([region])
        return self.set_heatsink_regions(list(self.heatsink_regions) + norm)

    def get_selected_pad_descriptors(self) -> List[Dict[str, Any]]:
        """Return upstream-compatible pad descriptors selected on the 2D board."""
        if self.view_model is None or self.selection_state is None:
            return []
        return self.selection_state.get_selected_descriptors(self.view_model)

    def set_selected_pad_keys(self, pad_keys: Sequence[str]) -> List[str]:
        """Programmatically select pads by ``pad_key`` on the active selection state."""
        if self.selection_state is None:
            self.selection_state = (
                BoardSelectionState.from_view_model(self.view_model)
                if self.view_model is not None
                else BoardSelectionState()
            )
        return self.selection_state.set_selected_pads(pad_keys)

    def _default_output_dir(self) -> str:
        """Compute default output folder adjacent to the loaded board."""
        board_dir = os.path.dirname(os.path.abspath(self.board_path)) if self.board_path else ""
        if board_dir:
            return os.path.join(board_dir, "ThermalSim_results")
        last_settings = self.plugin._load_settings()
        saved_out = (
            last_settings.get("output_dir") if isinstance(last_settings, dict) else None
        )
        if saved_out and os.path.isdir(saved_out):
            return str(saved_out)
        return os.path.join(
            os.path.expanduser("~"), "Documents", "ThermalSim_results"
        )

    def pick_pads(
        self,
        parent_window: Optional[Any] = None,
        initial_net: str = "",
        title: str = "Pick Pads from Board",
    ) -> List[Dict[str, Any]]:
        """Open upstream ``PadPickerDialog`` so users can pick heat-source/current pads."""
        if not self.board_pads:
            self.wx.MessageBox(
                "No copper pads were found on the loaded board.",
                "FabThermSim",
            )
            return []
        picker = self._gui_dialogs_mod.PadPickerDialog(
            parent_window, self.board_pads, initial_net=initial_net, title=title
        )
        try:
            if picker.ShowModal() != self.wx.ID_OK:
                return []
            return list(picker.get_selected_pads())
        finally:
            picker.Destroy()

    def build_settings_dialog_kwargs(
        self, parent_window: Optional[Any] = None
    ) -> Dict[str, Any]:
        """Build keyword arguments for upstream ``SettingsDialog``."""
        if self.board is None:
            raise RuntimeError("No board loaded.")

        board = self.board
        copper_ids = self.copper_ids
        layer_names = self.layer_names
        bbox = self.bbox
        stack_info = self.stack_info
        pads_list: List[Any] = []
        selected_descs = self.get_selected_pad_descriptors()
        pad_names: List[str] = [
            _format_pad_descriptor_label(d) for d in selected_descs
        ]
        initial_power_pads: List[Dict[str, Any]] = [dict(d) for d in selected_descs]
        default_output_dir = self._default_output_dir()

        defaults = self.plugin._load_settings()
        if not isinstance(defaults, dict):
            defaults = {}
        defaults = dict(defaults)
        if self.board_path:
            defaults["output_dir"] = default_output_dir
        if selected_descs:
            defaults.pop("power_pads", None)
        if self.heatsink_regions:
            defaults["use_heatsink"] = True
        defaults["heatsink_side"] = self.heatsink_side

        def selection_provider() -> List[Dict[str, Any]]:
            descs = self.get_selected_pad_descriptors()
            if descs:
                return [dict(d) for d in descs]
            hint = (
                "No pads selected on the 2D board. Click or drag-select pads "
                "in the main 2D PCB viewer, or use 'Pick...' in Current Heating."
            )
            target_win = self.host_window or parent_window
            if target_win is not None and hasattr(target_win, "SetStatusText"):
                try:
                    target_win.SetStatusText(hint)
                except Exception:
                    pass
            return []

        def preview_callback(settings: Dict[str, Any], layers: List[str]) -> Any:
            eff_settings = dict(settings or {})
            eff_settings["heatsink_side"] = self.heatsink_side
            if self.board is not None:
                setattr(self.board, "heatsink_side", self.heatsink_side)
            is_large_preview, _ = self._is_large_simulation(eff_settings)
            if is_large_preview:
                for attr in ("operator_cache", "factorization_cache", "electrical_cache"):
                    cache = getattr(self.plugin, attr, None)
                    if cache is not None and hasattr(cache, "clear"):
                        cache.clear()
                gc.collect()
            return self.plugin.generate_preview(eff_settings, layers)

        def save_settings_callback(
            settings: Dict[str, Any], path: Optional[str] = None
        ) -> bool:
            eff_settings = dict(settings or {})
            eff_settings["heatsink_side"] = self.heatsink_side
            return bool(self.plugin._save_settings(eff_settings, path))

        def run_callback(settings: Dict[str, Any]) -> None:
            eff_settings = dict(settings or {})
            eff_settings["heatsink_side"] = self.heatsink_side
            if self.board is not None:
                setattr(self.board, "heatsink_side", self.heatsink_side)
            self.plugin._save_settings(eff_settings)
            pad_lookup = self.plugin._maybe_build_pad_lookup(board, eff_settings)
            power_pads = self.plugin._resolve_power_pad_objects(
                board, eff_settings, legacy_pads=pads_list, pad_lookup=pad_lookup
            )
            current_pads = self.plugin._resolve_current_pad_objects(
                board, eff_settings, pad_lookup=pad_lookup
            )
            focus_pads = self.plugin._unique_pads(power_pads + current_pads)
            del pad_lookup, power_pads, current_pads

            is_large_run, est_nodes = self._is_large_simulation(
                eff_settings, focus_pads, threshold_nodes=5_000_000
            )
            if is_large_run:
                # Release stale preview/prior-run caches before allocating large solver arrays.
                self._clear_plugin_caches()

            try:
                self.plugin._run_simulation(
                    board,
                    copper_ids,
                    layer_names,
                    bbox,
                    pads_list,
                    eff_settings,
                    stack_info,
                    pad_names,
                    zone_refill_s=0.0,
                    focus_pads=focus_pads,
                )
            except Exception:
                error_text = traceback.format_exc()
                if self.plugin.settings_dialog is not None:
                    try:
                        self.plugin.settings_dialog.set_run_state(
                            "failed",
                            "The simulation failed. See the error dialog for details.",
                        )
                    except Exception:
                        pass
                self.wx.MessageBox(error_text, "FabThermSim Error")
                return
            finally:
                if est_nodes >= 20_000_000:
                    self._clear_plugin_caches()

            if self.heatsink_regions or self.heatsink_side != "bottom":
                last_artifacts = getattr(self.plugin, "last_artifacts", None)
                run_dir = getattr(last_artifacts, "run_dir", None)
                if run_dir and os.path.isdir(run_dir):
                    try:
                        api.save_heatsink_geometry(
                            Path(run_dir) / "heatsink_geometry.json",
                            self.heatsink_regions,
                            heatsink_side=self.heatsink_side,
                            board_name=self.board_summary.get("board_name", ""),
                        )
                    except OSError:
                        pass

        def close_callback() -> None:
            self.plugin.settings_dialog = None
            self._clear_plugin_caches()

        def preflight_callback(settings: Dict[str, Any]) -> Any:
            eff_settings = dict(settings or {})
            eff_settings["heatsink_side"] = self.heatsink_side
            if self.board is not None:
                setattr(self.board, "heatsink_side", self.heatsink_side)
            return self.plugin._preflight(board, copper_ids, bbox, eff_settings)

        w_mm = float(self.board_summary.get("width_mm", 0.0))
        h_mm = float(self.board_summary.get("height_mm", 0.0))
        stackup_thickness_mm = stack_info.get("board_thickness_mm")

        return {
            "parent": parent_window,
            "selected_count": len(initial_power_pads),
            "suggested_res": self.suggested_res,
            "layer_names": layer_names,
            "preview_callback": preview_callback,
            "selection_provider": selection_provider,
            "run_callback": run_callback,
            "close_callback": close_callback,
            "preflight_callback": preflight_callback,
            "load_settings_callback": self.plugin._load_settings,
            "save_settings_callback": save_settings_callback,
            "stackup_details": self.stackup_details,
            "pad_names": pad_names,
            "initial_power_pads": initial_power_pads,
            "default_output_dir": default_output_dir,
            "defaults": defaults,
            "board_name": self.board_summary.get("board_name", "Unsaved board"),
            "board_size_mm": (w_mm, h_mm),
            "defer_initial_preflight": True,
            "stackup_thickness_mm": stackup_thickness_mm,
            "board_pads": self.board_pads,
            "stack_info": stack_info,
        }

    def open_settings_dialog(self, parent_window: Optional[Any] = None) -> Any:
        """Create and display upstream ``SettingsDialog`` for the loaded board."""
        if self.board is None:
            raise RuntimeError("Load an IPC-2581 board before opening simulation settings.")

        existing = getattr(self.plugin, "settings_dialog", None)
        if existing is not None:
            try:
                existing.Raise()
                return existing
            except Exception:
                self.plugin.settings_dialog = None

        self.host_window = parent_window
        self.plugin.host_window = parent_window
        kwargs = self.build_settings_dialog_kwargs(parent_window=parent_window)
        call_supported = self._sim_core_mod.call_with_supported_kwargs
        SettingsDialogCls = self._gui_dialogs_mod.SettingsDialog

        dlg = call_supported(
            SettingsDialogCls,
            kwargs["parent"],
            kwargs["selected_count"],
            kwargs["suggested_res"],
            kwargs["layer_names"],
            preview_callback=kwargs["preview_callback"],
            selection_provider=kwargs["selection_provider"],
            run_callback=kwargs["run_callback"],
            close_callback=kwargs["close_callback"],
            preflight_callback=kwargs["preflight_callback"],
            load_settings_callback=kwargs["load_settings_callback"],
            save_settings_callback=kwargs["save_settings_callback"],
            stackup_details=kwargs["stackup_details"],
            pad_names=kwargs["pad_names"],
            initial_power_pads=kwargs["initial_power_pads"],
            default_output_dir=kwargs["default_output_dir"],
            defaults=kwargs["defaults"],
            board_name=kwargs["board_name"],
            board_size_mm=kwargs["board_size_mm"],
            defer_initial_preflight=kwargs["defer_initial_preflight"],
            stackup_thickness_mm=kwargs["stackup_thickness_mm"],
            optional_kwargs={
                "board_pads": kwargs["board_pads"],
                "stack_info": kwargs["stack_info"],
            },
        )
        self.plugin.settings_dialog = dlg
        try:
            dlg.Show()
        except Exception:
            try:
                dlg.ShowModal()
            finally:
                self.plugin.settings_dialog = None
                dlg.Destroy()
        return dlg

    def send_selected_to_heat_sources(self, parent_window: Optional[Any] = None) -> bool:
        """Add main-board selected pads to open ``SettingsDialog``, or open it."""
        if self.board is None:
            return False
        descs = self.get_selected_pad_descriptors()
        if not descs:
            return False
        existing = getattr(self.plugin, "settings_dialog", None)
        if existing is not None:
            try:
                if hasattr(existing, "_on_power_add_selection"):
                    existing._on_power_add_selection(None)
                existing.Raise()
                return True
            except Exception:
                self.plugin.settings_dialog = None
        self.open_settings_dialog(parent_window=parent_window)
        return True


def create_heatsink_regions_dialog_class(wx: Any) -> type:
    """Create the ``HeatsinkRegionsDialog`` subclass bound to ``wx``."""

    class HeatsinkRegionsDialog(wx.Dialog):
        """Modal dialog for defining rectangular and polygonal ``User.Eco1`` heatsink regions."""

        def __init__(
            self,
            parent: Any,
            initial_regions: Sequence[Dict[str, Any]],
            board_bbox_mm: Tuple[float, float, float, float],
            native_eco1_count: int = 0,
            initial_heatsink_side: str = "bottom",
            board_path: Optional[str] = None,
        ) -> None:
            style = getattr(wx, "DEFAULT_DIALOG_STYLE", 0) | getattr(wx, "RESIZE_BORDER", 0)
            super().__init__(parent, title="Define Heatsink Region(s)", style=style)

            self._regions: List[Dict[str, Any]] = [
                copy.deepcopy(r) for r in api.normalize_heatsink_regions(initial_regions)
            ]
            self._heatsink_side: str = normalize_heatsink_side(initial_heatsink_side)
            self._board_bbox = board_bbox_mm
            self._board_path = str(board_path) if board_path else ""
            bx0, by0, bw, bh = board_bbox_mm

            sizer = wx.BoxSizer(wx.VERTICAL)
            info_text = (
                f"Board bounds (KiCad Y-down mm): X=[{bx0:.2f}, {bx0 + bw:.2f}], "
                f"Y=[{by0:.2f}, {by0 + bh:.2f}] ({bw:.2f} x {bh:.2f} mm).\n"
                f"Native IPC-2581 Eco1 shapes detected: {native_eco1_count}."
            )
            sizer.Add(wx.StaticText(self, label=info_text), 0, wx.EXPAND | wx.ALL, 10)

            side_row = wx.BoxSizer(wx.HORIZONTAL)
            side_row.Add(
                wx.StaticText(self, label="Heatsink Side:"),
                0,
                wx.ALIGN_CENTER_VERTICAL | wx.RIGHT,
                6,
            )
            self.heatsink_side_choice = wx.Choice(
                self,
                choices=[label for _, label in HEATSINK_SIDE_OPTIONS],
            )
            self.heatsink_side_choice.SetSelection(_heatsink_side_index(self._heatsink_side))
            side_row.Add(self.heatsink_side_choice, 0, wx.EXPAND)
            sizer.Add(side_row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

            self.region_list = wx.ListCtrl(self, style=getattr(wx, "LC_REPORT", 0))
            for idx, (col_name, width) in enumerate(
                [("Type", 75), ("Geometry", 190), ("Bounds / Size (mm)", 225)]
            ):
                self.region_list.InsertColumn(idx, col_name, width=width)
            self.region_list.SetMinSize((490, 160))
            sizer.Add(self.region_list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)

            form = wx.BoxSizer(wx.HORIZONTAL)
            self.txt_x = wx.TextCtrl(self, value=f"{bx0:.2f}")
            self.txt_y = wx.TextCtrl(self, value=f"{by0:.2f}")
            self.txt_w = wx.TextCtrl(self, value=f"{max(1.0, bw):.2f}")
            self.txt_h = wx.TextCtrl(self, value=f"{max(1.0, bh):.2f}")
            for lbl, ctrl in [
                ("X:", self.txt_x),
                ("Y:", self.txt_y),
                ("W:", self.txt_w),
                ("H:", self.txt_h),
            ]:
                form.Add(
                    wx.StaticText(self, label=lbl),
                    0,
                    wx.ALIGN_CENTER_VERTICAL | wx.RIGHT,
                    4,
                )
                form.Add(ctrl, 1, wx.EXPAND | wx.RIGHT, 8)
            sizer.Add(form, 0, wx.EXPAND | wx.ALL, 10)

            poly_form = wx.BoxSizer(wx.HORIZONTAL)
            poly_form.Add(
                wx.StaticText(self, label="Polygon (x,y;...):"),
                0,
                wx.ALIGN_CENTER_VERTICAL | wx.RIGHT,
                6,
            )
            self.txt_poly = wx.TextCtrl(self, value="")
            if hasattr(self.txt_poly, "SetToolTip"):
                self.txt_poly.SetToolTip(
                    "Semicolon-separated vertices in mm: x1,y1; x2,y2; x3,y3; ..."
                )
            poly_form.Add(self.txt_poly, 1, wx.EXPAND | wx.RIGHT, 8)
            self.btn_add_poly = wx.Button(self, label="Add Polygon")
            self.btn_add_poly.Bind(wx.EVT_BUTTON, self._on_add_polygon)
            poly_form.Add(self.btn_add_poly, 0)
            sizer.Add(poly_form, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

            action_row = wx.BoxSizer(wx.HORIZONTAL)
            btn_add = wx.Button(self, label="Add Rect")
            btn_add.Bind(wx.EVT_BUTTON, self._on_add_region)
            btn_preset = wx.Button(self, label="Full Board Preset")
            btn_preset.Bind(wx.EVT_BUTTON, self._on_full_board_preset)
            btn_remove = wx.Button(self, label="Remove Selected")
            btn_remove.Bind(wx.EVT_BUTTON, self._on_remove_selected)
            btn_clear = wx.Button(self, label="Clear All")
            btn_clear.Bind(wx.EVT_BUTTON, self._on_clear_all)
            for btn in (btn_add, btn_preset, btn_remove, btn_clear):
                action_row.Add(btn, 0, wx.RIGHT, 6)
            sizer.Add(action_row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

            btn_row = wx.BoxSizer(wx.HORIZONTAL)
            self.btn_save = wx.Button(self, label="Save...")
            self.btn_save.Bind(wx.EVT_BUTTON, self._on_save_json)
            self.btn_load = wx.Button(self, label="Load...")
            self.btn_load.Bind(wx.EVT_BUTTON, self._on_load_json)
            btn_row.Add(self.btn_save, 0, wx.RIGHT, 6)
            btn_row.Add(self.btn_load, 0, wx.RIGHT, 6)
            btn_row.AddStretchSpacer()
            btn_ok = wx.Button(self, wx.ID_OK, label="Apply")
            btn_ok.Bind(wx.EVT_BUTTON, self._on_ok)
            btn_cancel = wx.Button(self, wx.ID_CANCEL, label="Cancel")
            btn_cancel.Bind(wx.EVT_BUTTON, self._on_cancel)
            btn_row.Add(btn_ok, 0, wx.RIGHT, 6)
            btn_row.Add(btn_cancel, 0)
            sizer.Add(btn_row, 0, wx.EXPAND | wx.ALL, 10)

            self.SetSizer(sizer)
            self.SetSize((560, 440))
            self.Center()
            self._render_regions()

        def _render_regions(self) -> None:
            try:
                self.region_list.DeleteAllItems()
                for idx, reg in enumerate(self._regions):
                    if reg.get("kind") == "polygon" or "points_mm" in reg or "points" in reg:
                        pts = reg.get("points_mm") or reg.get("points") or []
                        bx0, by0, bx1, by1 = api.heatsink_region_bbox_mm(reg)
                        self.region_list.InsertItem(idx, "Polygon")
                        self.region_list.SetItem(idx, 1, f"{len(pts)} pts")
                        self.region_list.SetItem(
                            idx,
                            2,
                            f"X=[{bx0:.2f}, {bx1:.2f}], Y=[{by0:.2f}, {by1:.2f}]",
                        )
                    else:
                        self.region_list.InsertItem(idx, "Rect")
                        self.region_list.SetItem(
                            idx, 1, f"{reg['x_mm']:.3f}, {reg['y_mm']:.3f}"
                        )
                        self.region_list.SetItem(
                            idx,
                            2,
                            f"{reg['width_mm']:.3f} x {reg['height_mm']:.3f} mm",
                        )
            except Exception:
                pass

        def _on_add_region(self, event: Any) -> None:
            _ = event
            try:
                candidate = {
                    "x_mm": float(self.txt_x.GetValue()),
                    "y_mm": float(self.txt_y.GetValue()),
                    "width_mm": float(self.txt_w.GetValue()),
                    "height_mm": float(self.txt_h.GetValue()),
                }
                norm = api.normalize_heatsink_regions([candidate])
            except ValueError as exc:
                wx.MessageBox(str(exc), "Invalid Heatsink Region")
                return
            self._regions.extend(norm)
            self._render_regions()

        def _on_add_polygon(self, event: Any) -> None:
            _ = event
            from .cli import _CliUsageError, _parse_heatsink_poly_spec

            try:
                poly = _parse_heatsink_poly_spec(self.txt_poly.GetValue())
            except (_CliUsageError, ValueError) as exc:
                wx.MessageBox(str(exc), "Invalid Heatsink Region")
                return
            self._regions.append(poly)
            self._render_regions()

        def _on_full_board_preset(self, event: Any) -> None:
            _ = event
            bx0, by0, bw, bh = self._board_bbox
            if bw <= 0.0 or bh <= 0.0:
                return
            self._regions.append(
                {
                    "x_mm": float(bx0),
                    "y_mm": float(by0),
                    "width_mm": float(bw),
                    "height_mm": float(bh),
                }
            )
            self._render_regions()

        def _on_remove_selected(self, event: Any) -> None:
            _ = event
            indices = set()
            try:
                idx = self.region_list.GetFirstSelected()
                while idx != -1:
                    indices.add(idx)
                    idx = self.region_list.GetNextItem(
                        idx,
                        getattr(wx, "LIST_NEXT_ALL", 0),
                        getattr(wx, "LIST_STATE_SELECTED", 0),
                    )
            except Exception:
                pass
            if indices:
                self._regions = [
                    r for i, r in enumerate(self._regions) if i not in indices
                ]
                self._render_regions()

        def _on_clear_all(self, event: Any) -> None:
            _ = event
            self._regions = []
            self._render_regions()

        def _on_save_json(self, event: Any) -> None:
            _ = event
            wildcard = (
                "FabThermSim heatsink files (*.fabthermsim.json;*.json)|"
                "*.fabthermsim.json;*.json|All files (*.*)|*.*"
            )
            default_dir = (
                os.path.dirname(self._board_path) if self._board_path else os.getcwd()
            )
            default_file = (
                api.default_heatsink_sidecar_path(self._board_path).name
                if self._board_path
                else "heatsink.fabthermsim.json"
            )
            style = getattr(wx, "FD_SAVE", 0) | getattr(wx, "FD_OVERWRITE_PROMPT", 0)
            dlg = wx.FileDialog(
                self,
                message="Save TIM Heatsink Geometry",
                defaultDir=default_dir,
                defaultFile=default_file,
                wildcard=wildcard,
                style=style,
            )
            try:
                if dlg.ShowModal() != wx.ID_OK:
                    return
                out_path = dlg.GetPath()
            finally:
                dlg.Destroy()
            try:
                api.save_heatsink_geometry(
                    out_path,
                    self._regions,
                    heatsink_side=self.get_heatsink_side(),
                    board_name=Path(self._board_path).name if self._board_path else "",
                )
            except (OSError, ValueError) as exc:
                wx.MessageBox(f"Failed to save heatsink geometry:\n{exc}", "FabThermSim Error")

        def _on_load_json(self, event: Any) -> None:
            _ = event
            wildcard = (
                "FabThermSim heatsink files (*.fabthermsim.json;*.json)|"
                "*.fabthermsim.json;*.json|All files (*.*)|*.*"
            )
            default_dir = (
                os.path.dirname(self._board_path) if self._board_path else os.getcwd()
            )
            style = getattr(wx, "FD_OPEN", 0) | getattr(wx, "FD_FILE_MUST_EXIST", 0)
            dlg = wx.FileDialog(
                self,
                message="Load TIM Heatsink Geometry",
                defaultDir=default_dir,
                wildcard=wildcard,
                style=style,
            )
            try:
                if dlg.ShowModal() != wx.ID_OK:
                    return
                in_path = dlg.GetPath()
            finally:
                dlg.Destroy()
            try:
                data = api.load_heatsink_geometry(in_path)
            except (FileNotFoundError, OSError, ValueError) as exc:
                wx.MessageBox(f"Failed to load heatsink geometry:\n{exc}", "FabThermSim Error")
                return
            self._regions = [copy.deepcopy(r) for r in data["heatsink_regions"]]
            self._heatsink_side = data["heatsink_side"]
            if hasattr(self, "heatsink_side_choice"):
                self.heatsink_side_choice.SetSelection(
                    _heatsink_side_index(self._heatsink_side)
                )
            self._render_regions()

        def _on_ok(self, event: Any) -> None:
            _ = event
            try:
                self.EndModal(wx.ID_OK)
            except Exception:
                pass

        def _on_cancel(self, event: Any) -> None:
            _ = event
            try:
                self.EndModal(wx.ID_CANCEL)
            except Exception:
                pass

        def get_regions(self) -> List[Dict[str, Any]]:
            """Return deep copies of configured heatsink region dictionaries."""
            return [copy.deepcopy(r) for r in self._regions]

        def get_heatsink_side(self) -> str:
            """Return selected heatsink side (``'bottom'`` or ``'top'``)."""
            idx = self.heatsink_side_choice.GetSelection()
            if 0 <= idx < len(HEATSINK_SIDE_OPTIONS):
                return HEATSINK_SIDE_OPTIONS[idx][0]
            return self._heatsink_side

    return HeatsinkRegionsDialog


def create_main_frame_class(wx: Any) -> type:
    """Create the ``FabThermSimFrame`` main window class bound to ``wx``."""
    HeatsinkRegionsDialog = create_heatsink_regions_dialog_class(wx)
    BoardViewerWidget = create_board_viewer_widget_class(wx)

    class FabThermSimFrame(wx.Frame):
        """Main standalone desktop window for loading IPC-2581 PCBs and running ThermalSim."""

        def __init__(
            self,
            controller: StandaloneThermalController,
            parent: Optional[Any] = None,
        ) -> None:
            super().__init__(
                parent,
                title="FabThermSim - Standalone IPC-2581 Thermal & DC Simulator",
                size=(1160, 720),
            )
            if hasattr(self, "SetMinSize"):
                self.SetMinSize((820, 560))
            self.controller = controller
            self.controller.host_window = self
            if getattr(self.controller, "plugin", None) is not None:
                self.controller.plugin.host_window = self
            self._recent_menu: Optional[Any] = None
            self._recent_item_ids: List[int] = []
            self._apply_window_icon()
            self._build_menu()
            self._build_ui()
            self._install_drop_target()
            engine_status = self.controller.get_engine_status()
            try:
                self.CreateStatusBar()
                self.SetStatusText(
                    "Ready - open an IPC-2581 (.xml, .cvg, .zip) file to begin. "
                    f"| {engine_status['label']}"
                )
            except Exception:
                pass
            self.Bind(wx.EVT_CLOSE, self._on_close)
            self.Center()
            self.refresh_summary()

        def _apply_window_icon(self) -> None:
            """Set the window/taskbar icon from bundled assets when supported."""
            if not hasattr(self, "SetIcon"):
                return
            icon_path = _find_app_icon_path()
            if icon_path is None:
                return
            try:
                if hasattr(wx, "Icon"):
                    icon = wx.Icon(str(icon_path), getattr(wx, "BITMAP_TYPE_PNG", 0))
                    if not hasattr(icon, "IsOk") or icon.IsOk():
                        self.SetIcon(icon)
                        return
                if hasattr(wx, "Bitmap") and hasattr(wx, "Icon"):
                    bmp = wx.Bitmap(str(icon_path), getattr(wx, "BITMAP_TYPE_PNG", 0))
                    icon = wx.Icon()
                    if hasattr(icon, "CopyFromBitmap"):
                        icon.CopyFromBitmap(bmp)
                        self.SetIcon(icon)
            except Exception:
                pass

        def _install_drop_target(self) -> None:
            """Allow dragging IPC-2581 board files directly onto the main window."""
            if not hasattr(wx, "FileDropTarget") or not hasattr(self, "SetDropTarget"):
                return
            frame = self

            class _BoardFileDropTarget(wx.FileDropTarget):  # type: ignore[misc]
                def OnDropFiles(self, x: int, y: int, filenames: Sequence[str]) -> bool:
                    _ = x, y
                    for fname in filenames or ():
                        low = str(fname).lower()
                        if upstream_bridge.is_ipc2581_path(fname) or low.endswith(".kicad_pcb"):
                            if hasattr(wx, "CallAfter"):
                                wx.CallAfter(frame.load_board_file, str(fname))
                            else:
                                frame.load_board_file(str(fname))
                            return True
                    return False

            try:
                self.SetDropTarget(_BoardFileDropTarget())
            except Exception:
                pass

        def _rebuild_recent_menu(self) -> None:
            """Populate the ``Open Recent`` submenu from persisted board history."""
            menu = self._recent_menu
            if menu is None:
                return
            try:
                for item in list(menu.GetMenuItems()):
                    menu.Delete(item.GetId())
            except Exception:
                pass
            self._recent_item_ids.clear()

            recent = [p for p in _load_recent_boards() if os.path.isfile(p)]
            if not recent:
                try:
                    empty_item = menu.Append(wx.ID_ANY, "(No recent boards)")
                    empty_item.Enable(False)
                except Exception:
                    pass
                return

            for path_str in recent:
                try:
                    label = f"{os.path.basename(path_str)}  ({path_str})"
                    item = menu.Append(wx.ID_ANY, label)
                    item_id = item.GetId()
                    self._recent_item_ids.append(item_id)
                    self.Bind(
                        wx.EVT_MENU,
                        lambda _evt, p=path_str: self.load_board_file(p),
                        item,
                    )
                except Exception:
                    continue

        def _build_menu(self) -> None:
            try:
                menubar = wx.MenuBar()
                file_menu = wx.Menu()
                item_open = file_menu.Append(wx.ID_OPEN, "&Open IPC-2581...\tCtrl+O")
                if hasattr(file_menu, "AppendSubMenu"):
                    self._recent_menu = wx.Menu()
                    file_menu.AppendSubMenu(self._recent_menu, "Open &Recent")
                    self._rebuild_recent_menu()
                file_menu.AppendSeparator()
                item_exit = file_menu.Append(wx.ID_EXIT, "E&xit\tCtrl+Q")
                menubar.Append(file_menu, "&File")

                sim_menu = wx.Menu()
                item_hs = sim_menu.Append(wx.ID_ANY, "Define &Heatsink Region(s)...")
                item_run = sim_menu.Append(wx.ID_ANY, "&Configure && Run Simulation...")
                menubar.Append(sim_menu, "&Simulation")

                help_menu = wx.Menu()
                item_info = help_menu.Append(wx.ID_ABOUT, "&Upstream Engine Info")
                menubar.Append(help_menu, "&Help")

                self.SetMenuBar(menubar)
                self.Bind(wx.EVT_MENU, self._on_open_file, item_open)
                self.Bind(wx.EVT_MENU, self._on_close_menu, item_exit)
                self.Bind(wx.EVT_MENU, self._on_define_heatsink, item_hs)
                self.Bind(wx.EVT_MENU, self._on_open_settings, item_run)
                self.Bind(wx.EVT_MENU, self._on_about, item_info)
            except Exception:
                pass

        def _build_ui(self) -> None:
            panel = wx.Panel(self)
            use_splitter = hasattr(wx, "SplitterWindow")
            if use_splitter:
                split_style = getattr(wx, "SP_LIVE_UPDATE", 0) | getattr(wx, "SP_3D", 0)
                self.splitter = wx.SplitterWindow(panel, style=split_style)
                self.left_pane = wx.Panel(self.splitter)
                self.right_pane = wx.Panel(self.splitter)
            else:
                self.splitter = None
                self.left_pane = panel
                self.right_pane = panel

            left_parent = self.left_pane
            right_parent = self.right_pane
            ellip_style = getattr(wx, "ST_ELLIPSIZE_END", 0)

            # Left pane: file loader, board/stackup summary, and actions
            left = wx.BoxSizer(wx.VERTICAL)

            file_box = wx.StaticBoxSizer(wx.HORIZONTAL, left_parent, "IPC-2581 Board")
            file_parent = file_box.GetStaticBox()
            self.txt_board_path = wx.TextCtrl(
                file_parent, value="", style=getattr(wx, "TE_READONLY", 0)
            )
            if hasattr(self.txt_board_path, "SetMinSize"):
                self.txt_board_path.SetMinSize((80, -1))
            file_box.Add(self.txt_board_path, 1, wx.EXPAND | wx.ALL, 6)
            self.btn_open = wx.Button(file_parent, label="Open IPC-2581...")
            self.btn_open.Bind(wx.EVT_BUTTON, self._on_open_file)
            file_box.Add(self.btn_open, 0, wx.ALL, 6)
            left.Add(file_box, 0, wx.EXPAND | wx.ALL, 8)

            summary_box = wx.StaticBoxSizer(wx.VERTICAL, left_parent, "Board & Stackup Summary")
            summary_parent = summary_box.GetStaticBox()
            self.lbl_dimensions = wx.StaticText(
                summary_parent, label="No board loaded.", style=ellip_style
            )
            if hasattr(self.lbl_dimensions, "SetMinSize"):
                self.lbl_dimensions.SetMinSize((80, -1))
            summary_box.Add(self.lbl_dimensions, 0, wx.EXPAND | wx.ALL, 6)
            self.lbl_counts = wx.StaticText(summary_parent, label="", style=ellip_style)
            if hasattr(self.lbl_counts, "SetMinSize"):
                self.lbl_counts.SetMinSize((80, -1))
            summary_box.Add(self.lbl_counts, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)
            self.lbl_engine_status = wx.StaticText(
                summary_parent, label="", style=ellip_style
            )
            if hasattr(self.lbl_engine_status, "SetMinSize"):
                self.lbl_engine_status.SetMinSize((80, -1))
            try:
                eng_font = self.lbl_engine_status.GetFont()
                eng_font.SetWeight(wx.FONTWEIGHT_BOLD)
                self.lbl_engine_status.SetFont(eng_font)
            except Exception:
                pass
            summary_box.Add(
                self.lbl_engine_status, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 6
            )
            sel_row = wx.BoxSizer(wx.HORIZONTAL)
            self.lbl_selected_pads = wx.StaticText(
                summary_parent,
                label="Click or drag-select pads on the board, then use 'Add Selected' in Simulation Settings.",
                style=ellip_style,
            )
            if hasattr(self.lbl_selected_pads, "SetMinSize"):
                self.lbl_selected_pads.SetMinSize((80, -1))
            sel_row.Add(
                self.lbl_selected_pads, 1, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6
            )
            self.btn_send_heat_sources = wx.Button(
                summary_parent, label="-> Heat Sources"
            )
            if hasattr(self.btn_send_heat_sources, "SetToolTip"):
                self.btn_send_heat_sources.SetToolTip(
                    "Send selected 2D board pads to Simulation Settings -> Heat Sources"
                )
            self.btn_send_heat_sources.Bind(
                wx.EVT_BUTTON, self._on_send_to_heat_sources
            )
            sel_row.Add(self.btn_send_heat_sources, 0, wx.ALIGN_CENTER_VERTICAL)
            summary_box.Add(sel_row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)

            hs_row = wx.BoxSizer(wx.HORIZONTAL)
            hs_row.Add(
                wx.StaticText(summary_parent, label="Heatsink Side:"),
                0,
                wx.ALIGN_CENTER_VERTICAL | wx.RIGHT,
                6,
            )
            self.heatsink_side_choice = wx.Choice(
                summary_parent,
                choices=[label for _, label in HEATSINK_SIDE_OPTIONS],
            )
            self.heatsink_side_choice.SetSelection(
                _heatsink_side_index(self.controller.heatsink_side)
            )
            self.heatsink_side_choice.Bind(
                wx.EVT_CHOICE, self._on_heatsink_side_changed
            )
            hs_row.Add(self.heatsink_side_choice, 0, wx.RIGHT, 8)
            self.lbl_heatsink_hint = wx.StaticText(
                summary_parent, label="", style=ellip_style
            )
            if hasattr(self.lbl_heatsink_hint, "SetMinSize"):
                self.lbl_heatsink_hint.SetMinSize((80, -1))
            hs_row.Add(self.lbl_heatsink_hint, 1, wx.ALIGN_CENTER_VERTICAL)
            summary_box.Add(hs_row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)

            te_style = (
                getattr(wx, "TE_MULTILINE", 0)
                | getattr(wx, "TE_READONLY", 0)
                | getattr(wx, "TE_DONTWRAP", 0)
                | getattr(wx, "HSCROLL", 0)
            )
            self.txt_stackup = wx.TextCtrl(summary_parent, value="", style=te_style)
            self.txt_stackup.SetMinSize((180, 140))
            try:
                stack_font = self.txt_stackup.GetFont()
                if hasattr(wx, "FONTFAMILY_TELETYPE") and hasattr(stack_font, "SetFamily"):
                    stack_font.SetFamily(wx.FONTFAMILY_TELETYPE)
                    self.txt_stackup.SetFont(stack_font)
            except Exception:
                pass
            summary_box.Add(self.txt_stackup, 1, wx.EXPAND | wx.ALL, 6)
            left.Add(summary_box, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)

            if hasattr(wx, "WrapSizer"):
                actions = wx.WrapSizer(wx.HORIZONTAL)
            else:
                actions = wx.BoxSizer(wx.HORIZONTAL)
            self.btn_heatsink = wx.Button(left_parent, label="Define Heatsink Region(s)...")
            self.btn_heatsink.Bind(wx.EVT_BUTTON, self._on_define_heatsink)
            actions.Add(self.btn_heatsink, 0, wx.ALL, 4)
            if not hasattr(wx, "WrapSizer"):
                actions.AddStretchSpacer()
            self.btn_configure = wx.Button(left_parent, label="Configure && Run Simulation...")
            self.btn_configure.Bind(wx.EVT_BUTTON, self._on_open_settings)
            actions.Add(self.btn_configure, 0, wx.ALL, 4)
            self.btn_close = wx.Button(left_parent, label="Close")
            self.btn_close.Bind(wx.EVT_BUTTON, self._on_close_menu)
            actions.Add(self.btn_close, 0, wx.ALL, 4)
            left.Add(actions, 0, wx.EXPAND | wx.ALL, 4)

            # Right pane: Interactive 2D PCB Viewer
            viewer_box = wx.StaticBoxSizer(wx.VERTICAL, right_parent, "Interactive 2D PCB Viewer")
            viewer_parent = viewer_box.GetStaticBox()
            self.board_viewer = BoardViewerWidget(
                viewer_parent,
                view_model=self.controller.view_model,
                selection_state=self.controller.selection_state,
                allow_heatsink_draw=True,
                show_heatsink_controls=True,
                on_selection_changed=self._on_viewer_selection_changed,
                on_heatsink_added=self._on_viewer_heatsink_added,
                on_heatsink_changed=self._on_viewer_heatsink_changed,
            )
            viewer_box.Add(self.board_viewer, 1, wx.EXPAND | wx.ALL, 4)

            if use_splitter and self.splitter is not None:
                self.left_pane.SetSizer(left)
                right_sizer = wx.BoxSizer(wx.VERTICAL)
                right_sizer.Add(viewer_box, 1, wx.EXPAND | wx.ALL, 6)
                self.right_pane.SetSizer(right_sizer)
                self.splitter.SetMinimumPaneSize(260)
                if hasattr(self.splitter, "SetSashGravity"):
                    self.splitter.SetSashGravity(0.4)
                self.splitter.SplitVertically(self.left_pane, self.right_pane, 460)
                sash_evt = getattr(wx, "EVT_SPLITTER_SASH_POS_CHANGED", None)
                if sash_evt is not None:
                    self.splitter.Bind(sash_evt, self._on_splitter_changed)
                root_sizer = wx.BoxSizer(wx.VERTICAL)
                root_sizer.Add(self.splitter, 1, wx.EXPAND)
                panel.SetSizer(root_sizer)
            else:
                split = wx.BoxSizer(wx.HORIZONTAL)
                split.Add(left, 2, wx.EXPAND)
                split.Add(viewer_box, 3, wx.EXPAND | wx.TOP | wx.BOTTOM | wx.RIGHT, 8)
                panel.SetSizer(split)

        def _on_splitter_changed(self, event: Any) -> None:
            try:
                self.left_pane.Layout()
                self.right_pane.Layout()
            except Exception:
                pass
            try:
                event.Skip()
            except Exception:
                pass

        def _update_selected_pads_label(self) -> None:
            """Refresh the compact summary of pads selected on the 2D board."""
            descs = self.controller.get_selected_pad_descriptors()
            if hasattr(self, "btn_send_heat_sources"):
                self.btn_send_heat_sources.Enable(
                    self.controller.board is not None and bool(descs)
                )
            if not descs:
                msg = (
                    "Selected on board: none — click or drag-select pads on the board, "
                    "then use 'Add Selected' in Simulation Settings."
                )
            else:
                preview = ", ".join(
                    _format_pad_descriptor_label(d) for d in descs[:6]
                )
                if len(descs) > 6:
                    preview += f", +{len(descs) - 6} more"
                msg = f"Selected on board ({len(descs)}): {preview}"
            self.lbl_selected_pads.SetLabel(msg)
            if hasattr(self.lbl_selected_pads, "SetToolTip"):
                self.lbl_selected_pads.SetToolTip(msg)
            if hasattr(self, "left_pane") and hasattr(self.left_pane, "Layout"):
                self.left_pane.Layout()

        def _refresh_engine_status(self) -> Dict[str, Any]:
            """Update the compute engine status label and styling."""
            status = self.controller.get_engine_status()
            if hasattr(self, "lbl_engine_status"):
                self.lbl_engine_status.SetLabel(status["label"])
                if hasattr(self.lbl_engine_status, "SetForegroundColour") and hasattr(
                    wx, "Colour"
                ):
                    try:
                        colour = (
                            wx.Colour(20, 115, 45)
                            if status["has_native_core"]
                            else wx.Colour(180, 90, 0)
                        )
                        self.lbl_engine_status.SetForegroundColour(colour)
                    except Exception:
                        pass
            return status

        def refresh_summary(self, fit_board: bool = True) -> None:
            """Update all labels, 2D viewer, and button states from controller state."""
            engine_status = self._refresh_engine_status()
            summary = self.controller.board_summary
            has_board = bool(summary)
            self.btn_heatsink.Enable(has_board)
            self.btn_configure.Enable(has_board)
            if hasattr(self, "heatsink_side_choice"):
                self.heatsink_side_choice.SetSelection(
                    _heatsink_side_index(self.controller.heatsink_side)
                )

            if not has_board:
                self.txt_board_path.SetValue("")
                self.lbl_dimensions.SetLabel("No board loaded.")
                self.lbl_counts.SetLabel(
                    "Open an IPC-2581 (.xml, .cvg, .zip) file to inspect stackup, pads, and nets."
                )
                self._update_selected_pads_label()
                self.lbl_heatsink_hint.SetLabel(
                    f"Active side: {_heatsink_side_label(self.controller.heatsink_side)}"
                )
                self.txt_stackup.SetValue("")
                if hasattr(self, "board_viewer"):
                    self.board_viewer.set_view_model(None, fit=False)
                return

            self.txt_board_path.SetValue(str(summary.get("board_path", "")))
            w_mm = float(summary.get("width_mm", 0.0))
            h_mm = float(summary.get("height_mm", 0.0))
            x0 = float(summary.get("x_min_mm", 0.0))
            y0 = float(summary.get("y_min_mm", 0.0))
            layers = summary.get("layers") or []
            thick = summary.get("board_thickness_mm")
            thick_txt = f" | Laminate {float(thick):.3f} mm" if thick else ""
            dim_txt = (
                f"{summary.get('board_name', '')}: {w_mm:.2f} x {h_mm:.2f} mm "
                f"(origin {x0:.2f}, {y0:.2f} mm) | {summary.get('layer_count', 0)} copper layers "
                f"({', '.join(layers)}){thick_txt}"
            )
            self.lbl_dimensions.SetLabel(dim_txt)
            if hasattr(self.lbl_dimensions, "SetToolTip"):
                self.lbl_dimensions.SetToolTip(dim_txt)
            counts_txt = (
                f"Components: {summary.get('component_count', 0)} | "
                f"Pads: {summary.get('pad_count', 0)} | "
                f"Nets: {summary.get('net_count', 0)} | "
                f"Copper Zones: {summary.get('zone_count', 0)} | "
                f"Eco1 Heatsink Shapes: {summary.get('total_eco1_count', 0)} "
                f"({summary.get('native_eco1_count', 0)} native, "
                f"{summary.get('custom_heatsink_count', 0)} custom)"
            )
            self.lbl_counts.SetLabel(counts_txt)
            if hasattr(self.lbl_counts, "SetToolTip"):
                self.lbl_counts.SetToolTip(counts_txt)
            self._update_selected_pads_label()
            side_lbl = _heatsink_side_label(self.controller.heatsink_side)
            if summary.get("total_eco1_count", 0) == 0:
                hint_txt = (
                    f"Side: {side_lbl} | Tip: No User.Eco1 shapes detected. "
                    "Use 'Heatsink Rect', 'Heatsink Poly', or 'Define Heatsink Region(s)...'."
                )
            else:
                hint_txt = (
                    f"Side: {side_lbl} | User.Eco1 thermal-pad boundary shapes ready."
                )
            self.lbl_heatsink_hint.SetLabel(hint_txt)
            if hasattr(self.lbl_heatsink_hint, "SetToolTip"):
                self.lbl_heatsink_hint.SetToolTip(hint_txt)
            self.txt_stackup.SetValue(
                self.controller.stackup_details or "Stackup details unavailable."
            )
            if hasattr(self, "left_pane") and hasattr(self.left_pane, "Layout"):
                self.left_pane.Layout()
            self.Layout()
            if hasattr(self, "board_viewer"):
                self.board_viewer.set_view_model(
                    self.controller.view_model,
                    fit=fit_board,
                    selection_state=self.controller.selection_state,
                )
                self.board_viewer.update_heatsink_side(self.controller.heatsink_side)
            try:
                self.SetStatusText(
                    f"Loaded {summary.get('board_name', '')} "
                    f"({summary.get('layer_count', 0)} layers, "
                    f"{summary.get('pad_count', 0)} pads, "
                    f"Heatsink: {side_lbl}) | {engine_status['label']}"
                )
            except Exception:
                pass

        def _on_heatsink_side_changed(self, event: Any) -> None:
            _ = event
            idx = self.heatsink_side_choice.GetSelection()
            side = HEATSINK_SIDE_OPTIONS[idx][0] if 0 <= idx < len(HEATSINK_SIDE_OPTIONS) else "bottom"
            self.controller.set_heatsink_side(side)
            if hasattr(self, "board_viewer"):
                self.board_viewer.update_heatsink_side(self.controller.heatsink_side)
            self.refresh_summary(fit_board=False)

        def _on_send_to_heat_sources(self, event: Any) -> None:
            _ = event
            if not self.controller.send_selected_to_heat_sources(parent_window=self):
                try:
                    self.SetStatusText(
                        "Select one or more pads on the 2D board first."
                    )
                except Exception:
                    pass

        def _on_viewer_selection_changed(self, pads: List[Any]) -> None:
            _ = pads
            self._update_selected_pads_label()

        def _on_viewer_heatsink_added(self, region: Dict[str, Any]) -> None:
            if self.controller.board is None:
                return
            self.controller.add_heatsink_region(region)
            self.refresh_summary(fit_board=False)

        def _on_viewer_heatsink_changed(self, regions: List[Dict[str, Any]]) -> None:
            if self.controller.board is None:
                return
            if regions != self.controller.heatsink_regions:
                self.controller.set_heatsink_regions(regions)
                self.refresh_summary(fit_board=False)

        def load_board_file(
            self,
            path: str,
            *,
            heatsink_regions: Optional[Sequence[api.HeatsinkRegionInput]] = None,
            heatsink_side: Optional[str] = None,
        ) -> bool:
            """Load ``path`` via controller, showing a message box on failure."""
            try:
                self.controller.load_file(
                    path,
                    heatsink_regions=heatsink_regions,
                    stackup_override=self.controller.stackup_override,
                    heatsink_side=heatsink_side,
                )
                self.refresh_summary()
                _record_recent_board(path)
                self._rebuild_recent_menu()
                return True
            except Exception as exc:
                wx.MessageBox(f"Failed to load board:\n{exc}", "FabThermSim Error")
                return False

        def _on_open_file(self, event: Any) -> None:
            _ = event
            wildcard = (
                "IPC-2581 files (*.xml;*.cvg;*.zip;*.ipc2581;*.ipc)|"
                "*.xml;*.cvg;*.zip;*.ipc2581;*.ipc|"
                "KiCad PCB (*.kicad_pcb)|*.kicad_pcb|"
                "All files (*.*)|*.*"
            )
            dlg = wx.FileDialog(
                self,
                message="Open IPC-2581 PCB File",
                defaultDir=os.path.dirname(self.controller.board_path or "") or os.getcwd(),
                wildcard=wildcard,
                style=getattr(wx, "FD_OPEN", 0) | getattr(wx, "FD_FILE_MUST_EXIST", 0),
            )
            try:
                if dlg.ShowModal() != wx.ID_OK:
                    return
                path = dlg.GetPath()
            finally:
                dlg.Destroy()
            # Reset in-memory custom heatsink state so the newly opened board can restore its own sidecar
            self.controller.heatsink_regions = []
            self.controller.heatsink_side = "bottom"
            self.controller.selection_state = None
            self.load_board_file(path)

        def _on_define_heatsink(self, event: Any) -> None:
            _ = event
            if self.controller.board is None:
                return
            summary = self.controller.board_summary
            bbox_tuple = (
                float(summary.get("x_min_mm", 0.0)),
                float(summary.get("y_min_mm", 0.0)),
                float(summary.get("width_mm", 0.0)),
                float(summary.get("height_mm", 0.0)),
            )
            dlg = HeatsinkRegionsDialog(
                self,
                initial_regions=self.controller.heatsink_regions,
                board_bbox_mm=bbox_tuple,
                native_eco1_count=int(summary.get("native_eco1_count", 0)),
                initial_heatsink_side=self.controller.heatsink_side,
                board_path=self.controller.board_path,
            )
            try:
                if dlg.ShowModal() != wx.ID_OK:
                    return
                regions = dlg.get_regions()
                side = dlg.get_heatsink_side()
            finally:
                dlg.Destroy()
            self.controller.set_heatsink_side(side)
            self.controller.set_heatsink_regions(regions)
            self.refresh_summary(fit_board=False)

        def _on_open_settings(self, event: Any) -> None:
            _ = event
            if self.controller.board is None:
                return
            self.controller.open_settings_dialog(parent_window=self)

        def _on_about(self, event: Any) -> None:
            _ = event
            info = upstream_bridge.get_upstream_info()
            engine = self.controller.get_engine_status()
            msg = (
                f"FabThermSim (Standalone IPC-2581 PCB Thermal & DC Simulator)\n"
                f"Upstream ThermalSim: v{info.get('plugin_version')} "
                f"(commit {info.get('git_commit') or 'n/a'})\n"
                f"{engine['label']}\n"
                f"pcbnew shim active: {info.get('pcbnew_shim_active', True)}"
            )
            wx.MessageBox(msg, "About FabThermSim")

        def _on_close_menu(self, event: Any) -> None:
            _ = event
            self.Close()

        def _on_close(self, event: Any) -> None:
            _ = event
            settings_dlg = getattr(self.controller.plugin, "settings_dialog", None)
            if settings_dlg is not None:
                try:
                    settings_dlg.Destroy()
                except Exception:
                    pass
                self.controller.plugin.settings_dialog = None
            self.Destroy()

    return FabThermSimFrame


def launch_gui(
    board_path: Optional[Union[str, Path]] = None,
    heatsink_regions: Optional[Sequence[api.HeatsinkRegionInput]] = None,
    stackup_override: Optional[Dict[str, Any]] = None,
    heatsink_side: Optional[str] = None,
    *,
    wx_module: Optional[Any] = None,
    start_mainloop: bool = True,
) -> int:
    """Launch the standalone FabThermSim wxPython desktop application.

    Parameters
    ----------
    board_path : str or pathlib.Path, optional
        Optional IPC-2581 (or ``.kicad_pcb``) file to load immediately on startup.
    heatsink_regions : sequence, optional
        Optional initial heatsink rectangles on ``User.Eco1``.
    stackup_override : dict, optional
        Optional stackup overrides.
    heatsink_side : str, optional
        Heatsink attachment side (``'bottom'`` or ``'top'``). When ``None``
        and ``board_path`` has a ``.fabthermsim.json`` sidecar, that saved
        side is restored automatically.
    wx_module : module, optional
        Optional ``wx`` module injection (used in unit tests).
    start_mainloop : bool, optional
        When ``True`` (default), enter ``app.MainLoop()``.

    Returns
    -------
    int
        Exit code (``0`` on clean exit, ``1`` if ``wxPython`` is missing).
    """
    wx = _import_wx(wx_module)
    if wx is None:
        sys.stderr.write(WX_INSTALL_MESSAGE + "\n")
        sys.stderr.flush()
        return 1

    app = wx.GetApp() if hasattr(wx, "GetApp") else None
    if app is None:
        app = wx.App(False)

    controller = StandaloneThermalController(wx_module=wx)
    explicit_regions = (
        api.normalize_heatsink_regions(heatsink_regions)
        if heatsink_regions is not None
        else None
    )
    explicit_side = (
        normalize_heatsink_side(heatsink_side)
        if heatsink_side is not None
        else None
    )
    if explicit_side is not None:
        controller.set_heatsink_side(explicit_side)
    if explicit_regions:
        controller.heatsink_regions = explicit_regions
    if stackup_override:
        controller.stackup_override = dict(stackup_override)

    FrameCls = create_main_frame_class(wx)
    frame = FrameCls(controller)
    if board_path is not None:
        frame.load_board_file(
            str(board_path),
            heatsink_regions=explicit_regions,
            heatsink_side=explicit_side,
        )
    frame.Show()

    if start_mainloop:
        app.MainLoop()
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    """CLI entrypoint for ``fabthermsim-gui``."""
    parser = argparse.ArgumentParser(
        prog="fabthermsim-gui",
        description="Launch the FabThermSim standalone IPC-2581 desktop GUI.",
    )
    parser.add_argument(
        "board",
        nargs="?",
        default=None,
        help="Optional IPC-2581 (.xml, .cvg, .zip) file to open on startup.",
    )
    parser.add_argument(
        "--heatsink-file",
        metavar="PATH",
        help="Load saved TIM heatsink regions and side from a .fabthermsim.json file.",
    )
    parser.add_argument(
        "--heatsink-rect",
        action="append",
        metavar="X,Y,W,H",
        help="Initial User.Eco1 heatsink rectangle in KiCad Y-down mm.",
    )
    parser.add_argument(
        "--heatsink-poly",
        action="append",
        metavar="X1,Y1;X2,Y2;...",
        help="Initial User.Eco1 heatsink polygon vertices in KiCad Y-down mm.",
    )
    parser.add_argument(
        "--heatsink-side",
        choices=("bottom", "top"),
        default=None,
        help="Heatsink attachment side: 'bottom' (B.Cu) or 'top' (F.Cu).",
    )
    args = parser.parse_args(argv)

    regions: Optional[List[Dict[str, Any]]] = None
    eff_side: Optional[str] = args.heatsink_side
    if args.heatsink_file or args.heatsink_rect or args.heatsink_poly:
        from .cli import _CliUsageError, _parse_heatsink_inputs

        try:
            regions, file_side = _parse_heatsink_inputs(args)
        except _CliUsageError as exc:
            sys.stderr.write(f"Error: {exc}\n")
            return 2
        if eff_side is None and file_side is not None:
            eff_side = file_side

    return launch_gui(
        board_path=args.board,
        heatsink_regions=regions,
        heatsink_side=eff_side,
    )


if __name__ == "__main__":
    sys.exit(main())
