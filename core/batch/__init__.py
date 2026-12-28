"""Batch-generation building blocks.

v1.14: the early four-stage BatchRunner engine was removed. This package now
only exports the shared helpers used by the six-stage one-click pipeline, the
six static .inp generator pages, and RDKit molecule generation.
"""

from .models import Job, JobStatus, Molecule, StageSpec
from .cube_geometry import (
    atom_coordinates as cube_atom_coordinates,
    thin_axis as cube_thin_axis,
    view_rotation as cube_view_rotation,
)
from .hardware import (
    hardware_profile, detect_gpu, detect_orca_version,
    parse_orca_version_text, version_from_path, recommend_concurrency,
    total_ram_gb, reset_hardware_cache,
)
from .method_presets import (
    BUILTIN_TABLES, DEFAULT_METHOD_LINE, build_method_line,
    load_preset_tables, presets_for_version, save_preset_tables,
)
from .molecule_scan import (
    fingerprint_from_inp, is_duplicate, parse_inp_coordinates, scan_directory,
)
from .molecule_generator import (
    RDKIT_AVAILABLE, GeneratedMolecule, GenerationConstraints,
    build_inp_text, generate_molecules, hill_formula, write_generated_batch,
)
from .base_generator import (
    BASE_DEFAULT_METHOD_LINE, build_base_inp_text, generate_base_batch,
)
from .s1_generator import (
    S1_DEFAULT_METHOD_LINE, read_xyz_coordinates, build_s1_inp_text,
    generate_s1_batch,
)
from .soc_generator import (
    SOC_DEFAULT_METHOD_LINE, build_soc_inp_text, generate_soc_batch,
)
from .t1_generator import (
    T1_DEFAULT_METHOD_LINE, build_t1_inp_text, generate_t1_batch,
)
from .force_generator import (
    FORCE_DEFAULT_METHOD_LINE, build_force_inp_text, generate_force_batch,
)
from .freq_generator import (
    FREQ_DEFAULT_METHOD_LINE, build_freq_inp_text, generate_freq_batch,
)
from .cleanup_runner import (
    CleanupRunner, move_to_recycle_bin, apply_run_params,
)
from .pipeline import (
    PipelineRunner, STAGE_ORDER, FIVE_STAGE_ORDER, STAGE_LABELS,
    DEFAULT_DIR_NAMES, GEOMETRY_FROM, OPT_STAGES, DEFAULT_STAGE_CONFIG,
    default_targets, build_stage_inp, find_molecules,
    normalize_stages, stage_mode,
)
from .directory_audit import (
    resolve_stage_roots, audit_directories, apply_alignment,
)
from .photo_features import (
    PHOTO_COLS, GLOBAL_COLS, photophysics, global_descriptors, enrich_rows,
)
from .xyz_selection import candidate_xyz_files, first_xyz
from .gbw_converter import (
    MOLDEN_ARGS, MOLDEN_SUFFIX, MOLDEN_DIR_NAME, STAGE_DIRS as CONV_STAGE_DIRS,
    STAGE_LABELS as CONV_STAGE_LABELS,
    ConverterNotFound, normalize_stages as normalize_conv_stages,
    stage_roots as conv_stage_roots,
    resolve_converter, derive_molden_root, ensure_molden_root,
    scan_gbw, scan_gbw_stages, convert_one, convert_batch, default_runner,
)
from .fch_converter import (
    MultiwfnNotFound, resolve_multiwfn, bundled_multiwfn, fch_path_for, scan_molden,
    scan_molden_stages,
    convert_one as fch_convert_one, convert_batch as fch_convert_batch,
    default_runner as multiwfn_runner,
)
from .hole_electron_converter import (
    HE_DIR_NAME, HE_STAGES, HE_STAGE_LABELS, HOLE_CUB, ELECTRON_CUB,
    DEFAULT_GRID, DEFAULT_STATE,
    normalize_he_stages, derive_he_root, he_out_roots, scan_hole_electron,
    build_payload as he_build_payload,
    payload_for_out as he_payload_for_out,
    inspect_excitation as he_inspect_excitation,
    extract_multiplicity as he_extract_multiplicity,
    extract_mo_pairs as he_extract_mo_pairs,
    patch_excitation_rows as he_patch_excitation_rows,
    looks_like_eof_failure as he_looks_like_eof_failure,
    diagnostic_lines as he_diagnostic_lines,
    default_runner as he_default_runner,
    convert_one as he_convert_one, convert_batch as he_convert_batch,
)
from .nto_converter import (
    NTO_DIR_NAME, NTO_STAGES, NTO_STAGE_LABELS, NTO_SUFFIX,
    normalize_nto_stages, derive_nto_root, nto_out_roots, nto_filename,
    scan_nto, build_payload as nto_build_payload,
    payload_for_out as nto_payload_for_out,
    default_runner as nto_default_runner,
    convert_one as nto_convert_one, convert_batch as nto_convert_batch,
)
from .orbital_cube_converter import (
    parse_homo_lumo as orb_parse_homo_lumo,
    cube_names as orb_cube_names,
    build_payload as orb_build_payload,
    normalize_orbital_cube_stages,
    scan_orbital_cubes,
    default_runner as orb_default_runner,
    convert_one as orb_convert_one, convert_batch as orb_convert_batch,
)
from .vmd_visualizer import (
    VMD_DIR_NAME, VMD_STAGES, VMD_STAGE_LABELS, DEFAULT_ISOVAL,
    bundled_vmd, resolve_vmd, normalize_vmd_stages, scan_vmd_cubes,
    build_tcl_script as vmd_build_tcl_script,
    default_runner as vmd_default_runner,
    open_one as vmd_open_one, open_batch as vmd_open_batch,
)
from .vmd_renderer import (
    RENDER_DIR_NAME as VMD_RENDER_DIR_NAME,
    DEFAULT_ISOVAL as VMD_RENDER_ISOVAL,
    DEFAULT_RES as VMD_RENDER_RES,
    DEFAULT_AASAMPLES as VMD_RENDER_AASAMPLES,
    normalize_stages as vmd_render_normalize_stages,
    scan_orbital_renders as vmd_render_scan,
    build_tcl_script as vmd_render_build_tcl_script,
    tachyon_command as vmd_render_tachyon_command,
    bundled_vmd_dir as vmd_render_bundled_dir,
    resolve_render_tools as vmd_render_resolve_tools,
    default_runner as vmd_render_default_runner,
    render_one as vmd_render_one, render_batch as vmd_render_batch,
)
from .adsorption import (
    DEFAULT_ROOT as ADSORPTION_DEFAULT_ROOT,
    SYSTEMS as ADSORPTION_SYSTEMS,
    EXCEL_NAME as ADSORPTION_EXCEL_NAME,
    OPT_METHOD_LINE as ADSORPTION_OPT_METHOD,
    SP_METHOD_LINE as ADSORPTION_SP_METHOD,
    HARTREE_TO_EV as ADSORPTION_HARTREE_TO_EV,
    HARTREE_TO_KCAL as ADSORPTION_HARTREE_TO_KCAL,
    normalize_root as adsorption_normalize_root,
    system_paths as adsorption_system_paths,
    valid_out as adsorption_valid_out,
    valid_gbw as adsorption_valid_gbw,
    valid_bmp as adsorption_valid_bmp,
    parse_final_energy as adsorption_parse_energy,
    adsorption_energy,
    scan_adsorption,
    ensure_stage_inp as adsorption_ensure_stage_inp,
    write_adsorption_excel,
    build_tcl_script as adsorption_build_tcl_script,
    render_structure_bmp,
    AdsorptionRunner,
)
from .hole_electron_renderer import (
    DEFAULT_ISOVAL as HE_BMP_ISOVAL,
    DEFAULT_SCALE as HE_BMP_SCALE,
    DEFAULT_CONCURRENCY as HE_BMP_CONCURRENCY,
    build_tcl_script as he_bmp_build_tcl_script,
    scan_he_bmp as he_bmp_scan,
    default_runner as he_bmp_default_runner,
    render_one as he_bmp_render_one, render_batch as he_bmp_render_batch,
)
from .vmd_colors import (
    parse_hex_rgb as vmd_parse_hex_rgb,
    color_change_line as vmd_color_change_line,
    color_change_lines as vmd_color_change_lines,
)
from .esp_analysis import (
    ESP_DEFAULT_SOURCE_ROOT as ESP_SOURCE_ROOT,
    ESP_DEFAULT_OUTPUT_ROOT as ESP_OUTPUT_ROOT,
    ESP_ISOVAL, ESP_CMIN, ESP_CMAX, ESP_BONE_RADIUS, ESP_OPACITY,
    ESP_RES, ESP_AASAMPLES, ESP_TIMEOUT, ESP_CONCURRENCY,
    normalize_source_root as esp_normalize_source_root,
    normalize_output_root as esp_normalize_output_root,
    build_render_tcl as esp_build_render_tcl,
    scan_esp, render_fch as esp_render_fch, render_batch as esp_render_batch,
)

