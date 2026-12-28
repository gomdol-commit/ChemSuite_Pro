"""
OrcaAppAPI - all methods called from the Web UI via pywebview.api.
Mirrors the v38 API style: every method returns a dict with 'success'.
User data (settings, logs, pipeline state) lives in a per-user data home
(%APPDATA%/ORCA_Runner_Pro by default) so it survives upgrades without
leaving files beside the exe.
"""

import os
import re
import sys
import json
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import native_dialog, system_metrics, run_log
from core.batch import (
    hardware_profile, detect_orca_version, recommend_concurrency, reset_hardware_cache,
)
from core.batch import (
    RDKIT_AVAILABLE, DEFAULT_METHOD_LINE, GenerationConstraints,
    BASE_DEFAULT_METHOD_LINE,
    generate_molecules, write_generated_batch, scan_directory,
    presets_for_version, load_preset_tables, save_preset_tables,
    S1_DEFAULT_METHOD_LINE, read_xyz_coordinates, generate_s1_batch,
    SOC_DEFAULT_METHOD_LINE, generate_soc_batch,
    T1_DEFAULT_METHOD_LINE, generate_t1_batch,
    FORCE_DEFAULT_METHOD_LINE, generate_force_batch,
    FREQ_DEFAULT_METHOD_LINE, generate_freq_batch,
    CleanupRunner,
    PipelineRunner, STAGE_ORDER, STAGE_LABELS, DEFAULT_DIR_NAMES,
    DEFAULT_STAGE_CONFIG, default_targets, normalize_stages, stage_mode,
    audit_directories, apply_alignment, candidate_xyz_files,
    resolve_converter, scan_gbw, scan_gbw_stages, convert_batch,
    derive_molden_root, ensure_molden_root,
    normalize_conv_stages, conv_stage_roots, CONV_STAGE_LABELS,
    resolve_multiwfn, bundled_multiwfn, scan_molden, scan_molden_stages,
    fch_convert_batch,
    normalize_he_stages, HE_STAGE_LABELS, HE_DIR_NAME, DEFAULT_GRID, DEFAULT_STATE,
    derive_he_root, scan_hole_electron, he_convert_batch,
    normalize_nto_stages, NTO_STAGE_LABELS, NTO_DIR_NAME,
    derive_nto_root, scan_nto, nto_convert_batch,
    normalize_orbital_cube_stages, scan_orbital_cubes, orb_convert_batch,
    bundled_vmd, resolve_vmd, normalize_vmd_stages, scan_vmd_cubes,
    vmd_build_tcl_script, vmd_open_batch, DEFAULT_ISOVAL, VMD_STAGE_LABELS,
    vmd_render_resolve_tools, vmd_render_scan, vmd_render_batch,
    VMD_RENDER_ISOVAL, VMD_RENDER_RES, VMD_RENDER_AASAMPLES,
    HE_BMP_ISOVAL, HE_BMP_SCALE, HE_BMP_CONCURRENCY,
    he_bmp_scan as he_bmp_scan_core,
    he_bmp_render_batch as he_bmp_render_batch_core,
    ADSORPTION_DEFAULT_ROOT, ADSORPTION_SYSTEMS, ADSORPTION_EXCEL_NAME,
    adsorption_normalize_root, scan_adsorption, AdsorptionRunner,
    ESP_SOURCE_ROOT, ESP_OUTPUT_ROOT, ESP_ISOVAL, ESP_CMIN, ESP_CMAX,
    ESP_BONE_RADIUS, ESP_OPACITY, ESP_RES, ESP_AASAMPLES, ESP_CONCURRENCY,
    esp_normalize_source_root, esp_normalize_output_root,
    scan_esp as scan_esp_core, esp_render_fch as esp_render_fch_core,
    esp_render_batch as esp_render_batch_core,
)
from core.batch.cleanup_runner import TARGET_STAGE
from core.batch.spectrum_generator import (
    SPECTRA as SPECTRUM_SPECS, SPECTRUM_ORDER, SPECTRUM_GROUPS, GROUP_LABELS,
    ORCA_VERSIONS, METHOD_PRESETS, METHOD_PRESET_ORDER,
    build_method_line, generate_spectrum_batch,
)


# v1.79: minimal CPK colours for the 3D ball-and-stick vibration viewer.
_CPK = {
    "H": (240, 240, 240), "C": (90, 90, 90), "N": (48, 80, 248),
    "O": (255, 13, 13), "F": (144, 224, 80), "S": (255, 255, 48),
    "P": (255, 128, 0), "Cl": (31, 240, 31), "Br": (166, 41, 41),
    "I": (148, 0, 148), "B": (255, 181, 181), "Si": (240, 204, 160),
}


def _element_color(symbol):
    return _CPK.get(str(symbol or "").strip().capitalize(), (255, 20, 147))


