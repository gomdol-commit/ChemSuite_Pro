"""
ORCA Runner Pro - main entry.
PyWebView desktop window (1400x900) with Flask browser fallback.
Data (config + history) lives next to the exe, resources live in the package.
"""

import sys
import os
import time
import ctypes
import threading
import multiprocessing

if getattr(sys, "frozen", False):
    RES_DIR = sys._MEIPASS
    APP_HOME = os.path.dirname(sys.executable)
else:
    RES_DIR = os.path.dirname(os.path.abspath(__file__))
    APP_HOME = RES_DIR

BASE_DIR = RES_DIR
sys.path.insert(0, BASE_DIR)

from backend.api import OrcaAppAPI
from core.runtime_data import (
    NEW_MARKER_NAME, default_data_home, legacy_appdata_home, migrate_legacy_data,
)
# v1.66: password gate on the normal close path (protects running jobs).
from core.exit_guard import install_exit_guard

# v1.37: runtime files live in %APPDATA%, never beside the exe.
# APP_HOME still points at the exe folder and is only used to find/migrate
# files written by earlier versions.
DATA_HOME = default_data_home()


def get_icon_path():
    for name in ("app-icon.ico", "app-icon.png"):
        p = os.path.join(RES_DIR, "resources", name)
        if os.path.exists(p):
            return p
    return None


def enable_dark_titlebar(title, delay=1.5):
    """Switch the Windows title bar to dark mode via DWM (matches the dark UI)."""
    if sys.platform != "win32":
        return

    def _apply():
        time.sleep(delay)
        try:
            import ctypes
            from ctypes import wintypes
            user32 = ctypes.windll.user32
            user32.FindWindowW.restype = wintypes.HWND
            user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
            hwnd = user32.FindWindowW(None, title)
            if not hwnd:
                return
            DWMWA_USE_IMMERSIVE_DARK_MODE = 20
            value = ctypes.c_int(1)
            r = ctypes.windll.dwmapi.DwmSetWindowAttribute(
                wintypes.HWND(hwnd), ctypes.c_uint(DWMWA_USE_IMMERSIVE_DARK_MODE),
                ctypes.byref(value), ctypes.sizeof(value))
            if r != 0:
                # older Windows 10 builds use attribute 19
                ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    wintypes.HWND(hwnd), ctypes.c_uint(19), ctypes.byref(value), ctypes.sizeof(value))
        except Exception:
            pass

    threading.Thread(target=_apply, daemon=True).start()


def run_selftest():
    """Headless packaging check: verify RDKit works inside the frozen exe.

    Usage: ORCA_Runner_Pro.exe --selftest [output_file]
    Writes a one-line JSON result and exits without opening any window.
    Used to validate a clean machine where no Python/RDKit is installed.
    """
    import json as _json
    out_path = sys.argv[2] if len(sys.argv) > 2 else os.path.join(DATA_HOME, "selftest.json")
    result = {"ok": False, "error": ""}
    try:
        from core.batch.molecule_generator import (
            RDKIT_AVAILABLE, GenerationConstraints, generate_molecules,
        )
        if not RDKIT_AVAILABLE:
            result["error"] = "RDKit 不可用"
        else:
            mols, problems = generate_molecules(
                GenerationConstraints(
                    elements=["C", "O"], atom_min=6, atom_max=8,
                    ring_min=1, ring_max=1, count=1, seed=1,
                )
            )
            result = {
                "ok": bool(mols),
                "rdkit": __import__("rdkit").__version__,
                "generated": len(mols),
                "smiles": mols[0].smiles if mols else "",
                "error": "; ".join(problems[:2]),
            }
    except Exception as e:
        result["error"] = repr(e)
    try:
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(_json.dumps(result, ensure_ascii=False))
    except OSError:
        pass
    return result