__all__ = [
    "Job", "JobStatus", "Molecule", "StageSpec",
    "cube_atom_coordinates", "cube_thin_axis", "cube_view_rotation",
    "hardware_profile", "detect_gpu", "detect_orca_version",
    "parse_orca_version_text", "version_from_path", "recommend_concurrency",
    "total_ram_gb", "reset_hardware_cache",
    "BUILTIN_TABLES", "DEFAULT_METHOD_LINE", "build_method_line",
    "load_preset_tables", "presets_for_version", "save_preset_tables",
    "fingerprint_from_inp", "is_duplicate", "parse_inp_coordinates", "scan_directory",
    "RDKIT_AVAILABLE", "GeneratedMolecule", "GenerationConstraints",
    "build_inp_text", "generate_molecules", "hill_formula", "write_generated_batch",
    "BASE_DEFAULT_METHOD_LINE", "build_base_inp_text", "generate_base_batch",
    "S1_DEFAULT_METHOD_LINE", "read_xyz_coordinates", "build_s1_inp_text",
    "generate_s1_batch",
    "SOC_DEFAULT_METHOD_LINE", "build_soc_inp_text", "generate_soc_batch",
    "T1_DEFAULT_METHOD_LINE", "build_t1_inp_text", "generate_t1_batch",
    "FORCE_DEFAULT_METHOD_LINE", "build_force_inp_text", "generate_force_batch",
    "FREQ_DEFAULT_METHOD_LINE", "build_freq_inp_text", "generate_freq_batch",
    "CleanupRunner", "move_to_recycle_bin", "apply_run_params",
    "PipelineRunner", "STAGE_ORDER", "FIVE_STAGE_ORDER", "STAGE_LABELS",
    "DEFAULT_DIR_NAMES", "GEOMETRY_FROM", "OPT_STAGES", "DEFAULT_STAGE_CONFIG",
    "default_targets", "build_stage_inp", "find_molecules",
    "normalize_stages", "stage_mode",
    "resolve_stage_roots", "audit_directories", "apply_alignment",
    "PHOTO_COLS", "GLOBAL_COLS", "photophysics", "global_descriptors", "enrich_rows",
    "candidate_xyz_files", "first_xyz",
    "MOLDEN_ARGS", "MOLDEN_SUFFIX", "MOLDEN_DIR_NAME",
    "CONV_STAGE_DIRS", "CONV_STAGE_LABELS", "normalize_conv_stages", "conv_stage_roots",
    "ConverterNotFound",
    "resolve_converter", "derive_molden_root", "ensure_molden_root",
    "scan_gbw", "scan_gbw_stages", "convert_one", "convert_batch", "default_runner",
    "MultiwfnNotFound", "resolve_multiwfn", "bundled_multiwfn", "fch_path_for", "scan_molden",
    "scan_molden_stages",
    "fch_convert_one", "fch_convert_batch", "multiwfn_runner",
    "HE_DIR_NAME", "HE_STAGES", "HE_STAGE_LABELS", "HOLE_CUB", "ELECTRON_CUB",
    "DEFAULT_GRID", "DEFAULT_STATE",
    "normalize_he_stages", "derive_he_root", "he_out_roots", "scan_hole_electron",
    "he_build_payload", "he_payload_for_out", "he_inspect_excitation",
    "he_extract_multiplicity", "he_extract_mo_pairs",
    "he_patch_excitation_rows", "he_looks_like_eof_failure",
    "he_diagnostic_lines",
    "he_default_runner", "he_convert_one", "he_convert_batch",
    "NTO_DIR_NAME", "NTO_STAGES", "NTO_STAGE_LABELS", "NTO_SUFFIX",
    "normalize_nto_stages", "derive_nto_root", "nto_out_roots", "nto_filename",
    "scan_nto", "nto_build_payload", "nto_payload_for_out", "nto_default_runner",
    "nto_convert_one", "nto_convert_batch",
    "orb_parse_homo_lumo", "orb_cube_names", "orb_build_payload",
    "normalize_orbital_cube_stages", "scan_orbital_cubes",
    "orb_default_runner", "orb_convert_one", "orb_convert_batch",
    "VMD_DIR_NAME", "VMD_STAGES", "VMD_STAGE_LABELS", "DEFAULT_ISOVAL",
    "bundled_vmd", "resolve_vmd", "normalize_vmd_stages", "scan_vmd_cubes",
    "vmd_build_tcl_script", "vmd_default_runner", "vmd_open_one", "vmd_open_batch",
    "VMD_RENDER_DIR_NAME", "VMD_RENDER_ISOVAL", "VMD_RENDER_RES",
    "VMD_RENDER_AASAMPLES", "vmd_render_normalize_stages", "vmd_render_scan",
    "vmd_render_build_tcl_script", "vmd_render_tachyon_command",
    "vmd_render_bundled_dir", "vmd_render_resolve_tools",
    "vmd_render_default_runner", "vmd_render_one", "vmd_render_batch",
    "HE_BMP_ISOVAL", "HE_BMP_SCALE", "HE_BMP_CONCURRENCY",
    "he_bmp_build_tcl_script", "he_bmp_scan", "he_bmp_default_runner",
    "he_bmp_render_one", "he_bmp_render_batch",
    "ADSORPTION_DEFAULT_ROOT", "ADSORPTION_SYSTEMS", "ADSORPTION_EXCEL_NAME",
    "ADSORPTION_OPT_METHOD", "ADSORPTION_SP_METHOD",
    "ADSORPTION_HARTREE_TO_EV", "ADSORPTION_HARTREE_TO_KCAL",
    "adsorption_normalize_root", "adsorption_system_paths",
    "adsorption_valid_out", "adsorption_valid_gbw", "adsorption_valid_bmp",
    "adsorption_parse_energy", "adsorption_energy", "scan_adsorption",
    "adsorption_ensure_stage_inp", "write_adsorption_excel",
    "adsorption_build_tcl_script", "render_structure_bmp", "AdsorptionRunner",
    "ESP_SOURCE_ROOT", "ESP_OUTPUT_ROOT",
    "ESP_ISOVAL", "ESP_CMIN", "ESP_CMAX", "ESP_BONE_RADIUS", "ESP_OPACITY",
    "ESP_RES", "ESP_AASAMPLES", "ESP_TIMEOUT", "ESP_CONCURRENCY",
    "esp_normalize_source_root", "esp_normalize_output_root",
    "esp_build_render_tcl", "scan_esp", "esp_render_fch", "esp_render_batch",
    "vmd_parse_hex_rgb", "vmd_color_change_line", "vmd_color_change_lines",
]