class OrcaAppAPI:
    def __init__(self, app_home):
        self.app_home = app_home
        # app_home is the runtime data home (v1.37: %APPDATA%/ORCA_Runner_Pro).
        # output_dir is kept as an alias for API compatibility (open_output_folder).
        self.output_dir = app_home
        self.config_path = os.path.join(app_home, "config.json")
        self.log_dir = os.path.join(app_home, "logs")
        self._window = None
        self.cfg = self._load_config()

        # Molecule-generation presets (version-aware, user-editable JSON).
        self.method_preset_path = os.path.join(app_home, "method_presets.json")
        self.method_presets = load_preset_tables(self.method_preset_path)
        self.last_generated: dict[str, Any] = {
            "root": "", "molecules": [], "method_line": DEFAULT_METHOD_LINE,
            "constraints": {}, "maxcore_mb": 2000, "nprocs": 1,
        }
        self.last_s1: dict[str, Any] = {
            "written": [], "skipped": [], "source_root": "", "target_root": "",
        }
        self.last_soc: dict[str, Any] = {
            "written": [], "skipped": [], "source_root": "", "target_root": "",
        }
        self.last_t1: dict[str, Any] = {
            "written": [], "skipped": [], "source_root": "", "target_root": "",
        }
        self.last_force: dict[str, Any] = {
            "written": [], "skipped": [], "source_root": "", "target_root": "",
        }
        self.last_freq: dict[str, Any] = {
            "written": [], "skipped": [], "source_root": "", "target_root": "",
        }
        # One-click six-stage pipeline (state in data home, survives upgrades).
        self.pipeline_state_path = os.path.join(app_home, "pipeline_state.json")
        # v1.23: one independent cleanup runner per page, but globally exclusive.
        # v1.27: daily run logs + batch-complete notification callback.
        # v1.36: failure-record file support fully removed (no path attribute).
        self.cleanup_runners: dict[str, CleanupRunner] = {
            key: CleanupRunner(
                stage=key, log_dir=self.log_dir,
                on_finish=self._on_batch_finish, on_fail=self._fail_notifier,
            )
            for key in ("molgen", "s1opt", "socopt", "t1opt", "forceopt", "freqopt")
        }
        # v1.37: legacy exe-folder files (including the v1.16
        # output/pipeline_state.json) are migrated once in main.py before this
        # API is constructed; no in-place migration is needed here.
        self.pipeline = PipelineRunner(
            state_path=self.pipeline_state_path,
            log_dir=self.log_dir, on_finish=self._on_batch_finish,
            on_fail=self._fail_notifier,
        )
        # v1.58: fixed three-system oxygen adsorption workflow.
        self.adsorption = AdsorptionRunner()
        self._fail_notify_count = 0
        # v1.39: last GBW -> Molden batch result (kept in memory only).
        self.last_gbw: dict[str, Any] = {
            "success": True, "total": 0, "done": 0, "skipped": 0,
            "failed": 0, "results": [], "converter": "",
        }
        # v1.40: source root used for the most recent target derivation; this
        # keeps "source unchanged" true even before the user presses Save.
        self._gbw_derived_from: str = ""
        # v1.41: last Molden -> FCH batch result (kept in memory only).
        self.last_fch: dict[str, Any] = {
            "success": True, "total": 0, "done": 0, "skipped": 0,
            "failed": 0, "results": [], "multiwfn": "",
        }
        # v1.44: last hole/electron batch result (kept in memory only).
        self.last_he: dict[str, Any] = {
            "success": True, "total": 0, "done": 0, "skipped": 0,
            "failed": 0, "results": [], "multiwfn": "", "excited_state": DEFAULT_STATE,
        }
        # v1.45: last VMD visualisation batch result (memory only).
        self.last_vmd: dict[str, Any] = {
            "success": True, "total": 0, "done": 0, "failed": 0,
            "results": [], "vmd": "", "isoval": DEFAULT_ISOVAL,
        }
        # v1.51: last orbital-cube -> BMP batch result (memory only).
        self.last_vr: dict[str, Any] = {
            "success": True, "total": 0, "done": 0, "skipped": 0,
            "failed": 0, "results": [], "vmd": "", "tachyon": "",
        }
        # v1.56: last hole/electron -> BMP batch result (memory only).
        self.last_he_bmp: dict[str, Any] = {
            "success": True, "total": 0, "done": 0, "skipped": 0,
            "failed": 0, "results": [], "vmd": "", "tachyon": "",
        }
        # v1.58: last adsorption workflow status is kept in AdsorptionRunner.
        # v1.60: last electrostatic-potential BMP batch result (memory only).
        self.last_esp: dict[str, Any] = {
            "success": True, "mode": "", "total": 0, "done": 0,
            "skipped": 0, "failed": 0, "results": [],
            "output_root": "", "multiwfn": "", "vmd": "", "tachyon": "",
        }

    # ------------------------------------------------------------------
    # v1.39: GBW -> Molden batch conversion (orca_2mkl, no Multiwfn needed)
    # ------------------------------------------------------------------
    def gbw_converter_config(self):
        """Return the resolved converter path and remembered roots."""
        converter = resolve_converter(
            self.cfg.get("orca_path", ""), self.cfg.get("gbw_converter_override", "")
        )
        return {
            "success": True,
            "converter": converter,
            "available": bool(converter and os.path.isfile(converter)),
            "hint": "" if converter else (
                "未找到 orca_2mkl.exe：请在「设置与说明」指定 orca.exe 路径，"
                "或在下方手动填写 orca_2mkl.exe 的完整路径。"
            ),
            "source_root": self.cfg.get("gbw_source_root", ""),
            "target_root": self.cfg.get("gbw_target_root", ""),
            "converter_override": self.cfg.get("gbw_converter_override", ""),
            # v1.43: shared stage selection (GBW->Molden and Molden->FCH).
            "stages": normalize_conv_stages(self.cfg.get("conv_stages", [])),
            "stage_labels": CONV_STAGE_LABELS,
        }

    def gbw_sync_target(self, source_root="", target_root=""):
        """Derive the sibling Molden root from the source root (v1.40).

        When the source path is unchanged, an already chosen target is kept;
        only a changed source re-derives (and overwrites) the target. The
        directory is created on demand. This method does not persist config:
        ``gbw_save_roots`` remains the explicit save action.
        """
        source = str(source_root or "").strip()
        saved_source = str(self.cfg.get("gbw_source_root", "") or "").strip()
        saved_target = str(self.cfg.get("gbw_target_root", "") or "").strip()
        current_target = str(target_root or "").strip()
        if not source:
            return {
                "success": True, "changed": False, "created": False,
                "target_root": current_target or saved_target,
                "derived": "", "warning": "",
            }
        derived = derive_molden_root(source)
        if source == saved_source and saved_target:
            # Saved config is authoritative for this source (v1.39 custom
            # targets survive an upgrade; switching back also restores them).
            return {
                "success": True, "changed": False, "created": False,
                "target_root": saved_target, "derived": derived, "warning": "",
            }
        if source == self._gbw_derived_from and current_target:
            # Same source as the last derivation, not saved yet: keep the
            # value already shown in the UI instead of re-deriving.
            return {
                "success": True, "changed": False, "created": False,
                "target_root": current_target, "derived": derived, "warning": "",
            }
        self._gbw_derived_from = source
        created, error = ensure_molden_root(derived)
        return {
            "success": True, "changed": True, "created": created,
            "target_root": derived, "derived": derived,
            "warning": ("警告：自动创建 Molden 输出目录失败：" + error) if error else "",
        }

    def gbw_save_roots(self, source_root="", target_root="", converter_override=""):
        """Persist the three paths; does not touch the settings-page fields."""
        self.cfg["gbw_source_root"] = str(source_root or "")
        self.cfg["gbw_target_root"] = str(target_root or "")
        self.cfg["gbw_converter_override"] = str(converter_override or "")
        ok = self._save_config()
        return {"success": ok, "error": None if ok else "路径保存失败"}

    def _conv_stages(self, stages=None):
        """v1.43: resolve the shared stage selection (config is the fallback)."""
        if stages:
            return normalize_conv_stages(stages)
        return normalize_conv_stages(self.cfg.get("conv_stages", []))

    def conv_save_stages(self, stages=None):
        """Persist the one stage selection shared by both converters."""
        resolved = normalize_conv_stages(stages)
        self.cfg["conv_stages"] = resolved
        ok = self._save_config()
        return {"success": ok, "stages": resolved,
                "error": None if ok else "阶段选择保存失败"}

    def gbw_scan(self, source_root="", target_root="", stages=None):
        root = source_root or self.cfg.get("gbw_source_root", "")
        target = target_root or self.cfg.get("gbw_target_root", "")
        if not root or not target:
            return {"success": False, "error": "请选择优化基态根目录和 Molden 输出根目录"}
        selected = self._conv_stages(stages)
        # v1.43: the multi-stage path applies only when the given root IS one
        # of the three stage folders (the UI always passes 优化基态). A legacy
        # flat root with an unrelated name keeps the v1.39 single-stage
        # behaviour, which also keeps old configs and the regression suite
        # working even if stage folders happen to share the same parent.
        if Path(root).name in CONV_STAGE_LABELS.values():
            return scan_gbw_stages(root, target, selected)
        return scan_gbw(root, target)

    def gbw_convert(
        self, source_root="", target_root="", converter_override="",
        concurrency=1, overwrite=False, timeout=300, stages=None,
    ):
        root = source_root or self.cfg.get("gbw_source_root", "")
        target = target_root or self.cfg.get("gbw_target_root", "")
        if not root or not target:
            return {"success": False, "error": "请选择优化基态根目录和 Molden 输出根目录"}
        override = converter_override or self.cfg.get("gbw_converter_override", "")
        converter = resolve_converter(self.cfg.get("orca_path", ""), override)
        if not converter:
            return {
                "success": False,
                "error": "未找到 orca_2mkl.exe：请先指定 ORCA 路径或手动填写转换器路径",
            }
        scanned = self.gbw_scan(root, target, stages)
        if not scanned.get("success"):
            return scanned
        # Pass every molecule to the core layer: convert_one() emits a proper
        # "skipped" record for existing outputs so the result table shows all
        # molecules, not just the ones that were actually converted.
        items = scanned["molecules"]
        result = convert_batch(
            items, converter, overwrite=bool(overwrite),
            concurrency=concurrency, timeout=timeout,
        )
        result.update(
            source_root=root, target_root=target,
            scanned=scanned["count"], existing=scanned["existing"],
            skipped_scan=scanned["skipped"],
            stage_status=scanned.get("stage_status", []),
            stages=scanned.get("stages", []),
        )
        self.last_gbw = dict(result)
        return result

    def gbw_last(self):
        return {"success": True, **getattr(self, "last_gbw", {})}

    # ------------------------------------------------------------------
    # v1.41: Molden -> FCH batch conversion (bundled Multiwfn, no install)
    # ------------------------------------------------------------------
    def fch_converter_config(self):
        path = resolve_multiwfn(self.cfg.get("multiwfn_override", ""))
        bundle = bundled_multiwfn()
        bundled = bool(
            path and bundle
            and os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(bundle))
        )
        return {
            "success": True,
            "multiwfn": path,
            "available": bool(path and os.path.isfile(path)),
            "bundled": bundled,
            "override": self.cfg.get("multiwfn_override", ""),
            "hint": "" if path else "内置 Multiwfn 缺失：请重新安装本程序",
        }

    def fch_save_override(self, multiwfn_override=""):
        self.cfg["multiwfn_override"] = str(multiwfn_override or "")
        ok = self._save_config()
        return {"success": ok, "error": None if ok else "路径保存失败"}

    def fch_scan(self, molden_root="", source_root="", stages=None):
        root = molden_root or self.cfg.get("gbw_target_root", "")
        extra = source_root or self.cfg.get("gbw_source_root", "")
        return scan_molden_stages(root, extra, self._conv_stages(stages))

    def fch_convert(
        self, molden_root="", source_root="", multiwfn_override="",
        concurrency=2, overwrite=False, timeout=300, stages=None,
    ):
        root = molden_root or self.cfg.get("gbw_target_root", "")
        extra = source_root or self.cfg.get("gbw_source_root", "")
        scanned = self.fch_scan(root, extra, stages)
        if not scanned.get("success"):
            return scanned
        override = multiwfn_override or self.cfg.get("multiwfn_override", "")
        multiwfn = resolve_multiwfn(override)
        if not multiwfn:
            return {"success": False, "error": "未找到 Multiwfn.exe"}
        result = fch_convert_batch(
            scanned["molecules"], multiwfn, overwrite=bool(overwrite),
            concurrency=concurrency, timeout=timeout,
        )
        result.update(
            molden_root=root, source_root=extra,
            scanned=scanned["count"], existing=scanned["existing"],
            stage_status=scanned.get("stage_status", []),
            stages=scanned.get("stages", []),
        )
        self.last_fch = dict(result)
        return result

    def fch_last(self):
        return {"success": True, **getattr(self, "last_fch", {})}

    # ------------------------------------------------------------------
    # v1.44: hole/electron distribution analysis (bundled Multiwfn)
    # ------------------------------------------------------------------
    def he_converter_config(self):
        """Return derived roots, remembered settings and Multiwfn status."""
        path = resolve_multiwfn(self.cfg.get("multiwfn_override", ""))
        bundle = bundled_multiwfn()
        bundled = bool(
            path and bundle
            and os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(bundle))
        )
        source = (self.cfg.get("he_source_root", "")
                  or self.cfg.get("gbw_source_root", ""))
        return {
            "success": True,
            "multiwfn": path,
            "available": bool(path and os.path.isfile(path)),
            "bundled": bundled,
            "hint": "" if path else "内置 Multiwfn 缺失：请重新安装本程序",
            "fch_root": self.cfg.get("he_fch_root", "") or self.cfg.get("gbw_target_root", ""),
            "source_root": source,
            "output_root": derive_he_root(source),
            "output_dir_name": HE_DIR_NAME,
            "stages": normalize_he_stages(self.cfg.get("he_stages", [])),
            "stage_labels": HE_STAGE_LABELS,
            "excited_state": int(self.cfg.get("he_excited_state", DEFAULT_STATE) or DEFAULT_STATE),
            "grid": str(self.cfg.get("he_grid", DEFAULT_GRID) or DEFAULT_GRID),
            "concurrency": int(self.cfg.get("he_concurrency", 1) or 1),
            "overwrite": bool(self.cfg.get("he_overwrite", False)),
            "timeout": int(self.cfg.get("he_timeout", 600) or 600),
        }

    def he_save_config(
        self, fch_root="", source_root="", stages=None,
        excited_state=DEFAULT_STATE, grid=DEFAULT_GRID,
        concurrency=1, overwrite=False, timeout=600,
    ):
        """Persist the hole/electron settings (paths + stage + run params)."""
        resolved = normalize_he_stages(stages)
        self.cfg["he_fch_root"] = str(fch_root or "")
        # The source root and stage selection are shared with the other two
        # converters via gbw_source_root; we keep a dedicated copy for the
        # stage checkboxes so unchecking S1 here cannot change the FCH page.
        self.cfg["he_source_root"] = str(source_root or "")
        self.cfg["he_stages"] = resolved
        try:
            self.cfg["he_excited_state"] = max(1, int(excited_state))
        except (TypeError, ValueError):
            self.cfg["he_excited_state"] = DEFAULT_STATE
        self.cfg["he_grid"] = str(grid or DEFAULT_GRID)
        try:
            self.cfg["he_concurrency"] = max(1, min(7, int(concurrency)))
        except (TypeError, ValueError):
            self.cfg["he_concurrency"] = 1
        self.cfg["he_overwrite"] = bool(overwrite)
        try:
            self.cfg["he_timeout"] = max(30, int(timeout))
        except (TypeError, ValueError):
            self.cfg["he_timeout"] = 600
        ok = self._save_config()
        return {"success": ok, "stages": resolved,
                "error": None if ok else "空穴电子分析设置保存失败"}

    def _he_stages(self, stages=None):
        if stages:
            return normalize_he_stages(stages)
        return normalize_he_stages(self.cfg.get("he_stages", []))

    def _he_roots(self, fch_root="", source_root=""):
        root = fch_root or self.cfg.get("he_fch_root", "") or self.cfg.get("gbw_target_root", "")
        source = source_root or self.cfg.get("he_source_root", "") or self.cfg.get("gbw_source_root", "")
        return root, source

    def he_scan(self, fch_root="", source_root="", stages=None):
        root, source = self._he_roots(fch_root, source_root)
        return scan_hole_electron(root, source, self._he_stages(stages))

    def he_convert(
        self, fch_root="", source_root="", stages=None,
        excited_state=DEFAULT_STATE, concurrency=1, overwrite=False, timeout=600,
    ):
        root, source = self._he_roots(fch_root, source_root)
        scanned = self.he_scan(root, source, stages)
        if not scanned.get("success"):
            return scanned
        multiwfn = resolve_multiwfn(self.cfg.get("multiwfn_override", ""))
        if not multiwfn:
            return {"success": False, "error": "未找到 Multiwfn.exe"}
        try:
            state = max(1, int(excited_state))
        except (TypeError, ValueError):
            state = DEFAULT_STATE
        grid = str(self.cfg.get("he_grid", DEFAULT_GRID) or DEFAULT_GRID)
        result = he_convert_batch(
            scanned["molecules"], multiwfn, excited_state=state, grid=grid,
            overwrite=bool(overwrite), concurrency=concurrency, timeout=timeout,
        )
        result.update(
            fch_root=root, source_root=source, output_root=scanned["output_root"],
            scanned=scanned["count"], existing=scanned["existing"],
            skipped_scan=scanned["skipped"], stage_status=scanned.get("stage_status", []),
            stages=scanned.get("stages", []),
        )
        self.last_he = dict(result)
        return result

    def he_last(self):
        return {"success": True, **getattr(self, "last_he", {})}

    # ------------------------------------------------------------------
    # v1.49: natural transition orbitals (bundled Multiwfn, S1 and T1)
    # ------------------------------------------------------------------
    def nto_converter_config(self):
        """Return derived roots, remembered settings and Multiwfn status."""
        path = resolve_multiwfn(self.cfg.get("multiwfn_override", ""))
        bundle = bundled_multiwfn()
        bundled = bool(
            path and bundle
            and os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(bundle))
        )
        source = (self.cfg.get("nto_source_root", "")
                  or self.cfg.get("gbw_source_root", ""))
        return {
            "success": True,
            "multiwfn": path,
            "available": bool(path and os.path.isfile(path)),
            "bundled": bundled,
            "hint": "" if path else "内置 Multiwfn 缺失：请重新安装本程序",
            "fch_root": self.cfg.get("nto_fch_root", "") or self.cfg.get("gbw_target_root", ""),
            "source_root": source,
            "output_root": derive_nto_root(source),
            "output_dir_name": NTO_DIR_NAME,
            "stages": normalize_nto_stages(self.cfg.get("nto_stages", [])),
            "stage_labels": NTO_STAGE_LABELS,
            "excited_state": int(self.cfg.get("nto_excited_state", DEFAULT_STATE) or DEFAULT_STATE),
            "concurrency": int(self.cfg.get("nto_concurrency", 1) or 1),
            "overwrite": bool(self.cfg.get("nto_overwrite", False)),
            "timeout": int(self.cfg.get("nto_timeout", 600) or 600),
        }

    def nto_save_config(
        self, fch_root="", source_root="", stages=None,
        excited_state=DEFAULT_STATE, concurrency=1, overwrite=False, timeout=600,
    ):
        """Persist NTO paths, stage selection and run parameters."""
        resolved = normalize_nto_stages(stages)
        self.cfg["nto_fch_root"] = str(fch_root or "")
        self.cfg["nto_source_root"] = str(source_root or "")
        self.cfg["nto_stages"] = resolved
        try:
            self.cfg["nto_excited_state"] = max(1, int(excited_state))
        except (TypeError, ValueError):
            self.cfg["nto_excited_state"] = DEFAULT_STATE
        try:
            self.cfg["nto_concurrency"] = max(1, min(7, int(concurrency)))
        except (TypeError, ValueError):
            self.cfg["nto_concurrency"] = 1
        self.cfg["nto_overwrite"] = bool(overwrite)
        try:
            self.cfg["nto_timeout"] = max(30, int(timeout))
        except (TypeError, ValueError):
            self.cfg["nto_timeout"] = 600
        ok = self._save_config()
        return {"success": ok, "stages": resolved,
                "error": None if ok else "自然轨道跃迁设置保存失败"}

    def _nto_stages(self, stages=None):
        if stages:
            return normalize_nto_stages(stages)
        return normalize_nto_stages(self.cfg.get("nto_stages", []))

    def _nto_roots(self, fch_root="", source_root=""):
        root = fch_root or self.cfg.get("nto_fch_root", "") or self.cfg.get("gbw_target_root", "")
        source = source_root or self.cfg.get("nto_source_root", "") or self.cfg.get("gbw_source_root", "")
        return root, source

    def nto_scan(self, fch_root="", source_root="", stages=None):
        root, source = self._nto_roots(fch_root, source_root)
        return scan_nto(root, source, self._nto_stages(stages))

    def nto_convert(
        self, fch_root="", source_root="", stages=None,
        excited_state=DEFAULT_STATE, concurrency=1, overwrite=False, timeout=600,
    ):
        root, source = self._nto_roots(fch_root, source_root)
        scanned = self.nto_scan(root, source, stages)
        if not scanned.get("success"):
            return scanned
        multiwfn = resolve_multiwfn(self.cfg.get("multiwfn_override", ""))
        if not multiwfn:
            return {"success": False, "error": "未找到 Multiwfn.exe"}
        try:
            state = max(1, int(excited_state))
        except (TypeError, ValueError):
            state = DEFAULT_STATE
        result = nto_convert_batch(
            scanned["molecules"], multiwfn, excited_state=state,
            overwrite=bool(overwrite), concurrency=concurrency, timeout=timeout,
        )
        result.update(
            fch_root=root, source_root=source, output_root=scanned["output_root"],
            scanned=scanned["count"], existing=scanned["existing"],
            skipped_scan=scanned["skipped"], stage_status=scanned.get("stage_status", []),
            stages=scanned.get("stages", []),
        )
        self.last_nto = dict(result)
        return result

    def nto_last(self):
        return {"success": True, **getattr(self, "last_nto", {})}

    # ------------------------------------------------------------------
    # v1.50: orbital cube export from NTO .fch (bundled Multiwfn)
    # ------------------------------------------------------------------
    def _orb_stages(self, stages=None):
        if stages:
            return normalize_orbital_cube_stages(stages)
        return normalize_orbital_cube_stages(self.cfg.get("orb_stages", []))

    def _orb_output_root(self, output_root=""):
        # Reuse the NTO output root; fall back to the derived default.
        return (output_root or self.cfg.get("nto_output_root", "")
                or derive_nto_root(
                    self.cfg.get("nto_source_root", "")
                    or self.cfg.get("gbw_source_root", "")
                ))

    def orbital_cube_config(self, output_root=""):
        """Availability, derived NTO root and remembered orb settings."""
        path = resolve_multiwfn(self.cfg.get("multiwfn_override", ""))
        bundle = bundled_multiwfn()
        bundled = bool(
            path and bundle
            and os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(bundle))
        )
        root = self._orb_output_root(output_root)
        return {
            "success": True,
            "multiwfn": path,
            "available": bool(path and os.path.isfile(path)),
            "bundled": bundled,
            "hint": "" if path else "内置 Multiwfn 缺失：请重新安装本程序",
            "output_root": root,
            "output_dir_name": NTO_DIR_NAME,
            "stages": self._orb_stages(),
            "stage_labels": NTO_STAGE_LABELS,
            "concurrency": int(self.cfg.get("orb_concurrency", 1) or 1),
            "overwrite": bool(self.cfg.get("orb_overwrite", False)),
            "timeout": int(self.cfg.get("orb_timeout", 600) or 600),
        }

    def orbital_cube_save_config(
        self, output_root="", stages=None, concurrency=1,
        overwrite=False, timeout=600,
    ):
        """Persist orbital-cube run parameters (output root follows NTO)."""
        resolved = normalize_orbital_cube_stages(stages)
        self.cfg["orb_output_root"] = str(output_root or "")
        self.cfg["orb_stages"] = resolved
        try:
            self.cfg["orb_concurrency"] = max(1, min(7, int(concurrency)))
        except (TypeError, ValueError):
            self.cfg["orb_concurrency"] = 1
        self.cfg["orb_overwrite"] = bool(overwrite)
        try:
            self.cfg["orb_timeout"] = max(30, int(timeout))
        except (TypeError, ValueError):
            self.cfg["orb_timeout"] = 600
        ok = self._save_config()
        return {"success": ok, "stages": resolved,
                "error": None if ok else "轨道 cub 设置保存失败"}

    def orbital_cube_scan(self, output_root="", stages=None):
        return scan_orbital_cubes(self._orb_output_root(output_root),
                                  self._orb_stages(stages))

    def orbital_cube_convert(
        self, output_root="", stages=None, concurrency=1,
        overwrite=False, timeout=600,
    ):
        root = self._orb_output_root(output_root)
        scanned = self.orbital_cube_scan(root, stages)
        if not scanned.get("success"):
            return scanned
        multiwfn = resolve_multiwfn(self.cfg.get("multiwfn_override", ""))
        if not multiwfn:
            return {"success": False, "error": "未找到 Multiwfn.exe"}
        result = orb_convert_batch(
            scanned["molecules"], multiwfn, overwrite=bool(overwrite),
            concurrency=concurrency, timeout=timeout,
        )
        result.update(
            output_root=root, scanned=scanned["count"],
            existing=scanned["existing"],
            skipped_scan=scanned["skipped"],
            stage_status=scanned.get("stage_status", []),
            stages=scanned.get("stages", []),
        )
        self.last_orbital_cube = dict(result)
        return result

    def orbital_cube_last(self):
        return {"success": True, **getattr(self, "last_orbital_cube", {})}

    # ------------------------------------------------------------------
    # v1.45: VMD cube visualisation (bundled VMD, one window per molecule)
    # ------------------------------------------------------------------
    def vmd_config(self):
        """VMD availability + the auto-derived cube root from the HE settings."""
        path = resolve_vmd(self.cfg.get("vmd_override", ""))
        bundled = bundled_vmd()
        he_root = self.cfg.get("vmd_he_root", "") or self.cfg.get("he_output_root", "")
        if not he_root:
            he_root = derive_he_root(
                self.cfg.get("he_source_root", "") or self.cfg.get("gbw_source_root", "")
            )
        return {
            "success": True,
            "vmd": path, "bundled": bool(bundled),
            "available": bool(path and os.path.isfile(path)),
            "hint": "" if path else "内置 VMD 缺失：请重新安装本程序",
            "he_root": he_root,
            "stages": normalize_vmd_stages(self.cfg.get("vmd_stages")),
            "stage_labels": {"s1": "S1优化", "t1": "T1优化"},
            "isoval": self.cfg.get("vmd_isoval", DEFAULT_ISOVAL) or DEFAULT_ISOVAL,
        }

    def vmd_save_config(self, he_root="", stages=None, isoval=DEFAULT_ISOVAL):
        self.cfg["vmd_he_root"] = str(he_root or "")
        self.cfg["vmd_stages"] = normalize_vmd_stages(stages)
        self.cfg["vmd_isoval"] = str(isoval or DEFAULT_ISOVAL)
        self._save_config()
        return {"success": True}

    def vmd_scan(self, he_root="", stages=None):
        root = he_root or self.cfg.get("vmd_he_root", "") or self.cfg.get("he_output_root", "")
        if not root:
            root = derive_he_root(
                self.cfg.get("he_source_root", "") or self.cfg.get("gbw_source_root", "")
            )
        if not root:
            return {"success": False, "error": "请先设置空穴电子分析输出根目录"}
        return scan_vmd_cubes(root, stages or self.cfg.get("vmd_stages"))

    def vmd_open(self, he_root="", stages=None, isoval=DEFAULT_ISOVAL,
                 selection=None):
        """Open the selected (or all scanned) molecules in bundled VMD."""
        override = self.cfg.get("vmd_override", "")
        vmd = resolve_vmd(override)
        if not vmd or not os.path.isfile(vmd):
            return {"success": False, "error": "未找到内置 VMD.exe"}
        scanned = self.vmd_scan(he_root, stages)
        if not scanned.get("success"):
            return scanned
        items = scanned["molecules"]
        selected = list(selection or [])
        if selected:
            wanted = {(str(x.get("stage", "")), str(x.get("name", ""))) for x in selected}
            items = [m for m in items if (m["stage"], m["name"]) in wanted]
        if not items:
            return {
                "success": True, "total": 0, "done": 0, "failed": 0,
                "results": [], "vmd": vmd, "isoval": isoval,
                "note": "没有可打开的 cub 文件",
            }
        result = vmd_open_batch(items, vmd, isoval=isoval or DEFAULT_ISOVAL)
        result.update(
            he_root=scanned["he_root"], skipped=scanned.get("skipped", []),
            stage_status=scanned.get("stage_status", []),
        )
        self.last_vmd = dict(result)
        return result

    def vmd_last(self):
        return {"success": True, **getattr(self, "last_vmd", {})}

    # ------------------------------------------------------------------
    # v1.51: orbital cube -> BMP batch rendering (bundled VMD + Tachyon).
    def _vr_stages(self, stages=None):
        if stages:
            return normalize_vmd_stages(stages)
        return normalize_vmd_stages(self.cfg.get("vr_stages", []))

    def vmd_render_config(self, output_root=""):
        tools = vmd_render_resolve_tools(self.cfg.get("vmd_override", ""))
        return {
            "success": True,
            "vmd": tools["vmd"], "tachyon": tools["tachyon"],
            "available": bool(tools["vmd"] and tools["tachyon"]),
            "bundled": tools["source"] == "bundled",
            "hint": "" if tools["vmd"] else "内置 VMD/Tachyon 缺失：请用内置 VMD 或设置 vmd 目录",
            "output_root": self._orb_output_root(output_root),
            "output_dir_name": NTO_DIR_NAME,
            "stages": self._vr_stages(),
            "stage_labels": VMD_STAGE_LABELS,
            "isoval": self.cfg.get("vr_isoval", VMD_RENDER_ISOVAL),
            "res": self.cfg.get("vr_res", VMD_RENDER_RES),
            "aasamples": self.cfg.get("vr_aasamples", VMD_RENDER_AASAMPLES),
            "rot_x": self.cfg.get("vr_rot_x", "20"),
            "rot_y": self.cfg.get("vr_rot_y", "20"),
            "scale": self.cfg.get("vr_scale", "1.3"),
            "concurrency": int(self.cfg.get("vr_concurrency", 2) or 2),
            "overwrite": bool(self.cfg.get("vr_overwrite", False)),
            "timeout": int(self.cfg.get("vr_timeout", 180) or 180),
            # v1.63: user hex colours ("" = stock colour)
            "homo_color": str(self.cfg.get("vr_homo_color", "") or ""),
            "lumo_color": str(self.cfg.get("vr_lumo_color", "") or ""),
        }

    def vmd_render_save_config(
        self, output_root="", stages=None, isoval=VMD_RENDER_ISOVAL,
        res=VMD_RENDER_RES, aasamples=VMD_RENDER_AASAMPLES,
        rot_x="20", rot_y="20", scale="1.3",
        concurrency=2, overwrite=False, timeout=180,
    ):
        resolved = self._vr_stages(stages)
        self.cfg["vr_root"] = str(output_root or "")
        self.cfg["vr_stages"] = resolved
        self.cfg["vr_isoval"] = str(isoval or VMD_RENDER_ISOVAL)
        self.cfg["vr_res"] = str(res or VMD_RENDER_RES)
        self.cfg["vr_aasamples"] = str(aasamples or VMD_RENDER_AASAMPLES)
        self.cfg["vr_rot_x"] = str(rot_x or "20")
        self.cfg["vr_rot_y"] = str(rot_y or "20")
        self.cfg["vr_scale"] = str(scale or "1.3")
        try:
            self.cfg["vr_concurrency"] = max(1, min(7, int(concurrency)))
        except (TypeError, ValueError):
            self.cfg["vr_concurrency"] = 2
        self.cfg["vr_overwrite"] = bool(overwrite)
        try:
            self.cfg["vr_timeout"] = max(30, int(timeout))
        except (TypeError, ValueError):
            self.cfg["vr_timeout"] = 180
        ok = self._save_config()
        return {"success": ok, "stages": resolved,
                "error": None if ok else "轨道 BMP 设置保存失败"}

    def vmd_render_scan(self, output_root="", stages=None):
        return vmd_render_scan(self._orb_output_root(output_root),
                               self._vr_stages(stages))

    def vmd_render_convert(
        self, output_root="", stages=None, isoval=VMD_RENDER_ISOVAL,
        res=VMD_RENDER_RES, aasamples=VMD_RENDER_AASAMPLES,
        rot_x="20", rot_y="20", scale="1.3",
        concurrency=2, overwrite=False, timeout=180,
    ):
        root = self._orb_output_root(output_root)
        scanned = self.vmd_render_scan(root, stages)
        if not scanned.get("success"):
            return scanned
        tools = vmd_render_resolve_tools(self.cfg.get("vmd_override", ""))
        if not tools["vmd"] or not tools["tachyon"]:
            return {"success": False, "error": "未找到内置 VMD 或 Tachyon.exe"}
        result = vmd_render_batch(
            scanned, tools, isoval=isoval, res=res, aasamples=aasamples,
            rotate_x=rot_x, rotate_y=rot_y, scale=scale,
            overwrite=bool(overwrite), concurrency=concurrency, timeout=timeout,
            homo_color=str(self.cfg.get("vr_homo_color", "") or ""),
            lumo_color=str(self.cfg.get("vr_lumo_color", "") or ""),
        )
        result.update(
            output_root=root, scanned=scanned["count"],
            vmd=tools["vmd"], tachyon=tools["tachyon"],
            skipped_scan=scanned.get("skipped", []),
            stage_status=scanned.get("stage_status", []),
            stages=scanned.get("stages", []),
        )
        self.last_vr = dict(result)
        return result

    def vmd_render_last(self):
        return {"success": True, **getattr(self, "last_vr", {})}

    # ------------------------------------------------------------------
    # v1.56: hole/electron cube pairs -> one BMP per molecule.
    # Fixed visual parameters (consensus Q5); no new root or stage boxes.
    def _he_bmp_root(self, he_root=""):
        root = str(he_root or "").strip()
        if root:
            return root
        root = str(self.cfg.get("vmd_he_root", "")
                   or self.cfg.get("he_output_root", "") or "").strip()
        if root:
            return root
        return derive_he_root(
            self.cfg.get("he_source_root", "") or self.cfg.get("gbw_source_root", "")
        )

    def he_bmp_config(self, he_root=""):
        tools = vmd_render_resolve_tools(self.cfg.get("vmd_override", ""))
        return {
            "success": True,
            "vmd": tools["vmd"], "tachyon": tools["tachyon"],
            "available": bool(tools["vmd"] and tools["tachyon"]),
            "bundled": tools["source"] == "bundled",
            "hint": "" if tools["vmd"] else "内置 VMD/Tachyon 缺失：请重新安装本程序",
            "he_root": self._he_bmp_root(he_root),
            "stages": normalize_vmd_stages(self.cfg.get("vmd_stages")),
            "stage_labels": VMD_STAGE_LABELS,
            "isoval": HE_BMP_ISOVAL, "res": VMD_RENDER_RES,
            "aasamples": VMD_RENDER_AASAMPLES, "rotate_x": "90",
            "scale": HE_BMP_SCALE, "concurrency": HE_BMP_CONCURRENCY,
            "timeout": 180,
            "overwrite": bool(self.cfg.get("he_bmp_overwrite", False)),
            # v1.63: user hex colours ("" = stock colour).
            "hole_color": str(self.cfg.get("he_hole_color", "") or ""),
            "electron_color": str(self.cfg.get("he_electron_color", "") or ""),
        }

    def he_bmp_save_config(self, overwrite=False):
        self.cfg["he_bmp_overwrite"] = bool(overwrite)
        ok = self._save_config()
        return {"success": ok, "error": None if ok else "空穴电子 BMP 设置保存失败"}

    def he_bmp_scan(self, he_root="", stages=None):
        root = self._he_bmp_root(he_root)
        if not root:
            return {"success": False, "error": "请先设置空穴电子分析输出根目录"}
        resolved = normalize_vmd_stages(stages) if stages else normalize_vmd_stages(
            self.cfg.get("vmd_stages", []))
        return he_bmp_scan_core(root, resolved)

    def he_bmp_convert(
        self, he_root="", stages=None, overwrite=False,
        concurrency=HE_BMP_CONCURRENCY, timeout=180,
    ):
        root = self._he_bmp_root(he_root)
        scanned = self.he_bmp_scan(root, stages)
        if not scanned.get("success"):
            return scanned
        tools = vmd_render_resolve_tools(self.cfg.get("vmd_override", ""))
        if not tools["vmd"] or not tools["tachyon"]:
            return {"success": False, "error": "未找到内置 VMD 或 Tachyon.exe"}
        result = he_bmp_render_batch_core(
            scanned, tools, overwrite=bool(overwrite),
            concurrency=concurrency, timeout=timeout,
            hole_color=str(self.cfg.get("he_hole_color", "") or ""),
            electron_color=str(self.cfg.get("he_electron_color", "") or ""),
        )
        result.update(
            he_root=root, vmd=tools["vmd"], tachyon=tools["tachyon"],
            scanned=scanned["count"], existing=scanned["existing"],
            skipped_scan=scanned.get("skipped", []),
            stage_status=scanned.get("stage_status", []),
            stages=scanned.get("stages", []),
            isoval=HE_BMP_ISOVAL, res=VMD_RENDER_RES,
            aasamples=VMD_RENDER_AASAMPLES,
        )
        self.cfg["he_bmp_overwrite"] = bool(overwrite)
        self._save_config()
        self.last_he_bmp = dict(result)
        return result

    def he_bmp_last(self):
        return {"success": True, **getattr(self, "last_he_bmp", {})}

    # ------------------------------------------------------------------
    # v1.60: electrostatic-potential (ESP) coloured density BMP
    # ------------------------------------------------------------------
    def _esp_roots(self, source_root="", output_root=""):
        src = esp_normalize_source_root(
            source_root or self.cfg.get("esp_source_root", ""))
        out = esp_normalize_output_root(
            output_root or self.cfg.get("esp_output_root", ""))
        return src, out

    def esp_config(self, source_root="", output_root=""):
        """Return remembered roots, tool availability and fixed parameters."""
        src, out = self._esp_roots(source_root, output_root)
        multiwfn = resolve_multiwfn(self.cfg.get("multiwfn_override", ""))
        tools = vmd_render_resolve_tools(self.cfg.get("vmd_override", ""))
        return {
            "success": True,
            "source_root": src, "output_root": out,
            "default_source_root": ESP_SOURCE_ROOT,
            "default_output_root": ESP_OUTPUT_ROOT,
            "multiwfn": multiwfn,
            "vmd": tools["vmd"], "tachyon": tools["tachyon"],
            "available": bool(multiwfn and tools["vmd"] and tools["tachyon"]),
            "hint": "" if (multiwfn and tools["vmd"]) else "内置 Multiwfn / VMD 缺失：请重新安装本程序",
            "isoval": ESP_ISOVAL, "cmin": ESP_CMIN, "cmax": ESP_CMAX,
            "bone_radius": ESP_BONE_RADIUS, "opacity": ESP_OPACITY,
            "res": ESP_RES, "aasamples": ESP_AASAMPLES,
            "concurrency": ESP_CONCURRENCY,
            "overwrite": bool(self.cfg.get("esp_overwrite", False)),
            # v1.63: user hex colours ("" = stock BWR endpoints).
            "pos_color": str(self.cfg.get("esp_pos_color", "") or ""),
            "neg_color": str(self.cfg.get("esp_neg_color", "") or ""),
        }

    def esp_save_config(self, source_root="", output_root="", overwrite=False):
        """Persist only the two roots and the global overwrite checkbox."""
        self.cfg["esp_source_root"] = esp_normalize_source_root(source_root)
        self.cfg["esp_output_root"] = esp_normalize_output_root(output_root)
        self.cfg["esp_overwrite"] = bool(overwrite)
        ok = self._save_config()
        return {
            "success": ok,
            "source_root": self.cfg["esp_source_root"],
            "output_root": self.cfg["esp_output_root"],
            "overwrite": self.cfg["esp_overwrite"],
            "error": None if ok else "配置保存失败",
        }

    def esp_scan(self, source_root="", output_root=""):
        src, out = self._esp_roots(source_root, output_root)
        return scan_esp_core(src, out)

    def esp_generate(
        self, source_root="", output_root="", names=None, overwrite=False,
        concurrency=ESP_CONCURRENCY, timeout=300,
    ):
        """Batch mode: scan .fch roots and render the checked molecules."""
        busy = self._any_batch_running()
        if busy:
            return {"success": False, "error": f"已有批次正在运行：{busy}；请先停止"}
        src, out = self._esp_roots(source_root, output_root)
        scanned = scan_esp_core(src, out)
        if not scanned.get("success"):
            return scanned
        multiwfn = resolve_multiwfn(self.cfg.get("multiwfn_override", ""))
        tools = vmd_render_resolve_tools(self.cfg.get("vmd_override", ""))
        if not multiwfn:
            return {"success": False, "error": "未找到内置 Multiwfn"}
        if not tools["vmd"] or not tools["tachyon"]:
            return {"success": False, "error": "未找到内置 VMD 或 Tachyon.exe"}
        result = esp_render_batch_core(
            scanned, tools, multiwfn, output_root=out, names=names,
            overwrite=bool(overwrite), concurrency=concurrency, timeout=timeout,
            pos_color=str(self.cfg.get("esp_pos_color", "") or ""),
            neg_color=str(self.cfg.get("esp_neg_color", "") or ""),
        )
        result.update(
            mode="batch", source_root=src, output_root=out,
            multiwfn=multiwfn, vmd=tools["vmd"], tachyon=tools["tachyon"],
            scanned=scanned["count"], existing=scanned["existing"],
            isoval=ESP_ISOVAL, cmin=ESP_CMIN, cmax=ESP_CMAX,
        )
        self.cfg["esp_source_root"] = src
        self.cfg["esp_output_root"] = out
        self.cfg["esp_overwrite"] = bool(overwrite)
        self._save_config()
        self.last_esp = dict(result)
        return result

    def esp_generate_one(
        self, fch_path="", output_root="", overwrite=False, timeout=300,
    ):
        """Single mode: render one chosen .fch to <output_root>/<name>/<name>.bmp."""
        busy = self._any_batch_running()
        if busy:
            return {"success": False, "error": f"已有批次正在运行：{busy}；请先停止"}
        fch_path = str(fch_path or "").strip()
        if not fch_path:
            return {"success": False, "error": "请先选择一个 .fch 文件"}
        _, out = self._esp_roots("", output_root)
        multiwfn = resolve_multiwfn(self.cfg.get("multiwfn_override", ""))
        tools = vmd_render_resolve_tools(self.cfg.get("vmd_override", ""))
        if not multiwfn:
            return {"success": False, "error": "未找到内置 Multiwfn"}
        if not tools["vmd"] or not tools["tachyon"]:
            return {"success": False, "error": "未找到内置 VMD 或 Tachyon.exe"}
        rec = esp_render_fch_core(
            fch_path, tools, multiwfn, output_root=out,
            overwrite=bool(overwrite), timeout=timeout,
            pos_color=str(self.cfg.get("esp_pos_color", "") or ""),
            neg_color=str(self.cfg.get("esp_neg_color", "") or ""),
        )
        result = {
            "success": rec.get("status") in ("done", "skipped"),
            "mode": "single", "total": 1,
            "done": 1 if rec.get("status") == "done" else 0,
            "skipped": 1 if rec.get("status") == "skipped" else 0,
            "failed": 1 if rec.get("status") == "failed" else 0,
            "results": [rec], "output_root": out,
            "multiwfn": multiwfn, "vmd": tools["vmd"], "tachyon": tools["tachyon"],
            "isoval": ESP_ISOVAL, "cmin": ESP_CMIN, "cmax": ESP_CMAX,
        }
        self.last_esp = dict(result)
        return result

    def esp_last(self):
        return {"success": True, **getattr(self, "last_esp", {})}

    def esp_open_output(self, output_root=""):
        _, out = self._esp_roots("", output_root)
        path = Path(out)
        if not path.is_dir():
            return {"success": False, "error": "输出目录尚不存在：" + out}
        try:
            if sys.platform == "win32":
                os.startfile(str(path))
            elif sys.platform == "darwin":
                import subprocess
                subprocess.Popen(["open", str(path)])
            else:
                import subprocess
                subprocess.Popen(["xdg-open", str(path)])
            return {"success": True, "path": out}
        except OSError as exc:
            return {"success": False, "error": "打开目录失败：" + str(exc)}

    def vmd_save_colors(
        self, hole_color="", electron_color="", homo_color="", lumo_color="",
        pos_color="", neg_color="",
    ):
        """v1.63: persist the six optional hex colours for the three pages.

        Values are stored verbatim after a light strip; validation happens at
        render time (invalid input silently falls back to the stock colour).
        """
        self.cfg["he_hole_color"] = str(hole_color or "").strip()
        self.cfg["he_electron_color"] = str(electron_color or "").strip()
        self.cfg["vr_homo_color"] = str(homo_color or "").strip()
        self.cfg["vr_lumo_color"] = str(lumo_color or "").strip()
        self.cfg["esp_pos_color"] = str(pos_color or "").strip()
        self.cfg["esp_neg_color"] = str(neg_color or "").strip()
        ok = self._save_config()
        return {"success": ok, "error": None if ok else "颜色设置保存失败",
                "hole_color": self.cfg["he_hole_color"],
                "electron_color": self.cfg["he_electron_color"],
                "homo_color": self.cfg["vr_homo_color"],
                "lumo_color": self.cfg["vr_lumo_color"],
                "pos_color": self.cfg["esp_pos_color"],
                "neg_color": self.cfg["esp_neg_color"]}

    # ------------------------------------------------------------------
    # v1.58: fixed three-system oxygen adsorption workflow
    # ------------------------------------------------------------------
    def adsorption_config(self, root=""):
        """Return root/path defaults, fixed systems and tool availability."""
        saved = str(self.cfg.get("adsorption_root", "") or "").strip()
        chosen = adsorption_normalize_root(root or saved)
        scan = scan_adsorption(chosen)
        converter = resolve_converter(
            self.cfg.get("orca_path", ""),
            self.cfg.get("gbw_converter_override", ""),
        )
        render = vmd_render_resolve_tools(self.cfg.get("vmd_override", ""))
        multiwfn = resolve_multiwfn(self.cfg.get("multiwfn_override", ""))
        stages = (self.cfg.get("pipeline_stages", {}) or {}).get("base", {}) or {}
        return {
            "success": True,
            "root": chosen,
            "default_root": ADSORPTION_DEFAULT_ROOT,
            "systems": list(ADSORPTION_SYSTEMS),
            "excel": str(Path(chosen) / ADSORPTION_EXCEL_NAME),
            "overwrite": bool(self.cfg.get("adsorption_overwrite", False)),
            "orca_path": self.cfg.get("orca_path", ""),
            "nprocs": int(stages.get("nprocs", 8) or 8),
            "maxcore": int(stages.get("maxcore_mb", 3000) or 3000),
            "orca_available": bool(self.cfg.get("orca_path") and
                                   os.path.isfile(self.cfg.get("orca_path", ""))),
            "converter_available": bool(converter and os.path.isfile(converter)),
            "multiwfn_available": bool(multiwfn and os.path.isfile(multiwfn)),
            "vmd_available": bool(render.get("vmd") and render.get("tachyon")),
            "scan": scan,
        }

    def adsorption_save_config(self, root="", overwrite=False):
        """Persist only the root and global overwrite checkbox."""
        self.cfg["adsorption_root"] = adsorption_normalize_root(root)
        self.cfg["adsorption_overwrite"] = bool(overwrite)
        ok = self._save_config()
        return {"success": ok, "root": self.cfg["adsorption_root"],
                "overwrite": self.cfg["adsorption_overwrite"],
                "error": None if ok else "配置保存失败"}

    def adsorption_scan(self, root=""):
        return scan_adsorption(
            root or self.cfg.get("adsorption_root", ADSORPTION_DEFAULT_ROOT)
        )

    def adsorption_start(self, root="", overwrite=False):
        busy = self._any_batch_running()
        if busy:
            return {"success": False, "error": f"已有批次正在运行：{busy}；请先停止"}
        base = adsorption_normalize_root(
            root or self.cfg.get("adsorption_root", ADSORPTION_DEFAULT_ROOT)
        )
        self.cfg["adsorption_root"] = base
        self.cfg["adsorption_overwrite"] = bool(overwrite)
        self._save_config()
        stages = (self.cfg.get("pipeline_stages", {}) or {}).get("base", {}) or {}
        return self.adsorption.start(
            root=base, overwrite=bool(overwrite),
            orca_path=self.cfg.get("orca_path", ""),
            extra_args=self.cfg.get("extra_args", ""),
            nprocs=int(stages.get("nprocs", 8) or 8),
            maxcore=int(stages.get("maxcore_mb", 3000) or 3000),
            converter_override=self.cfg.get("gbw_converter_override", ""),
            vmd_override=self.cfg.get("vmd_override", ""),
        )

    def adsorption_status(self):
        return self.adsorption.status()

    def adsorption_stop(self):
        return self.adsorption.stop()

    def adsorption_open_excel(self):
        path = str(self.adsorption.status().get("excel") or "")
        if not path or not os.path.isfile(path):
            return {"success": False, "error": "尚未生成吸附能汇总 Excel"}
        try:
            if sys.platform == "win32":
                os.startfile(path)
            elif sys.platform == "darwin":
                import subprocess
                subprocess.Popen(["open", path])
            else:
                import subprocess
                subprocess.Popen(["xdg-open", path])
            return {"success": True, "path": path}
        except Exception as exc:
            return {"success": False, "error": str(exc)}

    # ------------------------------------------------------------------
    # v1.28: throttled failure notification - first failure plus at most one
    # follow-up per batch; the completion toast carries the final total.
    def _fail_notifier(self, name="", stage="", reason=""):
        if not self.cfg.get("notifications_enabled"):
            return {"success": True, "skipped": True}
        self._fail_notify_count += 1
        if self._fail_notify_count > 2:
            return {"success": True, "throttled": True}
        try:
            from core.notifications import notify
            label = {
                "pipeline": "一键流水", "base": "优化基态", "s1": "S1优化",
                "soc": "SOC计算", "t1": "T1优化", "force": "力计算", "freq": "振动",
            }.get(stage, stage)
            suffix = "" if self._fail_notify_count == 1 else "（后续失败将在完成通知中汇总）"
            return notify(
                "ORCA 批次失败",
                f"{label or '批次'}：{name} 失败 · {str(reason)[:60]}{suffix}",
            )
        except Exception:
            return {"success": False}

    # v1.27: batch-complete desktop notification (guarded by the settings flag)
    def _on_batch_finish(self, status=None):
        if not self.cfg.get("notifications_enabled"):
            return {"success": True, "skipped": True}
        try:
            from core.notifications import batch_finish_message, notify
            return {"success": notify("ORCA 批次完成", batch_finish_message(status or {}))}
        except Exception:
            return {"success": False}

    def test_notification(self):
        """Let the user verify the Windows toast from the settings page."""
        return self._on_batch_finish(
            {"done": 12, "failed": 1, "skipped": 3}
        )

    def set_window(self, window):
        self._window = window

    def _load_config(self):
        default = {
            "orca_path": "", "extra_args": "",
            "orca_version_profile": "unknown",
            "concurrency": 1,
            "notifications_enabled": False,
            "generate_manifest": True,
            # v1.27: per-page form values survive a restart.
            "stage_params": {},
            # v1.39: GBW -> Molden page roots (orca_2mkl is derived from orca_path).
            "gbw_source_root": "", "gbw_target_root": "", "gbw_converter_override": "",
            # v1.43: one stage selection shared by both converters.
            "conv_stages": ["base", "s1", "t1"],
            # v1.44: hole/electron analysis settings (S1/T1 only).
            "he_fch_root": "", "he_source_root": "", "he_stages": ["s1", "t1"],
            "he_excited_state": DEFAULT_STATE, "he_grid": DEFAULT_GRID,
            "he_concurrency": 1, "he_overwrite": False, "he_timeout": 600,
            # v1.45: VMD visualisation settings (bundled VMD, personal-use only).
            "vmd_he_root": "", "vmd_stages": ["s1", "t1"],
            "vmd_isoval": DEFAULT_ISOVAL, "vmd_override": "",
            # v1.51: orbital cube -> BMP batch rendering (VMD + Tachyon).
            "vr_root": "", "vr_stages": ["s1", "t1"],
            "vr_isoval": VMD_RENDER_ISOVAL, "vr_res": VMD_RENDER_RES,
            "vr_aasamples": VMD_RENDER_AASAMPLES,
            "vr_rot_x": "20", "vr_rot_y": "20", "vr_scale": "1.3",
            "vr_concurrency": 2, "vr_overwrite": False, "vr_timeout": 180,
            # v1.58: fixed oxygen adsorption workflow.
            "adsorption_root": ADSORPTION_DEFAULT_ROOT,
            "adsorption_overwrite": False,
            # v1.60: electrostatic-potential BMP workflow.
            "esp_source_root": ESP_SOURCE_ROOT,
            "esp_output_root": ESP_OUTPUT_ROOT,
            "esp_overwrite": False,
            # v1.63: optional hex colours ("" = stock colours).
            "he_hole_color": "", "he_electron_color": "",
            "vr_homo_color": "", "vr_lumo_color": "",
            "esp_pos_color": "", "esp_neg_color": "",
        }
        try:
            if os.path.exists(self.config_path):
                with open(self.config_path, "r", encoding="utf-8") as f:
                    default.update(json.load(f))
        except Exception:
            pass
        self._upgrade_default_method_lines(default)
        self._migrate_vib_dir_name(default)
        return default

    # v1.77: the user renamed the real "振动计算" directory to "振动" on disk
    # and wants the app fully in sync. Migrate any SAVED path that ends with
    # the old directory name so the app doesn't look for a now-missing folder.
    # Only path tails exactly equal to "振动计算" are changed; other custom
    # paths and non-path values are untouched. In-memory only (no disk write).
    @staticmethod
    def _migrate_vib_dir_name(cfg: dict[str, Any]) -> None:
        old_tail = "振动计算"
        new_tail = "振动"

        def fix_path(value: Any) -> Any:
            if not isinstance(value, str):
                return value
            # normalise both separators, only when the final component matches
            stripped = value.rstrip("\\/")
            if not stripped:
                return value
            sep = "\\" if "\\" in stripped else "/"
            parts = stripped.split(sep)
            if parts and parts[-1] == old_tail:
                parts[-1] = new_tail
                rebuilt = sep.join(parts)
                # preserve a trailing separator if it was present
                return rebuilt + (value[len(stripped):])
            return value

        # pipeline per-stage target roots: {stage: path}
        targets = cfg.get("pipeline_targets")
        if isinstance(targets, dict):
            for stage, path in list(targets.items()):
                targets[stage] = fix_path(path)
        # stage_params: {key: {root|target_root: path}}
        params = cfg.get("stage_params")
        if isinstance(params, dict):
            for entry in params.values():
                if not isinstance(entry, dict):
                    continue
                for field in ("root", "target_root"):
                    if field in entry:
                        entry[field] = fix_path(entry[field])
        # standalone freq page root (if ever persisted at top level)
        for top in ("freq_target_root",):
            if top in cfg:
                cfg[top] = fix_path(cfg[top])

    # v1.73: REVERSED migration. The user asked to roll the six stage method
    # lines back to the ORCA 5.0.3 style (no COSX26; freq uses RIJCOSX again)
    # because ORCA 7 parallel (MPI) cannot launch on the new machine.
    # Any saved line that EXACTLY equals a v1.68-v1.72 built-in default (the
    # COSX26 / RIJK lines) is mapped back to the 5.0.3 line. User-customised
    # lines are left byte-for-byte untouched; nothing is written to disk until
    # the user explicitly saves.
    @staticmethod
    def _upgrade_default_method_lines(cfg: dict[str, Any]) -> None:
        # v1.68-v1.72 default -> v1.73 (5.0.3-style) default
        new_to_503 = {
            # five stages with COSX26
            "! wB97X-D3 def2-TZVPP def2/J def2-TZVPP/C RIJCOSX COSX26 "
            "tightSCF opt noautostart miniprint nopop": BASE_DEFAULT_METHOD_LINE,
            "! wB97X-D3 def2-TZVPP def2/J def2-TZVPP/C RIJCOSX COSX26 "
            "Opt TightSCF": S1_DEFAULT_METHOD_LINE,  # S1 and T1 share this line
            "! PBE0 def2-TZVP def2/J def2-TZVP/C RIJCOSX COSX26 "
            "tightSCF noautostart miniprint nopop": SOC_DEFAULT_METHOD_LINE,
            "! wB97X-D3 def2-TZVPP def2/J def2-TZVPP/C RIJCOSX COSX26 "
            "tightSCF EnGrad noautostart miniprint nopop": FORCE_DEFAULT_METHOD_LINE,
            # v1.69 RIJK freq default -> 5.0.3 RIJCOSX freq
            "! wB97X-D3 def2-TZVPP def2/JK RIJK "
            "tightSCF freq noautostart miniprint nopop": FREQ_DEFAULT_METHOD_LINE,
        }
        for bucket in ("stage_params", "pipeline_stages"):
            params = cfg.get(bucket)
            if not isinstance(params, dict):
                continue
            for entry in params.values():
                if not isinstance(entry, dict):
                    continue
                line = entry.get("method_line")
                if isinstance(line, str) and line.strip() in new_to_503:
                    entry["method_line"] = new_to_503[line.strip()]

    def _save_config(self):
        try:
            with open(self.config_path, "w", encoding="utf-8") as f:
                json.dump(self.cfg, f, ensure_ascii=False, indent=2)
            return True
        except Exception:
            return False

    # ------------------------------------------------------------------
    # File dialogs (native when packaged, tkinter fallback in browser mode)
    # ------------------------------------------------------------------
    def _orca_choice_result(self, path):
        """Return the selected path plus auto-detected version/hardware."""
        reset_hardware_cache()
        profile = hardware_profile(path)
        version = profile["orca"].get("version")
        if version and (not self.cfg.get("orca_version_profile") or
                        self.cfg.get("orca_version_profile") == "unknown"):
            self.cfg["orca_version_profile"] = version
        self.cfg["detected_hardware"] = {
            "version": version,
            "gpu": profile["gpu"],
            "cores": profile["cpu"]["logical_cores"],
            "ram_gb": profile["ram_gb"],
        }
        self._save_config()
        return {
            "success": True, "path": path,
            "version": version,
            "version_source": profile["orca"].get("source", ""),
            "version_from_path": profile["orca"].get("from_path", False),
            "concurrency": profile["concurrency"]["recommended"],
            "concurrency_reason": profile["concurrency"]["reason"],
            "gpu": profile["gpu"],
            "cpu": profile["cpu"],
            "ram_gb": profile["ram_gb"],
        }

    def detect_orca_profile(self, path=""):
        """Re-detect version/hardware for a manually entered ORCA path."""
        path = path or self.cfg.get("orca_path", "")
        if not path or not os.path.isfile(path):
            return {"success": False, "error": "请先选择有效的 orca.exe"}
        return self._orca_choice_result(path)

    def _dialog_log(self, level, text):
        """Log a dialog-chain event to the daily run log (never raises)."""
        run_log.append(self.log_dir, level, text, "dialog")

    def _pick_file(self, title, file_types, allow_multiple=False):
        """Pick file(s): Win32 native -> pywebview -> tkinter.

        Returns (paths, cancelled):
          paths non-empty  -> selection made
          ([], True)       -> user cancelled (silent)
          ([], None)       -> every dialog backend failed (hard failure)
        """
        native_types = [(str(a), str(b)) for a, b in (file_types or [])]
        # 1) Win32 native dialog: zero dependency, no js_api deadlock.
        try:
            p = native_dialog.open_file(
                title, file_types=native_types, allow_multiple=allow_multiple)
            if p:
                self._dialog_log("info", title + ": native dialog -> " + str(p))
                v = [p] if isinstance(p, str) else list(p)
                return v, False
            self._dialog_log("info", title + ": native dialog cancelled")
            return [], True
        except Exception as exc:
            self._dialog_log("warn", title + ": native dialog failed: " + str(exc))
        # 2) pywebview dialog (fallback for environments with working WebView2).
        if self._window is not None:
            try:
                import webview
                r = self._window.create_file_dialog(
                    webview.OPEN_DIALOG, allow_multiple=allow_multiple,
                    file_types=tuple(label + " (" + pattern + ")"
                                     for label, pattern in native_types))
                if r:
                    self._dialog_log("info", title + ": pywebview dialog -> " + repr(r))
                    return list(r), False
                self._dialog_log("info", title + ": pywebview dialog cancelled")
                return [], True
            except Exception as exc:
                self._dialog_log("warn", title + ": pywebview dialog failed: " + str(exc))
        # 3) tkinter (browser mode / dev only; not bundled in the exe).
        try:
            import tkinter as tk
            from tkinter import filedialog
            root = tk.Tk(); root.withdraw(); root.attributes("-topmost", True)
            if allow_multiple:
                paths = filedialog.askopenfilenames(title=title, filetypes=native_types)
            else:
                one = filedialog.askopenfilename(title=title, filetypes=native_types)
                paths = [one] if one else []
            root.destroy()
            if paths:
                self._dialog_log("info", title + ": tkinter dialog -> " + repr(paths))
                return list(paths), False
            self._dialog_log("info", title + ": tkinter dialog cancelled")
            return [], True
        except Exception as exc:
            self._dialog_log("warn", title + ": tkinter dialog failed: " + str(exc))
        return [], None

    def _pick_folder(self, title):
        """Pick a folder: Win32 native -> pywebview -> tkinter. Same return contract."""
        try:
            p = native_dialog.open_folder(title)
            if p:
                self._dialog_log("info", title + ": native folder dialog -> " + str(p))
                return p, False
            self._dialog_log("info", title + ": native folder dialog cancelled")
            return None, True
        except Exception as exc:
            self._dialog_log("warn", title + ": native folder dialog failed: " + str(exc))
        if self._window is not None:
            try:
                import webview
                r = self._window.create_file_dialog(webview.FOLDER_DIALOG, allow_multiple=False)
                if r:
                    picked = r[0] if isinstance(r, (list, tuple)) else r
                    self._dialog_log("info", title + ": pywebview folder dialog -> " + str(picked))
                    return picked, False
                self._dialog_log("info", title + ": pywebview folder dialog cancelled")
                return None, True
            except Exception as exc:
                self._dialog_log("warn", title + ": pywebview folder dialog failed: " + str(exc))
        try:
            import tkinter as tk
            from tkinter import filedialog
            root = tk.Tk(); root.withdraw(); root.attributes("-topmost", True)
            picked = filedialog.askdirectory(title=title)
            root.destroy()
            if picked:
                self._dialog_log("info", title + ": tkinter folder dialog -> " + str(picked))
                return picked, False
            self._dialog_log("info", title + ": tkinter folder dialog cancelled")
            return None, True
        except Exception as exc:
            self._dialog_log("warn", title + ": tkinter folder dialog failed: " + str(exc))
        return None, None

    def choose_orca(self):
        """Select orca.exe. Win32 native dialog first; always logs each tier."""
        paths, cancelled = self._pick_file(
            "选择 ORCA 程序", [("ORCA 程序", "*.exe"), ("所有文件", "*.*")])
        if paths:
            return self._orca_choice_result(paths[0])
        if cancelled is True:
            return {"success": False, "cancelled": True}
        return {"success": False,
                "error": "文件对话框无法打开，请把 orca.exe 路径手动粘贴到输入框，再点「重新识别」"}

    def choose_xyz_files(self):
        """Select one or more .xyz files for a batch import."""
        paths, cancelled = self._pick_file(
            "选择 XYZ 文件（可多选）",
            [("XYZ 坐标", "*.xyz"), ("所有文件", "*.*")],
            allow_multiple=True)
        if paths:
            return {"success": True, "paths": list(paths)}
        if cancelled is True:
            return {"success": False, "cancelled": True}
        return {"success": False,
                "error": "文件对话框无法打开，请把 XYZ 路径手动粘贴到输入框"}

    def choose_fch(self):
        """Select one .fch file for the single-molecule ESP workflow."""
        paths, cancelled = self._pick_file(
            "选择 FCH 波函数文件（单选）",
            [("FCH 波函数", "*.fch"), ("所有文件", "*.*")],
            allow_multiple=False)
        if paths:
            return {"success": True, "path": paths[0]}
        if cancelled is True:
            return {"success": False, "cancelled": True}
        return {"success": False,
                "error": "文件对话框无法打开，请把 FCH 路径手动粘贴到输入框"}

    def choose_out(self):
        """Select one ORCA .out/.log file for the spectrum analysis panel."""
        paths, cancelled = self._pick_file(
            "选择 ORCA 输出文件（.out/.log）",
            [("ORCA 输出", "*.out;*.log"), ("所有文件", "*.*")],
            allow_multiple=False)
        if paths:
            return {"success": True, "path": paths[0]}
        if cancelled is True:
            return {"success": False, "cancelled": True}
        return {"success": False,
                "error": "文件对话框无法打开，请把 .out 路径手动粘贴到输入框"}

    def choose_folder(self):
        """Select a folder as batch root."""
        path, cancelled = self._pick_folder("选择文件夹")
        if path:
            return {"success": True, "path": path}
        if cancelled is True:
            return {"success": False, "cancelled": True}
        return {"success": False,
                "error": "文件夹对话框无法打开，请把路径手动粘贴到输入框"}

    # ------------------------------------------------------------------
    # Settings
    # ------------------------------------------------------------------
    def get_settings(self):
        return {"success": True, "settings": dict(self.cfg),
                "output_dir": self.output_dir, "app_home": self.app_home,
                "log_dir": self.log_dir}

    def save_stage_params(
        self, target, root="", maxcore_mb=2000, nprocs=1, concurrency=1,
        method_line="", charge=0, multiplicity=1,
        nroots=5, iroot=1, irootmult="singlet",
        dosoc=True, tda=False, printlevel=3,
    ):
        """v1.28: persist every form value of one single-stage page."""
        if target not in ("molgen", "s1opt", "socopt", "t1opt", "forceopt", "freqopt"):
            return {"success": False, "error": "未知的页面标识"}
        params = dict(self.cfg.get("stage_params") or {})
        params[target] = {
            "root": str(root or ""),
            "maxcore_mb": int(maxcore_mb or 2000),
            "nprocs": int(nprocs or 1),
            "concurrency": max(1, min(7, int(concurrency or 1))),
            "method_line": str(method_line or ""),
            "charge": int(charge or 0),
            "multiplicity": max(1, int(multiplicity or 1)),
            "nroots": max(1, int(nroots or 5)),
            "iroot": max(1, int(iroot or 1)),
            "irootmult": str(irootmult or "singlet"),
            "dosoc": bool(dosoc),
            "tda": bool(tda),
            "printlevel": int(printlevel or 3),
        }
        self.cfg["stage_params"] = params
        return {"success": self._save_config(), "params": params[target]}

    def save_settings(self, orca_path="", extra_args="", orca_version_profile=None,
                      concurrency=None, notifications_enabled=None, generate_manifest=None):
        path_changed = orca_path != self.cfg.get("orca_path", "")
        self.cfg["orca_path"] = orca_path
        self.cfg["extra_args"] = extra_args
        detected_version = None
        detected_concurrency = None
        if path_changed and orca_path and os.path.isfile(orca_path):
            reset_hardware_cache()
            detected_version = detect_orca_version(orca_path).get("version")
            detected_concurrency = recommend_concurrency(orca_path).get("recommended")
            if detected_version and (not orca_version_profile or
                                     orca_version_profile == "unknown"):
                self.cfg["orca_version_profile"] = detected_version
            if concurrency is None:
                concurrency = detected_concurrency
        if orca_version_profile is not None and orca_version_profile != "unknown":
            self.cfg["orca_version_profile"] = orca_version_profile
        if concurrency is not None:
            self.cfg["concurrency"] = max(1, min(7, int(concurrency)))
        if notifications_enabled is not None:
            self.cfg["notifications_enabled"] = bool(notifications_enabled)
        if generate_manifest is not None:
            self.cfg["generate_manifest"] = bool(generate_manifest)
        ok = self._save_config()
        return {
            "success": ok, "error": None if ok else "配置保存失败",
            "detected_version": detected_version,
            "detected_concurrency": detected_concurrency,
            "version": self.cfg.get("orca_version_profile", "unknown"),
            "concurrency": self.cfg.get("concurrency", 1),
        }

    # ------------------------------------------------------------------
    # Data directory
    # ------------------------------------------------------------------
    def open_output_folder(self):
        try:
            if sys.platform == "win32":
                os.startfile(self.output_dir)
            elif sys.platform == "darwin":
                import subprocess
                subprocess.Popen(["open", self.output_dir])
            else:
                import subprocess
                subprocess.Popen(["xdg-open", self.output_dir])
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def open_folder_path(self, folder):
        """Open an arbitrary folder in Explorer (used by S1 output root)."""
        try:
            if not folder or not os.path.isdir(folder):
                return {"success": False, "error": "目录不存在"}
            if sys.platform == "win32":
                os.startfile(folder)
            elif sys.platform == "darwin":
                import subprocess
                subprocess.Popen(["open", folder])
            else:
                import subprocess
                subprocess.Popen(["xdg-open", folder])
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    # ------------------------------------------------------------------
    # Molecule generation (v1.4)
    # ------------------------------------------------------------------
    def molgen_status(self):
        return {
            "success": True,
            "rdkit_available": RDKIT_AVAILABLE,
            "rdkit_version": (__import__("rdkit").__version__ if RDKIT_AVAILABLE else ""),
            "message": "分子生成功能可用" if RDKIT_AVAILABLE else "RDKit 未安装：分子生成不可用",
        }

    def molgen_presets(self, version=None):
        """Version-aware functional/basis lists + current method line."""
        if version is None:
            version = self.cfg.get("orca_version_profile", "unknown")
        result = presets_for_version(self.method_presets, version)
        result["success"] = True
        result["method_line"] = self.method_presets.get("method_line", DEFAULT_METHOD_LINE)
        result["requested_version"] = version
        # v1.25: distinguish "detected 5.0.3 but no 5.x preset table" from
        # "version truly unknown", so the UI never claims a false unknown.
        result["detected_version"] = self.cfg.get("detected_hardware", {}).get("version") \
            or self.cfg.get("orca_version_profile", "")
        return result

    def molgen_save_presets(self, data):
        if not isinstance(data, dict):
            return {"success": False, "error": "数据格式错误"}
        merged = dict(self.method_presets)
        for key in ("6", "7"):
            if isinstance(data.get(key), dict):
                table = dict(merged.get(key, {}))
                table.update(data[key])
                merged[key] = table
        if isinstance(data.get("method_line"), str) and data["method_line"].strip():
            merged["method_line"] = data["method_line"]
        ok, error = save_preset_tables(self.method_preset_path, merged)
        if ok:
            self.method_presets = load_preset_tables(self.method_preset_path)
        return {"success": ok, "error": error}

    def molgen_scan(self, root_dir):
        """Scan an existing directory for .inp fingerprints (never .xyz)."""
        if not root_dir or not str(root_dir).strip():
            return {"success": False, "error": "请选择要扫描的目录"}
        try:
            items = scan_directory(root_dir, with_smiles=RDKIT_AVAILABLE)
        except OSError as e:
            return {"success": False, "error": str(e)}
        return {
            "success": True,
            "root": str(root_dir),
            "count": len(items),
            "molecules": [x.to_dict() for x in items],
            "problem_files": [x.to_dict() for x in items if x.problems],
        }

    def molgen_generate(
        self, root_dir, elements, atom_min, atom_max, ring_min, ring_max,
        count, seed=None, method_line=None, charge=0, multiplicity=1,
        maxcore_mb=2000, nprocs=1, scan_existing=True, overwrite=False,
    ):
        """Generate molecules, write .inp files, and cache the result for the UI."""
        if not RDKIT_AVAILABLE:
            return {"success": False, "error": "RDKit 未安装，无法生成分子"}
        if not root_dir or not str(root_dir).strip():
            return {"success": False, "error": "请选择输出目录"}
        elements = elements if isinstance(elements, list) else [elements]
        constraints = GenerationConstraints(
            elements=[str(e).strip() for e in elements if str(e).strip()],
            atom_min=int(atom_min), atom_max=int(atom_max),
            ring_min=int(ring_min), ring_max=int(ring_max),
            count=int(count), seed=int(seed) if seed is not None else 42,
        )
        ok, error = constraints.validate()
        if not ok:
            return {"success": False, "error": error}

        existing = []
        if scan_existing:
            try:
                existing = scan_directory(root_dir, with_smiles=True)
            except OSError:
                existing = []

        molecules, problems = generate_molecules(
            constraints, existing, charge=int(charge), multiplicity=int(multiplicity)
        )
        if not molecules:
            return {
                "success": False,
                "error": "未生成任何分子：" + ("；".join(problems[:3]) if problems else "约束过严"),
                "problems": problems,
            }

        line = (method_line or self.method_presets.get("method_line", DEFAULT_METHOD_LINE)).strip()
        if not line.startswith("!"):
            line = "! " + line
        result = write_generated_batch(
            root_dir, molecules, line, constraints,
            maxcore_mb=int(maxcore_mb), nprocs=int(nprocs), overwrite=bool(overwrite),
        )
        if not result.get("success"):
            return {"success": False, "error": result.get("error", "写入失败"), "problems": problems}

        self.last_generated = {
            "root": str(root_dir),
            "molecules": [m.to_dict() for m in molecules],
            "written": result.get("written", []),
            "skipped": result.get("skipped", []),
            "method_line": line,
            "constraints": constraints.to_dict(),
            "maxcore_mb": int(maxcore_mb),
            "nprocs": int(nprocs),
            "manifest": result.get("manifest", ""),
        }
        return {
            "success": True,
            "generated": len(molecules),
            "written": result.get("written", []),
            "skipped": result.get("skipped", []),
            "problems": problems,
            "manifest": result.get("manifest", ""),
            "root": str(root_dir),
        }

    def molgen_last(self):
        return {"success": True, **self.last_generated}

    def molgen_add_to_pipeline(self):
        """Hand the last generated molecules to the six-stage pipeline.

        The pipeline scans the generated root directly for optimisation-base
        .inp files; no intermediate batch/model is created. The caller (UI)
        fills this root into the pipeline source and lets the user confirm
        before starting — nothing is launched here.
        """
        if not self.last_generated.get("molecules"):
            return {"success": False, "error": "请先生成分子"}
        root = self.last_generated.get("root")
        if not root or not Path(root).is_dir():
            return {"success": False, "error": "生成根目录不存在"}
        return {
            "success": True, "root": str(root),
            "molecules": len(self.last_generated["molecules"]),
            "hint": "已填入一键流水基态目录，确认参数后再启动",
        }

    # ------------------------------------------------------------------
    # S1 optimisation batch (v1.5)
    # ------------------------------------------------------------------
    def s1_preview(self, source_root):
        """Preview which molecule folders have a usable .xyz geometry."""
        if not source_root or not str(source_root).strip():
            return {"success": False, "error": "请选择优化基态根目录"}
        src = Path(source_root)
        if not src.is_dir():
            return {"success": False, "error": "优化基态根目录不存在"}
        found, skipped = [], []
        for folder in sorted((p for p in src.iterdir() if p.is_dir()), key=lambda p: p.name):
            xyzs = candidate_xyz_files(folder, folder.name)
            if not xyzs:
                skipped.append({"name": folder.name, "reason": "未找到 .xyz 文件"})
                continue
            try:
                _, n_atoms = read_xyz_coordinates(xyzs[0])
                found.append({"name": folder.name, "xyz": str(xyzs[0]), "n_atoms": n_atoms})
            except (OSError, ValueError) as exc:
                skipped.append({"name": folder.name, "reason": str(exc)})
        return {
            "success": True, "root": str(src),
            "count": len(found), "molecules": found, "skipped": skipped,
        }

    def s1_generate(
        self, source_root, target_root, method_line=None, maxcore_mb=3000,
        nprocs=16, nroots=5, iroot=1, irootmult="singlet",
        charge=0, multiplicity=1,
    ):
        line = (method_line or S1_DEFAULT_METHOD_LINE).strip()
        result = generate_s1_batch(
            source_root, target_root, method_line=line,
            maxcore_mb=int(maxcore_mb), nprocs=int(nprocs),
            nroots=int(nroots), iroot=int(iroot), irootmult=str(irootmult),
            charge=int(charge), multiplicity=int(multiplicity),
        )
        if result.get("success"):
            self.last_s1 = dict(result)
        return result

    def s1_last(self):
        return {"success": True, **getattr(self, "last_s1", {
            "written": [], "skipped": [], "source_root": "", "target_root": "",
        })}

    # ------------------------------------------------------------------
    # SOC single-point batch (v1.7)
    # ------------------------------------------------------------------
    def soc_preview(self, source_root):
        """Preview which molecule folders in S1优化 have a usable .xyz."""
        if not source_root or not str(source_root).strip():
            return {"success": False, "error": "请选择 S1优化 根目录"}
        src = Path(source_root)
        if not src.is_dir():
            return {"success": False, "error": "S1优化 根目录不存在（请先运行 S1优化）"}
        found, skipped = [], []
        for folder in sorted((p for p in src.iterdir() if p.is_dir()), key=lambda p: p.name):
            xyzs = candidate_xyz_files(folder, folder.name)
            if not xyzs:
                skipped.append({"name": folder.name, "reason": "未找到 .xyz 文件"})
                continue
            try:
                _, n_atoms = read_xyz_coordinates(xyzs[0])
                found.append({"name": folder.name, "xyz": str(xyzs[0]), "n_atoms": n_atoms})
            except (OSError, ValueError) as exc:
                skipped.append({"name": folder.name, "reason": str(exc)})
        return {
            "success": True, "root": str(src),
            "count": len(found), "molecules": found, "skipped": skipped,
        }

    def soc_generate(
        self, source_root, target_root, method_line=None, maxcore_mb=3000,
        nprocs=16, nroots=5, dosoc=True, tda=False, printlevel=3,
        charge=0, multiplicity=1,
    ):
        line = (method_line or SOC_DEFAULT_METHOD_LINE).strip()
        result = generate_soc_batch(
            source_root, target_root, method_line=line,
            maxcore_mb=int(maxcore_mb), nprocs=int(nprocs),
            nroots=int(nroots), dosoc=dosoc, tda=tda,
            printlevel=int(printlevel), charge=int(charge),
            multiplicity=int(multiplicity),
        )
        if result.get("success"):
            self.last_soc = dict(result)
        return result

    def soc_last(self):
        return {"success": True, **getattr(self, "last_soc", {
            "written": [], "skipped": [], "source_root": "", "target_root": "",
        })}

    # ------------------------------------------------------------------
    # T1 optimisation batch (v1.8)
    # ------------------------------------------------------------------
    def t1_preview(self, source_root):
        """Preview which molecule folders in S1优化 have a usable .xyz."""
        if not source_root or not str(source_root).strip():
            return {"success": False, "error": "请选择 S1优化 根目录"}
        src = Path(source_root)
        if not src.is_dir():
            return {"success": False, "error": "S1优化 根目录不存在（请先运行 S1优化）"}
        found, skipped = [], []
        for folder in sorted((p for p in src.iterdir() if p.is_dir()), key=lambda p: p.name):
            xyzs = candidate_xyz_files(folder, folder.name)
            if not xyzs:
                skipped.append({"name": folder.name, "reason": "未找到 .xyz 文件"})
                continue
            try:
                _, n_atoms = read_xyz_coordinates(xyzs[0])
                found.append({"name": folder.name, "xyz": str(xyzs[0]), "n_atoms": n_atoms})
            except (OSError, ValueError) as exc:
                skipped.append({"name": folder.name, "reason": str(exc)})
        return {
            "success": True, "root": str(src),
            "count": len(found), "molecules": found, "skipped": skipped,
        }

    def t1_generate(
        self, source_root, target_root, method_line=None, maxcore_mb=3000,
        nprocs=16, nroots=5, iroot=1, irootmult="triplet",
        charge=0, multiplicity=1,
    ):
        line = (method_line or T1_DEFAULT_METHOD_LINE).strip()
        result = generate_t1_batch(
            source_root, target_root, method_line=line,
            maxcore_mb=int(maxcore_mb), nprocs=int(nprocs),
            nroots=int(nroots), iroot=int(iroot), irootmult=str(irootmult),
            charge=int(charge), multiplicity=int(multiplicity),
        )
        if result.get("success"):
            self.last_t1 = dict(result)
        return result

    def t1_last(self):
        return {"success": True, **getattr(self, "last_t1", {
            "written": [], "skipped": [], "source_root": "", "target_root": "",
        })}

    # ------------------------------------------------------------------
    # Force (EnGrad) batch (v1.9)
    # ------------------------------------------------------------------
    def force_preview(self, source_root):
        """Preview which molecule folders in 优化基态 have a usable .xyz."""
        if not source_root or not str(source_root).strip():
            return {"success": False, "error": "请选择 优化基态 根目录"}
        src = Path(source_root)
        if not src.is_dir():
            return {"success": False, "error": "优化基态 根目录不存在"}
        found, skipped = [], []
        for folder in sorted((p for p in src.iterdir() if p.is_dir()), key=lambda p: p.name):
            xyzs = candidate_xyz_files(folder, folder.name)
            if not xyzs:
                skipped.append({"name": folder.name, "reason": "未找到 .xyz 文件"})
                continue
            try:
                _, n_atoms = read_xyz_coordinates(xyzs[0])
                found.append({"name": folder.name, "xyz": str(xyzs[0]), "n_atoms": n_atoms})
            except (OSError, ValueError) as exc:
                skipped.append({"name": folder.name, "reason": str(exc)})
        return {
            "success": True, "root": str(src),
            "count": len(found), "molecules": found, "skipped": skipped,
        }

    def force_generate(
        self, source_root, target_root, method_line=None, maxcore_mb=3000,
        nprocs=8, charge=0, multiplicity=1,
    ):
        line = (method_line or FORCE_DEFAULT_METHOD_LINE).strip()
        result = generate_force_batch(
            source_root, target_root, method_line=line,
            maxcore_mb=int(maxcore_mb), nprocs=int(nprocs),
            charge=int(charge), multiplicity=int(multiplicity),
        )
        if result.get("success"):
            self.last_force = dict(result)
        return result

    def force_last(self):
        return {"success": True, **getattr(self, "last_force", {
            "written": [], "skipped": [], "source_root": "", "target_root": "",
        })}

    # ------------------------------------------------------------------
    # Frequency (vibrational) batch (v1.10)
    # ------------------------------------------------------------------
    def freq_preview(self, source_root):
        """Preview which molecule folders in 优化基态 have a usable .xyz."""
        if not source_root or not str(source_root).strip():
            return {"success": False, "error": "请选择 优化基态 根目录"}
        src = Path(source_root)
        if not src.is_dir():
            return {"success": False, "error": "优化基态 根目录不存在"}
        found, skipped = [], []
        for folder in sorted((p for p in src.iterdir() if p.is_dir()), key=lambda p: p.name):
            xyzs = candidate_xyz_files(folder, folder.name)
            if not xyzs:
                skipped.append({"name": folder.name, "reason": "未找到 .xyz 文件"})
                continue
            try:
                _, n_atoms = read_xyz_coordinates(xyzs[0])
                found.append({"name": folder.name, "xyz": str(xyzs[0]), "n_atoms": n_atoms})
            except (OSError, ValueError) as exc:
                skipped.append({"name": folder.name, "reason": str(exc)})
        return {
            "success": True, "root": str(src),
            "count": len(found), "molecules": found, "skipped": skipped,
        }

    def freq_generate(
        self, source_root, target_root, method_line=None, maxcore_mb=2000,
        nprocs=12, charge=0, multiplicity=1,
    ):
        line = (method_line or FREQ_DEFAULT_METHOD_LINE).strip()
        result = generate_freq_batch(
            source_root, target_root, method_line=line,
            maxcore_mb=int(maxcore_mb), nprocs=int(nprocs),
            charge=int(charge), multiplicity=int(multiplicity),
        )
        if result.get("success"):
            self.last_freq = dict(result)
        return result

    def freq_last(self):
        return {"success": True, **getattr(self, "last_freq", {
            "written": [], "skipped": [], "source_root": "", "target_root": "",
        })}

    # ---- v1.83: 光谱计算页（6 种，基于优化结构单点） ----
    def spectrum_generate(
        self, kind, source_root, target_root, method_line=None, block=None,
        maxcore_mb=0, nprocs=0, charge=0, multiplicity=1, orca_version="auto",
        preset_id="",
    ):
        """Generate one spectrum .inp per molecule from the ground-state .xyz tree.

        orca_version / preset_id are appended at the END of the signature so the
        existing positional callers (web/js/app bridge) keep working unchanged.
        """
        # A preset selection builds a fresh method line unless the user typed one.
        effective_method = (method_line or "").strip()
        if preset_id and not effective_method and kind in SPECTRUM_SPECS:
            effective_method = build_method_line(kind, preset_id, orca_version)
        result = generate_spectrum_batch(
            kind, source_root, target_root,
            method_line=effective_method or None, block=block or None,
            maxcore_mb=int(maxcore_mb or 0), nprocs=int(nprocs or 0),
            charge=int(charge), multiplicity=int(multiplicity),
            orca_version=(orca_version or "auto"),
        )
        if result.get("success"):
            prev = getattr(self, "last_spectrum", {}) or {}
            prev[kind] = result
            self.last_spectrum = prev
        return result

    def spectrum_last(self, kind=""):
        all_last = getattr(self, "last_spectrum", {}) or {}
        if kind:
            return {"success": True, **all_last.get(kind, {
                "written": [], "skipped": [], "source_root": "", "target_root": "",
            })}
        return {"success": True, "spectra": all_last}

    def spectrum_specs(self):
        """Return nine spectrum definitions, groups, ORCA versions and method presets."""
        return {
            "success": True,
            "kinds": SPECTRUM_ORDER,
            "specs": {k: dict(v) for k, v in SPECTRUM_SPECS.items()},
            "groups": {g: list(ks) for g, ks in SPECTRUM_GROUPS.items()},
            "group_labels": dict(GROUP_LABELS),
            "orca_versions": list(ORCA_VERSIONS),
            "presets": {k: dict(v) for k, v in METHOD_PRESETS.items()},
            "preset_order": list(METHOD_PRESET_ORDER),
        }

    def spectrum_method_line(self, kind="", preset_id="", orca_version="auto"):
        """Return the composed ! line for a preset + ORCA version (for the UI dropdown)."""
        if kind not in SPECTRUM_SPECS:
            return {"success": False, "error": f"未知谱种类: {kind}"}
        return {"success": True, "kind": kind,
                "method_line": build_method_line(kind, preset_id, orca_version)}

    def spectrum_batch_plot(self, kind="", source_root="", save_root="",
                            fwhm=20.0, shape="lorentzian", transmittance=True):
        """批量出图：扫描 source_root 下每个分子 .out，按分子名建文件夹，
        在 save_root/<分子名>/ 下写 图.png / 图.svg / 峰数据.csv / 完整解析.json。
        缺失的谱跳过不造假。PNG 用 PIL 绘制（exe 内已有），SVG 为矢量真源。
        """
        import json
        import csv
        from core.orca_parse import adapter
        from pathlib import Path

        if kind not in SPECTRUM_SPECS:
            return {"success": False, "error": f"未知谱种类: {kind}"}
        src = Path(source_root)
        dst = Path(save_root)
        if not str(source_root).strip() or not src.is_dir():
            return {"success": False, "error": "已算完的根目录不存在"}
        if not str(save_root).strip():
            return {"success": False, "error": "请选择保存根目录"}
        try:
            dst.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return {"success": False, "error": f"无法创建保存目录: {exc}"}

        label = SPECTRUM_SPECS[kind]["label"]
        written, skipped = [], []
        folders = sorted((p for p in src.iterdir() if p.is_dir()), key=lambda p: p.name)
        for folder in folders:
            name = folder.name
            out = folder / (name + ".out")
            if not out.is_file():
                cands = list(folder.glob("*.out"))
                if not cands:
                    skipped.append({"name": name, "reason": "无 .out"})
                    continue
                out = cands[0]
            doc = adapter.parse_out(out)
            if not doc.get("success"):
                skipped.append({"name": name, "reason": doc.get("error", "解析失败")})
                continue
            d = adapter.spectrum_doc(doc, kind, fwhm=float(fwhm), shape=shape,
                                     transmittance=bool(transmittance))
            if not d.get("success") or not d.get("xs"):
                skipped.append({"name": name, "reason": "该文件无 " + label + " 数据"})
                continue
            mol_dir = dst / name
            try:
                mol_dir.mkdir(parents=True, exist_ok=True)
                # CSV peaks
                with open(mol_dir / "峰数据.csv", "w", encoding="utf-8-sig", newline="") as f:
                    w = csv.writer(f)
                    w.writerow(["x", "y"])
                    for pk in d["peaks"]:
                        w.writerow([pk["x"], pk["y"]])
                # SVG (vector, Arial, four-side frame)
                svg = self._spectrum_svg(d, name)
                with open(mol_dir / (label + ".svg"), "w", encoding="utf-8") as f:
                    f.write(svg)
                # PNG via PIL
                self._spectrum_png(d, name, mol_dir / (label + ".png"))
                # full parse JSON
                with open(mol_dir / "完整解析.json", "w", encoding="utf-8") as f:
                    json.dump(doc, f, ensure_ascii=False, indent=2, default=str)
            except Exception as exc:  # noqa: BLE001
                skipped.append({"name": name, "reason": f"写文件失败: {exc}"})
                continue
            written.append({"name": name, "peaks": len(d["peaks"]),
                            "dir": str(mol_dir)})

        return {"success": True, "kind": kind, "label": label,
                "scanned": len(folders), "written": written, "skipped": skipped,
                "save_root": str(dst)}

    @staticmethod
    def _spectrum_svg(d, title):
        xs, ys = d["xs"], d["ys"]
        W, H, L, R, T, B = 900, 380, 78, 24, 30, 56
        pw, ph = W - L - R, H - T - B
        minx, maxx = min(xs), max(xs)
        miny, maxy = min(ys), max(ys)
        if maxx == minx: maxx = minx + 1
        if maxy == miny: maxy = miny + 1
        pad = (maxy - miny) * 0.08; miny -= pad; maxy += pad
        X = lambda x: L + (x - minx) / (maxx - minx) * pw
        Y = lambda y: T + ph - (y - miny) / (maxy - miny) * ph
        p = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 900 380" style="font-family:Arial,sans-serif">']
        p.append('<rect width="900" height="380" fill="#0b1220"/>')
        p.append('<rect x="%d" y="%d" width="%d" height="%d" fill="none" stroke="#64748b" stroke-width="1.2"/>' % (L, T, pw, ph))
        for gi in range(6):
            gx = L + pw * gi / 5
            p.append('<line x1="%.1f" y1="%d" x2="%.1f" y2="%d" stroke="#1e293b"/>' % (gx, T, gx, T + ph))
            p.append('<text x="%.1f" y="%d" fill="#94a3b8" font-size="12" text-anchor="middle">%.1f</text>' % (gx, T + ph + 18, minx + (maxx - minx) * gi / 5))
        for gj in range(5):
            gy = T + ph * gj / 4
            p.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="#1e293b"/>' % (L, gy, L + pw, gy))
            p.append('<text x="%d" y="%.1f" fill="#94a3b8" font-size="12" text-anchor="end">%.2f</text>' % (L - 8, gy + 4, maxy - (maxy - miny) * gj / 4))
        p.append('<text x="%d" y="%d" fill="#cbd5e1" font-size="14" text-anchor="middle">%s</text>' % (L + pw / 2, H - 12, title))
        p.append('<text x="%d" y="%d" fill="#cbd5e1" font-size="13" text-anchor="middle">%s</text>' % (L + pw / 2, H - 34, d.get("xlabel", "")))
        p.append('<text transform="translate(18,%d) rotate(-90)" fill="#cbd5e1" font-size="13" text-anchor="middle">%s</text>' % (T + ph / 2, d.get("ylabel", "")))
        path = "".join(("L" if i else "M") + "%.2f %.2f " % (X(x), Y(y)) for i, (x, y) in enumerate(zip(xs, ys)))
        p.append('<path d="%s" fill="none" stroke="#38bdf8" stroke-width="1.8"/>' % path)
        p.append('</svg>')
        return "\n".join(p)

    @staticmethod
    def _spectrum_png(d, title, path):
        from PIL import Image, ImageDraw
        xs, ys = d["xs"], d["ys"]
        W, H, L, R, T, B = 1800, 760, 156, 48, 60, 112
        pw, ph = W - L - R, H - T - B
        minx, maxx = min(xs), max(xs)
        miny, maxy = min(ys), max(ys)
        if maxx == minx: maxx = minx + 1
        if maxy == miny: maxy = miny + 1
        pad = (maxy - miny) * 0.08; miny -= pad; maxy += pad
        X = lambda x: L + (x - minx) / (maxx - minx) * pw
        Y = lambda y: T + ph - (y - miny) / (maxy - miny) * ph
        img = Image.new("RGB", (W, H), (11, 18, 32))
        dr = ImageDraw.Draw(img)
        dr.rectangle([L, T, W - R, H - B], outline=(100, 116, 139), width=2)
        for gi in range(6):
            gx = L + pw * gi / 5
            dr.line([(gx, T), (gx, H - B)], fill=(30, 41, 59), width=1)
        for gj in range(5):
            gy = T + ph * gj / 4
            dr.line([(L, gy), (W - R, gy)], fill=(30, 41, 59), width=1)
        pts = [(X(x), Y(y)) for x, y in zip(xs, ys)]
        dr.line(pts, fill=(56, 189, 248), width=3)
        img.save(path, "PNG")

    # ------------------------------------------------------------------
    # Serial run + failed-folder cleanup (v1.6)
    # ------------------------------------------------------------------
    def _cleanup_runner(self, target):
        if target not in self.cleanup_runners:
            self.cleanup_runners[target] = CleanupRunner(stage=target)
        return self.cleanup_runners[target]

    def _any_batch_running(self) -> str:
        """v1.23: global mutex across six single pages + the one-click pipeline."""
        try:
            if self.pipeline.status().get("running"):
                return "一键流水正在运行"
        except Exception:
            pass
        try:
            if self.adsorption.status().get("running"):
                return "吸附能计算正在运行"
        except Exception:
            pass
        for key, runner in self.cleanup_runners.items():
            try:
                if runner.status().get("running"):
                    return f"「{key}」单阶段批次正在运行"
            except Exception:
                continue
        return ""

    def cleanup_preview(self, target, root):
        """Count molecule folders containing a .inp (for the run confirmation)."""
        if target not in ("molgen", "s1opt", "socopt", "t1opt", "forceopt", "freqopt"):
            return {"success": False, "error": "未知的页面标识"}
        if not root or not str(root).strip():
            return {"success": False, "error": "请选择输出根目录"}
        items = CleanupRunner.find_molecule_inputs(root)
        return {"success": True, "count": len(items), "names": [n for n, _ in items[:20]]}

    def cleanup_precheck(self, target, root, resume=True):
        """v1.24 read-only precheck: classify folders (done/pending/need_inp/unusable)."""
        if target not in ("molgen", "s1opt", "socopt", "t1opt", "forceopt", "freqopt"):
            return {"success": False, "error": "未知的页面标识"}
        if not root or not str(root).strip():
            return {"success": False, "error": "请选择分子根目录"}
        stage = TARGET_STAGE.get(target, target)
        return CleanupRunner.precheck(root, stage, bool(resume))

    def cleanup_start(
        self, target, root, maxcore_mb=2000, nprocs=1, resume=True,
        method_line="", charge=0, multiplicity=1,
        create_inp=False, delete_unusable=False, concurrency=1,
        nroots=5, iroot=1, irootmult="singlet",
        dosoc=True, tda=False, printlevel=3,
    ):
        # v1.28: pywebview passes these POSITIONALLY in signature order.
        # web/js/app.js declares EVERY opts key up front in EXACTLY this order.
        if target not in ("molgen", "s1opt", "socopt", "t1opt", "forceopt", "freqopt"):
            return {"success": False, "error": "未知的页面标识"}
        busy = self._any_batch_running()
        if busy:
            return {"success": False, "error": f"已有批次正在运行：{busy}；请先停止"}
        orca_path = self.cfg.get("orca_path", "")
        extra_args = self.cfg.get("extra_args", "")
        self._fail_notify_count = 0
        return self._cleanup_runner(target).start(
            root, orca_path, extra_args, int(maxcore_mb), int(nprocs), bool(resume),
            method_line=str(method_line or ""), charge=int(charge),
            multiplicity=int(multiplicity), create_inp=bool(create_inp),
            delete_unusable=bool(delete_unusable), concurrency=int(concurrency or 1),
            nroots=int(nroots or 5), iroot=int(iroot or 1),
            irootmult=str(irootmult or "singlet"), dosoc=bool(dosoc),
            tda=bool(tda), printlevel=int(printlevel or 3),
        )

    def cleanup_status(self, target):
        if target not in ("molgen", "s1opt", "socopt", "t1opt", "forceopt", "freqopt"):
            return {"success": False, "error": "未知的页面标识"}
        return self._cleanup_runner(target).status()

    def cleanup_stop(self, target):
        if target not in ("molgen", "s1opt", "socopt", "t1opt", "forceopt", "freqopt"):
            return {"success": False, "error": "未知的页面标识"}
        return self._cleanup_runner(target).stop()

    # ------------------------------------------------------------------
    # One-click six-stage pipeline (v1.11)
    # ------------------------------------------------------------------
    def pipeline_config(self):
        """Return stage defaults, default target roots and current settings."""
        source_root = self.cfg.get("pipeline_source_root", "")
        targets = default_targets(source_root) if source_root else {}
        saved = self.cfg.get("pipeline_targets", {}) or {}
        for stage, value in saved.items():
            if stage in targets and value:
                targets[stage] = value
        return {
            "success": True,
            "source_root": source_root,
            "targets": targets,
            "stage_order": list(STAGE_ORDER),
            # v1.30: mode selected before a run; "six" is the legacy default.
            "mode": stage_mode(self.cfg.get("pipeline_mode", "six")),
            "active_stages": list(normalize_stages(self.cfg.get("pipeline_mode"))),
            "stage_labels": dict(STAGE_LABELS),
            "dir_names": dict(DEFAULT_DIR_NAMES),
            "defaults": {k: dict(v) for k, v in DEFAULT_STAGE_CONFIG.items()},
            "stages": self.cfg.get("pipeline_stages", {}) or {},
            "concurrency": int(self.cfg.get("pipeline_concurrency", 7) or 7),
            "orca_path": self.cfg.get("orca_path", ""),
        }

    def save_pipeline_mode(self, mode="six"):
        """v1.30: persist the pre-run choice ('six' or 'five') immediately."""
        active = normalize_stages(mode)
        self.cfg["pipeline_mode"] = stage_mode(active)
        self._save_config()
        return {
            "success": True, "mode": self.cfg["pipeline_mode"],
            "active_stages": list(active),
        }

    def save_pipeline_stages(self, stages=None):
        self.cfg["pipeline_stages"] = stages or {}
        self._save_config()
        return {"success": True}

    # v1.38: renamed API-layer param from `active_stages` to `mode` to match
    # the front-end key and the Flask route (both send "six"/"five"). Core
    # PipelineRunner keeps `active_stages` as its stage-list argument.
    def pipeline_preview(self, source_root="", targets=None, mode=None):
        root = source_root or self.cfg.get("pipeline_source_root", "")
        merged_targets = dict(self.cfg.get("pipeline_targets", {}) or {})
        merged_targets.update(targets or {})
        selected = mode if mode is not None else self.cfg.get("pipeline_mode")
        return self.pipeline.preview(root, merged_targets, selected)

    # ------------------------------------------------------------------
    # v1.31: final six-directory alignment check (manual, read-only preview)
    # ------------------------------------------------------------------
    def _audit_targets(self, targets=None):
        merged = dict(self.cfg.get("pipeline_targets", {}) or {})
        merged.update(targets or {})
        return merged

    def directory_audit(self, source_root="", targets=None, mode=None):
        """Preview the six-directory alignment. NEVER moves any folder."""
        root = source_root or self.cfg.get("pipeline_source_root", "")
        selected = stage_mode(
            mode if mode is not None else self.cfg.get("pipeline_mode", "six")
        )
        result = audit_directories(root, self._audit_targets(targets), selected)
        if result.get("success"):
            result["mode"] = selected
            result["mode_warning"] = (
                "当前为前五阶段模式：振动目录不参与本次检验，也不会被改动；"
                "仅对所选五个阶段做一致性对齐。"
                if selected == "five" else ""
            )
        return result

    def directory_audit_apply(
        self, source_root="", targets=None, confirm=False, token="", mode=None,
    ):
        """Execute the previewed alignment after explicit confirmation."""
        busy = self._any_batch_running()
        if busy:
            return {"success": False, "error": f"已有批次正在运行：{busy}；请先停止再执行对齐"}
        root = source_root or self.cfg.get("pipeline_source_root", "")
        selected = stage_mode(
            mode if mode is not None else self.cfg.get("pipeline_mode", "six")
        )
        return apply_alignment(
            root, self._audit_targets(targets), confirm=bool(confirm),
            token=token, log_dir=self.log_dir, mode=selected,
        )

    def pipeline_start(
        self, source_root="", targets=None, concurrency=7, stages=None,
        resume=True, mode=None,
    ):
        busy = self._any_batch_running()
        if busy:
            return {"success": False, "error": f"已有批次正在运行：{busy}；请先停止"}
        root = source_root or self.cfg.get("pipeline_source_root", "")
        merged_targets = dict(self.cfg.get("pipeline_targets", {}) or {})
        merged_targets.update(targets or {})
        merged_stages = {k: dict(v) for k, v in DEFAULT_STAGE_CONFIG.items()}
        for stage, values in (self.cfg.get("pipeline_stages", {}) or {}).items():
            if stage in merged_stages:
                merged_stages[stage].update(values or {})
        for stage, values in (stages or {}).items():
            if stage in merged_stages:
                merged_stages[stage].update(values or {})
        active = normalize_stages(
            mode if mode is not None
            else self.cfg.get("pipeline_mode", "six")
        )
        self.cfg["pipeline_source_root"] = root
        self.cfg["pipeline_targets"] = merged_targets
        self.cfg["pipeline_stages"] = merged_stages
        self.cfg["pipeline_concurrency"] = int(concurrency)
        # v1.30: remember the choice so the UI restores it on next launch.
        self.cfg["pipeline_mode"] = stage_mode(active)
        self._save_config()
        self._fail_notify_count = 0
        return self.pipeline.start(
            source_root=root,
            targets=merged_targets,
            orca_path=self.cfg.get("orca_path", ""),
            extra_args=self.cfg.get("extra_args", ""),
            concurrency=int(concurrency),
            stages=merged_stages,
            resume=bool(resume),
            active_stages=active,
        )

    def pipeline_status(self):
        return self.pipeline.status()

    def open_failure_out(self, path=""):
        """Open an .out file in the default text editor.

        v1.34: kept as the generic "open output" backend used by the results
        summary page; no longer tied to a failure-record file.
        """
        path = str(path or "")
        if not path or not os.path.isfile(path):
            return {"success": False, "error": "输出文件不存在"}
        try:
            if sys.platform == "win32":
                os.startfile(path)
            elif sys.platform == "darwin":
                import subprocess
                subprocess.Popen(["open", path])
            else:
                import subprocess
                subprocess.Popen(["xdg-open", path])
            return {"success": True}
        except Exception as exc:
            return {"success": False, "error": str(exc)}

    def results_scan(self, root="", s1_root="", t1_root="", soc_root="", global_root=""):
        """v1.32: scan ORCA results; optionally enrich with molecular features.

        All four feature roots are optional. When a root is empty that group is
        skipped; missing values stay None so the UI can show a dash.
        """
        from core.batch.result_scan import scan_results
        from core.batch.photo_features import enrich_rows
        scanned = scan_results(root)
        if not scanned.get("success"):
            return scanned
        meta = enrich_rows(scanned.get("rows") or [], s1_root, t1_root, soc_root, global_root)
        scanned.update(meta)
        return scanned

    def home_status(self):
        """v1.28: aggregate one-click pipeline + six single-stage pages."""
        pages: list[dict[str, Any]] = []
        try:
            pipe = self.pipeline.status()
            if pipe.get("running"):
                pages.append({
                    "key": "pipeline",
                    "label": "一键流水·前五阶段" if pipe.get("stage_mode") == "five"
                             else "一键流水·六阶段",
                    "done": int(pipe.get("done") or 0),
                    "total": int(pipe.get("total") or 0),
                    "failed": int(pipe.get("failed") or 0),
                })
        except Exception:
            pass
        for key in ("molgen", "s1opt", "socopt", "t1opt", "forceopt", "freqopt"):
            try:
                st = self.cleanup_runners[key].status()
                if st.get("running"):
                    pages.append({
                        "key": key,
                        "label": {
                            "molgen": "分子生成", "s1opt": "S1优化", "socopt": "SOC计算",
                            "t1opt": "T1优化", "forceopt": "力计算", "freqopt": "振动",
                        }.get(key, key),
                        "done": int(st.get("done") or 0),
                        "total": int(st.get("total") or 0),
                        "failed": int(st.get("failed") or 0),
                    })
            except Exception:
                continue
        return {"success": True, "running": bool(pages), "pages": pages}

    def system_metrics(self):
        """Real-time CPU / memory / GPU snapshot for the monitoring UI."""
        return system_metrics.sample_all()

    def pipeline_stop(self):
        return self.pipeline.stop()

    def pipeline_reset(self):
        return self.pipeline.reset()

    # ---- v1.79: 一键导出全部特征 CSV（混合新解析字段） ----
    def features_csv(self, root=""):
        """扫描根目录，对每个成功分子的 .out 做深度解析，导出分子级特征 CSV。

        原子级数据（电荷/键级）压成 max/min/mean 标量；原始列表仍在 parse_out JSON 里。
        缺失值留空，不猜测。只导出成功分子。
        """
        import csv
        import io
        from core.batch.result_scan import scan_results
        from core.orca_parse import adapter

        scanned = scan_results(root)
        if not scanned.get("success"):
            return scanned
        rows = [r for r in (scanned.get("rows") or []) if r.get("finished") == "done"]
        if not rows:
            return {"success": False, "error": "没有成功分子可导出"}

        cols = [
            "molecule", "energy_hartree", "opt_converged", "scf_converged",
            "state_count", "peak_wavelength_nm", "peak_osc",
            "charge_max", "charge_min", "charge_mean", "spin_max",
            "homo_eh", "lumo_eh", "gap_ev", "orbital_count",
            "dipole_debye", "bond_order_max",
            "n_freq", "n_uvvis", "n_ecd", "n_nmr",
            "phosphor_rate_s", "s2", "orca_version", "out_path",
        ]

        def _num(v):
            if v is None:
                return ""
            try:
                return round(float(v), 8)
            except (TypeError, ValueError):
                return str(v)

        def _charges(d):
            ch = d.get("charges") or {}
            vals = []
            for key in ("mulliken", "loewdin", "hirshfeld", "mbis"):
                for it in (ch.get(key) or []):
                    q = it.get("charge")
                    if q is not None:
                        try: vals.append(float(q))
                        except (TypeError, ValueError): pass
            if not vals:
                return "", "", ""
            return _num(max(vals)), _num(min(vals)), _num(sum(vals) / len(vals))

        out_rows = []
        for r in rows:
            d = adapter.parse_out(r.get("out_path", ""))
            row = {c: "" for c in cols}
            for c in cols:
                if c in r:
                    row[c] = r[c]
            if d.get("success"):
                cmax, cmin, cmean = _charges(d)
                row["charge_max"], row["charge_min"], row["charge_mean"] = cmax, cmin, cmean
                spins = []
                ch = d.get("charges") or {}
                for arr in (ch.get("mulliken") or [], ch.get("loewdin") or []):
                    for it in arr:
                        s = it.get("spin")
                        if s is not None:
                            try: spins.append(abs(float(s)))
                            except (TypeError, ValueError): pass
                if spins:
                    row["spin_max"] = _num(max(spins))
                orbs = d.get("orbital_energies") or []
                occ = [o for o in orbs if (o.get("occ") or 0) > 0.5]
                vir = [o for o in orbs if (o.get("occ") or 0) <= 0.5]
                if occ:
                    row["homo_eh"] = _num(occ[-1].get("energy_eh"))
                if vir:
                    row["lumo_eh"] = _num(vir[0].get("energy_eh"))
                if row["homo_eh"] != "" and row["lumo_eh"] != "":
                    row["gap_ev"] = _num((float(row["lumo_eh"]) - float(row["homo_eh"])) * 27.2114)
                row["orbital_count"] = len(orbs)
                row["dipole_debye"] = _num(d.get("dipole_debye"))
                orders = []
                bo = d.get("bond_orders") or {}
                bo_arrays = bo.values() if isinstance(bo, dict) else [bo]
                for arr in bo_arrays:
                    for it in arr or []:
                        o = it.get("order") if isinstance(it, dict) else None
                        if o is not None:
                            try: orders.append(float(o))
                            except (TypeError, ValueError): pass
                if orders:
                    row["bond_order_max"] = _num(max(orders))
                row["n_freq"] = len(d.get("frequencies") or [])
                row["n_uvvis"] = len(d.get("uvvis") or [])
                row["n_ecd"] = len(d.get("ecd") or [])
                row["n_nmr"] = len(d.get("nmr") or [])
                row["phosphor_rate_s"] = _num((d.get("phosphorescence") or {}).get("average_rate_s"))
                row["s2"] = _num((d.get("spin_contamination") or {}).get("s2"))
                row["orca_version"] = d.get("orca_version") or ""
            out_rows.append([row.get(c, "") for c in cols])

        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(cols)
        w.writerows(out_rows)
        return {"success": True, "csv": buf.getvalue(), "rows": len(out_rows),
                "note": "原子级电荷/键级已压成 max/min/mean；原始列表见 parse_out JSON"}

    # ---- ORCA 深度解析（v1.78 新增，源自 OrcaView MIT 解析层） ----
    def parse_out(self, path=""):
        """解析单个 ORCA .out/.log，返回 30+ 物理量 + 谱峰字段。失败返回 success=False。"""
        from core.orca_parse import adapter
        return adapter.parse_out(path)

    def spectrum(self, path="", kind="ir", fwhm=20.0, shape="lorentzian", transmittance=True):
        """展宽指定谱为 (xs, ys)，供前端绘图。kind ∈ ir/raman/uvvis/ecd/vcd/nmr/fluorescence/xps/xas。"""
        from core.orca_parse import adapter
        try:
            doc = adapter.parse_out(path)
            if not doc.get("success"):
                return doc
            return adapter.spectrum_doc(doc, kind, fwhm=fwhm, shape=shape,
                                        transmittance=transmittance)
        except Exception as exc:  # noqa: BLE001
            return {"success": False, "error": "%s: %s" % (type(exc).__name__, exc)}

    def spectrum_available(self, path=""):
        """列出该 .out 实际包含的谱种类。"""
        from core.orca_parse import adapter
        doc = adapter.parse_out(path)
        if not doc.get("success"):
            return doc
        return {"success": True, "spectra": adapter.available_spectra(doc)}

    # ---- v1.79: 振动动画数据（供 Three.js 球棍渲染） ----
    def vibration_modes(self, path=""):
        """列出 .out 里的振动模式，供 IR 谱峰点击联动。"""
        from core.orca_parse import adapter, vibration
        try:
            doc = adapter.parse_out(path)
            if not doc.get("success"):
                return doc
            modes = vibration.build_modes(doc)
            return {"success": True,
                    "modes": [{"index": m.index, "freq": m.freq,
                               "intensity": m.intensity, "imaginary": m.imaginary,
                               "can_animate": m.can_animate} for m in modes]}
        except Exception as exc:  # noqa: BLE001
            return {"success": False, "error": "%s: %s" % (type(exc).__name__, exc)}

    def vibration_frames(self, path="", mode_index=0, n_frames=30, amp=0.25):
        """返回某振动模式的逐帧原子坐标（球棍动画用）。amp 单位 Å。"""
        from core.orca_parse import adapter, vibration
        try:
            doc = adapter.parse_out(path)
            if not doc.get("success"):
                return doc
            frames = vibration.mode_frames(doc, int(mode_index), int(n_frames), float(amp))
            if not frames:
                return {"success": False, "error": "该模式不可动画（平动/转动/无位移向量）"}
            geometry = doc.get("geometry") or []
            elements = []
            for a in geometry:
                elements.append({"symbol": a.get("symbol"),
                                 "color": "#%02x%02x%02x" % _element_color(a.get("symbol", "X"))})
            return {"success": True, "mode": int(mode_index),
                    "symbols": frames[0]["symbols"], "elements": elements,
                    "frames": [f["coords"] for f in frames]}
        except Exception as exc:  # noqa: BLE001
            return {"success": False, "error": "%s: %s" % (type(exc).__name__, exc)}

    def get_app_info(self):
        return {"success": True, "version": "1.84 (Pro + OneClickPipeline + TunableStages + Slim + LayoutFix + PathSafe + NoConsole + TechMonitor + NavWhale + StageResume + FullOutScan + SingleStageMonitor + ExistingMoleculePrecheck + ArgOrderFix + VersionTextFix + ConcurrentStages + Notifications + StageParams + RunLogs + Concurrency7 + MethodPass + ResultsScan + FailNotify + HomeAggregate + NativeDialogFirst + StageModeFive + DirectoryAlignment + MolecularFeatures + SuccessOnlyCsv + FailureLogRemoved + ScopeSafeAudit + RealOutParsing + MuEffGapFix + NativeComFix + XyzSelection + FailureResidueCleanup + Win32LayoutFix + AppDataHome + PositionalBridgeFix + Win32PointerFix + SpecTextSync + RedundancyCleanup + GbwMoldenBatch + AutoMoldenRoot + MultiwfnBundled + BundledFirstPriority + ThreeStageBatch + HoleElectronBatch + VmdVisualisation + ChemSuiteRename + AdaptiveExcitationPrompts + SpinValidated + TruncatedExcitationRepair + NaturalTransitionOrbitals + OrbitalCubeExport + VmdBmpRendering + VmdPageRelocation + GbwFoldableBlock + ResultInlineInGbwBlock + VmdHoleFoldAndBmpTitle + HoleElectronBmpRendering + FlatFaceOnBmpView + OxygenAdsorptionWorkflow + AdsorptionRenameAndFold + ElectrostaticPotentialAnalysis + EspVisualTuning + DoubleBindFix + VmdCustomColors + SingleEspColors + EspColorScaleFix + ExitPasswordGuard + NavCalcDropdown + Orca7Cosx26 + FreqRijkHessian + Orca7VersionFix + PipelineDefaultsSync + MethodLineOnly + ORCA503Rollback + TransparentIcon + EdgeClean + LabelRename + RealDirRename + OrcaParseLayer + FeaturesCsv + AllNineSpectraTabs + SpectrumCalc + NineSpectraVersionSafe)",
                "python": sys.version.split()[0],
                "app_home": self.app_home}