def main():
    if "--selftest" in sys.argv:
        result = run_selftest()
        print("SELFTEST:", result)
        return
    # One-time migration runs before the API creates config.json / logs again,
    # so the exe folder stays clean after the first v1.37 launch.
    migrate_legacy_data(APP_HOME, DATA_HOME)
    # v1.46: rename migration %APPDATA%/ORCA_Runner_Pro -> ChemSuite_Pro.
    # Runs only when the new marker is absent, so it is a no-op on fresh
    # installs and on every launch after the first successful migration.
    migrate_legacy_data(legacy_appdata_home(), DATA_HOME, marker_name=NEW_MARKER_NAME)
    api = OrcaAppAPI(DATA_HOME)
    html_path = os.path.join(RES_DIR, "web", "index.html")
    if not os.path.exists(html_path):
        print("错误: 找不到主页面", html_path)
        return

    try:
        import webview
    except ImportError:
        print("未安装 pywebview，回退浏览器模式...")
        run_browser_mode(api)
        return

    icon = get_icon_path()
    window = webview.create_window(
        title="ChemSuite Pro",
        url=html_path,
        width=1400, height=900,
        min_size=(1024, 680),
        resizable=True,
        js_api=api,
        # v1.66: replace pywebview's generic English confirm with our own
        # password gate so a casual close cannot interrupt a running job.
        confirm_close=False,
        background_color="#0D0F1A",
    )
    enable_dark_titlebar("ChemSuite Pro")
    api.set_window(window)
    install_exit_guard(window)

    if icon and sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "chemsuite.pro.1.0.0")
        except Exception:
            pass

    webview.start(debug=False, http_server=True, gui="edgechromium")


def run_browser_mode(api):
    try:
        from flask import Flask, send_from_directory, jsonify, request
    except ImportError:
        print("请安装依赖: pip install flask pywebview")
        return

    app = Flask(__name__, static_folder=None)
    web_dir = os.path.join(RES_DIR, "web")

    @app.route("/")
    def index():
        return send_from_directory(web_dir, "index.html")

    @app.route("/<path:path>")
    def static_files(path):
        return send_from_directory(web_dir, path)

    def call(name, *args, **kwargs):
        try:
            return jsonify(getattr(api, name)(*args, **kwargs))
        except Exception as e:
            return jsonify({"success": False, "error": str(e)})

    @app.route("/api/choose_orca")
    def r_choose_orca(): return call("choose_orca")

    @app.route("/api/get_settings")
    def r_get_settings(): return call("get_settings")

    @app.route("/api/save_settings", methods=["POST"])
    def r_save_settings():
        d = request.get_json() or {}
        return call("save_settings", d.get("orca_path", ""), d.get("extra_args", ""),
                    d.get("orca_version_profile"), d.get("concurrency"),
                    d.get("notifications_enabled"), d.get("generate_manifest"))

    @app.route("/api/detect_orca_profile", methods=["POST"])
    def r_detect_orca_profile():
        d = request.get_json(silent=True) or {}
        return call("detect_orca_profile", d.get("path", ""))

    @app.route("/api/open_output_folder", methods=["POST"])
    def r_open_output(): return call("open_output_folder")

    @app.route("/api/choose_xyz_files")
    def r_choose_xyz(): return call("choose_xyz_files")

    @app.route("/api/choose_fch")
    def r_choose_fch(): return call("choose_fch")

    @app.route("/api/choose_folder")
    def r_choose_folder(): return call("choose_folder")

    # ---------------- Molecule generation (v1.4) ----------------
    @app.route("/api/molgen_status")
    def r_molgen_status(): return call("molgen_status")

    @app.route("/api/molgen_presets", methods=["POST"])
    def r_molgen_presets():
        d = request.get_json(silent=True) or {}
        return call("molgen_presets", d.get("version"))

    @app.route("/api/molgen_save_presets", methods=["POST"])
    def r_molgen_save_presets():
        d = request.get_json(silent=True) or {}
        # v1.38: front-end now wraps the JSON body as {data: ...} so the
        # pywebview positional bridge matches the one-arg backend signature.
        return call("molgen_save_presets", d.get("data", d))

    @app.route("/api/molgen_scan", methods=["POST"])
    def r_molgen_scan():
        d = request.get_json(silent=True) or {}
        return call("molgen_scan", d.get("root_dir", ""))

    @app.route("/api/molgen_generate", methods=["POST"])
    def r_molgen_generate():
        d = request.get_json(silent=True) or {}
        return call(
            "molgen_generate",
            d.get("root_dir", ""), d.get("elements", ["C", "N", "O"]),
            d.get("atom_min", 5), d.get("atom_max", 20),
            d.get("ring_min", 0), d.get("ring_max", 1), d.get("count", 10),
            d.get("seed"), d.get("method_line"), d.get("charge", 0),
            d.get("multiplicity", 1), d.get("maxcore_mb", 2000),
            d.get("nprocs", 1), d.get("scan_existing", True),
            d.get("overwrite", False),
        )

    @app.route("/api/molgen_last")
    def r_molgen_last(): return call("molgen_last")

    @app.route("/api/molgen_add_to_pipeline", methods=["POST"])
    def r_molgen_add_to_pipeline(): return call("molgen_add_to_pipeline")

    # ---------------- S1 optimisation batch (v1.5) ----------------
    @app.route("/api/s1_preview", methods=["POST"])
    def r_s1_preview():
        d = request.get_json(silent=True) or {}
        return call("s1_preview", d.get("source_root", ""))

    @app.route("/api/s1_generate", methods=["POST"])
    def r_s1_generate():
        d = request.get_json(silent=True) or {}
        return call(
            "s1_generate",
            d.get("source_root", ""), d.get("target_root", ""),
            d.get("method_line"), d.get("maxcore_mb", 3000),
            d.get("nprocs", 16), d.get("nroots", 5), d.get("iroot", 1),
            d.get("irootmult", "singlet"), d.get("charge", 0),
            d.get("multiplicity", 1),
        )

    @app.route("/api/s1_last")
    def r_s1_last(): return call("s1_last")

    # ---------------- SOC single-point batch (v1.7) ----------------
    @app.route("/api/soc_preview", methods=["POST"])
    def r_soc_preview():
        d = request.get_json(silent=True) or {}
        return call("soc_preview", d.get("source_root", ""))

    @app.route("/api/soc_generate", methods=["POST"])
    def r_soc_generate():
        d = request.get_json(silent=True) or {}
        return call(
            "soc_generate",
            d.get("source_root", ""), d.get("target_root", ""),
            d.get("method_line"), d.get("maxcore_mb", 3000),
            d.get("nprocs", 16), d.get("nroots", 5),
            d.get("dosoc", True), d.get("tda", False),
            d.get("printlevel", 3), d.get("charge", 0),
            d.get("multiplicity", 1),
        )

    @app.route("/api/soc_last")
    def r_soc_last(): return call("soc_last")

    # ---------------- T1 optimisation batch (v1.8) ----------------
    @app.route("/api/t1_preview", methods=["POST"])
    def r_t1_preview():
        d = request.get_json(silent=True) or {}
        return call("t1_preview", d.get("source_root", ""))

    @app.route("/api/t1_generate", methods=["POST"])
    def r_t1_generate():
        d = request.get_json(silent=True) or {}
        return call(
            "t1_generate",
            d.get("source_root", ""), d.get("target_root", ""),
            d.get("method_line"), d.get("maxcore_mb", 3000),
            d.get("nprocs", 16), d.get("nroots", 5), d.get("iroot", 1),
            d.get("irootmult", "triplet"), d.get("charge", 0),
            d.get("multiplicity", 1),
        )

    @app.route("/api/t1_last")
    def r_t1_last(): return call("t1_last")

    # ---------------- Force (EnGrad) batch (v1.9) ----------------
    @app.route("/api/force_preview", methods=["POST"])
    def r_force_preview():
        d = request.get_json(silent=True) or {}
        return call("force_preview", d.get("source_root", ""))

    @app.route("/api/force_generate", methods=["POST"])
    def r_force_generate():
        d = request.get_json(silent=True) or {}
        return call(
            "force_generate",
            d.get("source_root", ""), d.get("target_root", ""),
            d.get("method_line"), d.get("maxcore_mb", 3000),
            d.get("nprocs", 8), d.get("charge", 0),
            d.get("multiplicity", 1),
        )

    @app.route("/api/force_last")
    def r_force_last(): return call("force_last")

    # ---------------- Frequency (vibrational) batch (v1.10) ----------------
    @app.route("/api/freq_preview", methods=["POST"])
    def r_freq_preview():
        d = request.get_json(silent=True) or {}
        return call("freq_preview", d.get("source_root", ""))

    @app.route("/api/freq_generate", methods=["POST"])
    def r_freq_generate():
        d = request.get_json(silent=True) or {}
        return call(
            "freq_generate",
            d.get("source_root", ""), d.get("target_root", ""),
            d.get("method_line"), d.get("maxcore_mb", 2000),
            d.get("nprocs", 12), d.get("charge", 0),
            d.get("multiplicity", 1),
        )

    @app.route("/api/freq_last")
    def r_freq_last(): return call("freq_last")

    @app.route("/api/open_folder_path", methods=["POST"])
    def r_open_folder_path():
        d = request.get_json(silent=True) or {}
        return call("open_folder_path", d.get("path", ""))

    # ---------------- Serial run + cleanup (v1.6) ----------------
    @app.route("/api/cleanup_preview", methods=["POST"])
    def r_cleanup_preview():
        d = request.get_json(silent=True) or {}
        return call("cleanup_preview", d.get("target", ""), d.get("root", ""))

    @app.route("/api/cleanup_precheck", methods=["POST"])
    def r_cleanup_precheck():
        d = request.get_json(silent=True) or {}
        return call(
            "cleanup_precheck", d.get("target", ""), d.get("root", ""),
            d.get("resume", True),
        )

    @app.route("/api/cleanup_start", methods=["POST"])
    def r_cleanup_start():
        d = request.get_json(silent=True) or {}
        return call(
            "cleanup_start", d.get("target", ""), d.get("root", ""),
            d.get("maxcore_mb", 2000), d.get("nprocs", 1),
            d.get("resume", True), d.get("method_line", ""),
            d.get("charge", 0), d.get("multiplicity", 1),
            d.get("create_inp", False), d.get("delete_unusable", False),
            d.get("concurrency", 1), d.get("nroots", 5), d.get("iroot", 1),
            d.get("irootmult", "singlet"), d.get("dosoc", True),
            d.get("tda", False), d.get("printlevel", 3),
        )

    @app.route("/api/cleanup_status", methods=["POST"])
    def r_cleanup_status():
        d = request.get_json(silent=True) or {}
        return call("cleanup_status", d.get("target", ""))

    @app.route("/api/cleanup_stop", methods=["POST"])
    def r_cleanup_stop():
        d = request.get_json(silent=True) or {}
        return call("cleanup_stop", d.get("target", ""))

    @app.route("/api/pipeline_config")
    def r_pipeline_config(): return call("pipeline_config")

    @app.route("/api/save_pipeline_stages", methods=["POST"])
    def r_save_pipeline_stages():
        d = request.get_json(silent=True) or {}
        return call("save_pipeline_stages", d.get("stages"))

    @app.route("/api/pipeline_preview", methods=["POST"])
    def r_pipeline_preview():
        d = request.get_json(silent=True) or {}
        return call(
            "pipeline_preview", d.get("source_root", ""), d.get("targets"),
            d.get("mode"),
        )

    @app.route("/api/pipeline_start", methods=["POST"])
    def r_pipeline_start():
        d = request.get_json(silent=True) or {}
        return call(
            "pipeline_start", d.get("source_root", ""), d.get("targets"),
            d.get("concurrency", 7), d.get("stages"), d.get("resume", True),
            d.get("mode"),
        )

    @app.route("/api/save_pipeline_mode", methods=["POST"])
    def r_save_pipeline_mode():
        d = request.get_json(silent=True) or {}
        return call("save_pipeline_mode", d.get("mode", "six"))

    @app.route("/api/directory_audit", methods=["POST"])
    def r_directory_audit():
        d = request.get_json(silent=True) or {}
        return call(
            "directory_audit", d.get("source_root", ""), d.get("targets"),
            d.get("mode"),
        )

    @app.route("/api/directory_audit_apply", methods=["POST"])
    def r_directory_audit_apply():
        d = request.get_json(silent=True) or {}
        return call(
            "directory_audit_apply", d.get("source_root", ""), d.get("targets"),
            d.get("confirm", False), d.get("token", ""), d.get("mode"),
        )

    @app.route("/api/pipeline_status")
    def r_pipeline_status(): return call("pipeline_status")

    @app.route("/api/open_failure_out", methods=["POST"])
    def r_open_failure_out():
        d = request.get_json(silent=True) or {}
        return call("open_failure_out", d.get("path", ""))

    @app.route("/api/test_notification", methods=["POST"])
    def r_test_notification(): return call("test_notification")

    @app.route("/api/save_stage_params", methods=["POST"])
    def r_save_stage_params():
        d = request.get_json(silent=True) or {}
        return call(
            "save_stage_params", d.get("target", ""), d.get("root", ""),
            d.get("maxcore_mb", 2000), d.get("nprocs", 1),
            d.get("concurrency", 1), d.get("method_line", ""),
            d.get("charge", 0), d.get("multiplicity", 1),
            d.get("nroots", 5), d.get("iroot", 1),
            d.get("irootmult", "singlet"), d.get("dosoc", True),
            d.get("tda", False), d.get("printlevel", 3),
        )

    @app.route("/api/pipeline_stop", methods=["POST"])
    def r_pipeline_stop(): return call("pipeline_stop")

    @app.route("/api/pipeline_reset", methods=["POST"])
    def r_pipeline_reset(): return call("pipeline_reset")

    @app.route("/api/results_scan", methods=["POST"])
    def r_results_scan():
        d = request.get_json(silent=True) or {}
        return call(
            "results_scan", d.get("root", ""), d.get("s1_root", ""),
            d.get("t1_root", ""), d.get("soc_root", ""), d.get("global_root", ""),
        )

    @app.route("/api/home_status")
    def r_home_status(): return call("home_status")

    @app.route("/api/system_metrics")
    def r_system_metrics(): return call("system_metrics")

    # v1.39: GBW -> Molden conversion (orca_2mkl, no Multiwfn needed)
    @app.route("/api/gbw_converter_config")
    def r_gbw_converter_config(): return call("gbw_converter_config")

    @app.route("/api/gbw_sync_target", methods=["POST"])
    def r_gbw_sync_target():
        d = request.get_json(silent=True) or {}
        return call("gbw_sync_target", d.get("source_root", ""),
                    d.get("target_root", ""))

    @app.route("/api/gbw_save_roots", methods=["POST"])
    def r_gbw_save_roots():
        d = request.get_json(silent=True) or {}
        return call("gbw_save_roots", d.get("source_root", ""),
                    d.get("target_root", ""), d.get("converter_override", ""))

    # v1.43: one stage selection shared by both converters.
    @app.route("/api/conv_save_stages", methods=["POST"])
    def r_conv_save_stages():
        d = request.get_json(silent=True) or {}
        return call("conv_save_stages", d.get("stages", None))

    @app.route("/api/gbw_scan", methods=["POST"])
    def r_gbw_scan():
        d = request.get_json(silent=True) or {}
        return call("gbw_scan", d.get("source_root", ""), d.get("target_root", ""),
                    d.get("stages", None))

    @app.route("/api/gbw_convert", methods=["POST"])
    def r_gbw_convert():
        d = request.get_json(silent=True) or {}
        return call(
            "gbw_convert", d.get("source_root", ""), d.get("target_root", ""),
            d.get("converter_override", ""), d.get("concurrency", 1),
            d.get("overwrite", False), d.get("timeout", 300),
            d.get("stages", None),
        )

    @app.route("/api/gbw_last")
    def r_gbw_last(): return call("gbw_last")

    # v1.41: Molden -> FCH conversion via bundled Multiwfn
    @app.route("/api/fch_converter_config")
    def r_fch_converter_config(): return call("fch_converter_config")

    @app.route("/api/fch_save_override", methods=["POST"])
    def r_fch_save_override():
        d = request.get_json(silent=True) or {}
        return call("fch_save_override", d.get("multiwfn_override", ""))

    @app.route("/api/fch_scan", methods=["POST"])
    def r_fch_scan():
        d = request.get_json(silent=True) or {}
        return call("fch_scan", d.get("molden_root", ""), d.get("source_root", ""),
                    d.get("stages", None))

    @app.route("/api/fch_convert", methods=["POST"])
    def r_fch_convert():
        d = request.get_json(silent=True) or {}
        return call(
            "fch_convert", d.get("molden_root", ""), d.get("source_root", ""),
            d.get("multiwfn_override", ""), d.get("concurrency", 2),
            d.get("overwrite", False), d.get("timeout", 300),
            d.get("stages", None),
        )

    @app.route("/api/fch_last")
    def r_fch_last(): return call("fch_last")

    # v1.44: hole/electron distribution analysis (bundled Multiwfn).
    @app.route("/api/he_converter_config")
    def r_he_converter_config(): return call("he_converter_config")

    @app.route("/api/he_save_config", methods=["POST"])
    def r_he_save_config():
        d = request.get_json(silent=True) or {}
        return call(
            "he_save_config", d.get("fch_root", ""), d.get("source_root", ""),
            d.get("stages", None), d.get("excited_state", 1), d.get("grid", "2"),
            d.get("concurrency", 1), d.get("overwrite", False), d.get("timeout", 600),
        )

    @app.route("/api/he_scan", methods=["POST"])
    def r_he_scan():
        d = request.get_json(silent=True) or {}
        return call("he_scan", d.get("fch_root", ""), d.get("source_root", ""),
                    d.get("stages", None))

    @app.route("/api/he_convert", methods=["POST"])
    def r_he_convert():
        d = request.get_json(silent=True) or {}
        return call(
            "he_convert", d.get("fch_root", ""), d.get("source_root", ""),
            d.get("stages", None), d.get("excited_state", 1),
            d.get("concurrency", 1), d.get("overwrite", False), d.get("timeout", 600),
        )

    @app.route("/api/he_last")
    def r_he_last(): return call("he_last")

    # v1.49: natural transition orbitals (bundled Multiwfn).
    @app.route("/api/nto_converter_config")
    def r_nto_converter_config(): return call("nto_converter_config")

    @app.route("/api/nto_save_config", methods=["POST"])
    def r_nto_save_config():
        d = request.get_json(silent=True) or {}
        return call(
            "nto_save_config", d.get("fch_root", ""), d.get("source_root", ""),
            d.get("stages", None), d.get("excited_state", 1),
            d.get("concurrency", 1), d.get("overwrite", False), d.get("timeout", 600),
        )

    @app.route("/api/nto_scan", methods=["POST"])
    def r_nto_scan():
        d = request.get_json(silent=True) or {}
        return call("nto_scan", d.get("fch_root", ""), d.get("source_root", ""),
                    d.get("stages", None))

    @app.route("/api/nto_convert", methods=["POST"])
    def r_nto_convert():
        d = request.get_json(silent=True) or {}
        return call(
            "nto_convert", d.get("fch_root", ""), d.get("source_root", ""),
            d.get("stages", None), d.get("excited_state", 1),
            d.get("concurrency", 1), d.get("overwrite", False), d.get("timeout", 600),
        )

    @app.route("/api/nto_last")
    def r_nto_last(): return call("nto_last")

    # v1.50: orbital cube export from NTO .fch (bundled Multiwfn).
    @app.route("/api/orbital_cube_config")
    def r_orbital_cube_config():
        d = request.args.to_dict()
        return call("orbital_cube_config", d.get("output_root", ""))

    @app.route("/api/orbital_cube_save_config", methods=["POST"])
    def r_orbital_cube_save_config():
        d = request.get_json(silent=True) or {}
        return call(
            "orbital_cube_save_config", d.get("output_root", ""),
            d.get("stages", None), d.get("concurrency", 1),
            d.get("overwrite", False), d.get("timeout", 600),
        )

    @app.route("/api/orbital_cube_scan", methods=["POST"])
    def r_orbital_cube_scan():
        d = request.get_json(silent=True) or {}
        return call("orbital_cube_scan", d.get("output_root", ""),
                    d.get("stages", None))

    @app.route("/api/orbital_cube_convert", methods=["POST"])
    def r_orbital_cube_convert():
        d = request.get_json(silent=True) or {}
        return call(
            "orbital_cube_convert", d.get("output_root", ""),
            d.get("stages", None), d.get("concurrency", 1),
            d.get("overwrite", False), d.get("timeout", 600),
        )

    @app.route("/api/orbital_cube_last")
    def r_orbital_cube_last(): return call("orbital_cube_last")

    # v1.45: VMD cube visualisation (bundled VMD, personal-use only).
    @app.route("/api/vmd_config")
    def r_vmd_config(): return call("vmd_config")

    @app.route("/api/vmd_save_config", methods=["POST"])
    def r_vmd_save_config():
        d = request.get_json(silent=True) or {}
        return call("vmd_save_config", d.get("he_root", ""),
                    d.get("stages", None), d.get("isoval", "0.05"))

    @app.route("/api/vmd_scan", methods=["POST"])
    def r_vmd_scan():
        d = request.get_json(silent=True) or {}
        return call("vmd_scan", d.get("he_root", ""), d.get("stages", None))

    @app.route("/api/vmd_open", methods=["POST"])
    def r_vmd_open():
        d = request.get_json(silent=True) or {}
        return call(
            "vmd_open", d.get("he_root", ""), d.get("stages", None),
            d.get("isoval", "0.05"), d.get("selection", None),
        )

    @app.route("/api/vmd_last")
    def r_vmd_last(): return call("vmd_last")

    # v1.51: orbital cube -> BMP batch rendering (bundled VMD + Tachyon).
    @app.route("/api/vmd_render_config")
    def r_vmd_render_config():
        d = request.get_json(silent=True) or {}
        return call("vmd_render_config", d.get("output_root", ""))

    @app.route("/api/vmd_render_save_config", methods=["POST"])
    def r_vmd_render_save_config():
        d = request.get_json(silent=True) or {}
        return call(
            "vmd_render_save_config", d.get("output_root", ""),
            d.get("stages", None), d.get("isoval", "0.05"),
            d.get("res", "2048 1536"), d.get("aasamples", "24"),
            d.get("rot_x", "20"), d.get("rot_y", "20"), d.get("scale", "1.3"),
            d.get("concurrency", 2), d.get("overwrite", False),
            d.get("timeout", 180),
        )

    @app.route("/api/vmd_render_scan", methods=["POST"])
    def r_vmd_render_scan():
        d = request.get_json(silent=True) or {}
        return call("vmd_render_scan", d.get("output_root", ""),
                    d.get("stages", None))

    @app.route("/api/vmd_render_convert", methods=["POST"])
    def r_vmd_render_convert():
        d = request.get_json(silent=True) or {}
        return call(
            "vmd_render_convert", d.get("output_root", ""),
            d.get("stages", None), d.get("isoval", "0.05"),
            d.get("res", "2048 1536"), d.get("aasamples", "24"),
            d.get("rot_x", "20"), d.get("rot_y", "20"), d.get("scale", "1.3"),
            d.get("concurrency", 2), d.get("overwrite", False),
            d.get("timeout", 180),
        )

    @app.route("/api/vmd_render_last")
    def r_vmd_render_last(): return call("vmd_render_last")

    # v1.56: hole/electron cube pairs -> one BMP per molecule (fixed style).
    @app.route("/api/he_bmp_config", methods=["GET", "POST"])
    def r_he_bmp_config():
        d = request.args.to_dict() or request.get_json(silent=True) or {}
        return call("he_bmp_config", d.get("he_root", ""))

    @app.route("/api/he_bmp_save_config", methods=["POST"])
    def r_he_bmp_save_config():
        d = request.get_json(silent=True) or {}
        return call("he_bmp_save_config", d.get("overwrite", False))

    @app.route("/api/he_bmp_scan", methods=["POST"])
    def r_he_bmp_scan():
        d = request.get_json(silent=True) or {}
        return call("he_bmp_scan", d.get("he_root", ""), d.get("stages", None))

    @app.route("/api/he_bmp_convert", methods=["POST"])
    def r_he_bmp_convert():
        d = request.get_json(silent=True) or {}
        return call(
            "he_bmp_convert", d.get("he_root", ""), d.get("stages", None),
            d.get("overwrite", False), d.get("concurrency", 2),
            d.get("timeout", 180),
        )

    @app.route("/api/he_bmp_last")
    def r_he_bmp_last(): return call("he_bmp_last")

    # v1.58: oxygen adsorption workflow (three fixed systems).
    @app.route("/api/adsorption_config", methods=["GET", "POST"])
    def r_adsorption_config():
        d = request.args.to_dict() or request.get_json(silent=True) or {}
        return call("adsorption_config", d.get("root", ""))

    @app.route("/api/adsorption_save_config", methods=["POST"])
    def r_adsorption_save_config():
        d = request.get_json(silent=True) or {}
        return call("adsorption_save_config", d.get("root", ""),
                    d.get("overwrite", False))

    @app.route("/api/adsorption_scan", methods=["POST"])
    def r_adsorption_scan():
        d = request.get_json(silent=True) or {}
        return call("adsorption_scan", d.get("root", ""))

    @app.route("/api/adsorption_start", methods=["POST"])
    def r_adsorption_start():
        d = request.get_json(silent=True) or {}
        return call("adsorption_start", d.get("root", ""),
                    d.get("overwrite", False))

    @app.route("/api/adsorption_status")
    def r_adsorption_status(): return call("adsorption_status")

    @app.route("/api/adsorption_stop", methods=["POST"])
    def r_adsorption_stop(): return call("adsorption_stop")

    @app.route("/api/adsorption_open_excel", methods=["POST"])
    def r_adsorption_open_excel(): return call("adsorption_open_excel")

    # v1.60: electrostatic-potential (ESP) coloured density BMP.
    @app.route("/api/esp_config", methods=["GET", "POST"])
    def r_esp_config():
        d = request.args.to_dict() or request.get_json(silent=True) or {}
        return call("esp_config", d.get("source_root", ""), d.get("output_root", ""))

    @app.route("/api/esp_save_config", methods=["POST"])
    def r_esp_save_config():
        d = request.get_json(silent=True) or {}
        return call("esp_save_config", d.get("source_root", ""),
                    d.get("output_root", ""), d.get("overwrite", False))

    @app.route("/api/esp_scan", methods=["POST"])
    def r_esp_scan():
        d = request.get_json(silent=True) or {}
        return call("esp_scan", d.get("source_root", ""), d.get("output_root", ""))

    @app.route("/api/esp_generate", methods=["POST"])
    def r_esp_generate():
        d = request.get_json(silent=True) or {}
        return call(
            "esp_generate", d.get("source_root", ""), d.get("output_root", ""),
            d.get("names", None), d.get("overwrite", False),
            d.get("concurrency", 2), d.get("timeout", 300),
        )

    @app.route("/api/esp_generate_one", methods=["POST"])
    def r_esp_generate_one():
        d = request.get_json(silent=True) or {}
        return call(
            "esp_generate_one", d.get("fch_path", ""), d.get("output_root", ""),
            d.get("overwrite", False), d.get("timeout", 300),
        )

    @app.route("/api/esp_last")
    def r_esp_last(): return call("esp_last")

    @app.route("/api/esp_open_output", methods=["GET", "POST"])
    def r_esp_open_output():
        d = request.args.to_dict() or request.get_json(silent=True) or {}
        return call("esp_open_output", d.get("output_root", ""))

    # v1.63: persist the six optional VMD hex colours.
    @app.route("/api/vmd_save_colors", methods=["POST"])
    def r_vmd_save_colors():
        d = request.get_json(silent=True) or {}
        return call(
            "vmd_save_colors", d.get("hole_color", ""),
            d.get("electron_color", ""), d.get("homo_color", ""),
            d.get("lumo_color", ""), d.get("pos_color", ""),
            d.get("neg_color", ""),
        )

    # v1.78: ORCA deep parsing (OrcaView-derived layer)
    @app.route("/api/choose_out")
    def r_choose_out(): return call("choose_out")

    @app.route("/api/parse_out", methods=["GET", "POST"])
    def r_parse_out():
        d = request.args.to_dict() or request.get_json(silent=True) or {}
        return call("parse_out", d.get("path", ""))

    @app.route("/api/spectrum", methods=["GET", "POST"])
    def r_spectrum():
        d = request.args.to_dict() or request.get_json(silent=True) or {}
        return call("spectrum", d.get("path", ""), d.get("kind", "ir"),
                    float(d.get("fwhm", 20.0)), d.get("shape", "lorentzian"),
                    str(d.get("transmittance", "true")).lower() in ("1", "true", "yes"))

    @app.route("/api/spectrum_available", methods=["GET", "POST"])
    def r_spectrum_available():
        d = request.args.to_dict() or request.get_json(silent=True) or {}
        return call("spectrum_available", d.get("path", ""))

    # v1.83: spectrum calculation page (6 spectra)
    @app.route("/api/spectrum_specs")
    def r_spectrum_specs(): return call("spectrum_specs")

    @app.route("/api/spectrum_method_line", methods=["GET", "POST"])
    def r_spectrum_method_line():
        d = request.args.to_dict() or request.get_json(silent=True) or {}
        return call("spectrum_method_line", d.get("kind", ""),
                    d.get("preset_id", ""), d.get("orca_version", "auto"))

    @app.route("/api/spectrum_generate", methods=["GET", "POST"])
    def r_spectrum_generate():
        d = request.args.to_dict() or request.get_json(silent=True) or {}
        return call("spectrum_generate", d.get("kind", ""), d.get("source_root", ""),
                    d.get("target_root", ""), d.get("method_line", ""), d.get("block", ""),
                    int(d.get("maxcore_mb", 0)), int(d.get("nprocs", 0)),
                    int(d.get("charge", 0)), int(d.get("multiplicity", 1)),
                    d.get("orca_version", "auto"), d.get("preset_id", ""))

    @app.route("/api/spectrum_batch_plot", methods=["GET", "POST"])
    def r_spectrum_batch_plot():
        d = request.args.to_dict() or request.get_json(silent=True) or {}
        return call("spectrum_batch_plot", d.get("kind", ""), d.get("source_root", ""),
                    d.get("save_root", ""), float(d.get("fwhm", 20.0)),
                    d.get("shape", "lorentzian"),
                    str(d.get("transmittance", "true")).lower() in ("1", "true", "yes"))

    @app.route("/api/spectrum_last", methods=["GET", "POST"])
    def r_spectrum_last():
        d = request.args.to_dict() or request.get_json(silent=True) or {}
        return call("spectrum_last", d.get("kind", ""))

    @app.route("/api/features_csv", methods=["GET", "POST"])
    def r_features_csv():
        d = request.args.to_dict() or request.get_json(silent=True) or {}
        return call("features_csv", d.get("root", ""))

    @app.route("/api/vibration_modes", methods=["GET", "POST"])
    def r_vibration_modes():
        d = request.args.to_dict() or request.get_json(silent=True) or {}
        return call("vibration_modes", d.get("path", ""))

    @app.route("/api/vibration_frames", methods=["GET", "POST"])
    def r_vibration_frames():
        d = request.args.to_dict() or request.get_json(silent=True) or {}
        return call("vibration_frames", d.get("path", ""), int(d.get("mode_index", 0)),
                    int(d.get("n_frames", 30)), float(d.get("amp", 0.25)))

    @app.route("/api/get_app_info")
    def r_info(): return call("get_app_info")

    print("=" * 56)
    print("ChemSuite Pro (浏览器回退模式)")
    print("请在浏览器打开: http://127.0.0.1:5000")
    print("=" * 56)
    app.run(host="127.0.0.1", port=5000, debug=False)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
