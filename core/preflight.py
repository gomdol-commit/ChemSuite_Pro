"""
Lightweight ORCA input preflight, inspired by ORCA-Nova's preflight.go.
Catches the mistakes that waste hours of compute time before a job starts.

Checks (no third-party deps):
- charge / multiplicity parity against electron count from * xyzfile
- nprocs x %maxcore memory estimate
- known incompatible method combos (M06-2X + D4, TD-DFT root opt + native meta-GGA)
- duplicate functional definitions
- unsafe input filenames (spaces/quotes break ORCA 6.1)
- input encoding (UTF-16 / BOM makes ORCA stop at line 1)

Returns {'ok': bool, 'errors': [...], 'warnings': [...], 'info': {...}}.
"""

import re
from pathlib import Path

ELEMENTS = ("H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni "
            "Cu Zn Ga Ge As Se Br Kr Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe "
            "Cs Ba La Ce Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu Hf Ta W Re Os Ir Pt Au Hg "
            "Tl Pb Bi Po At Rn Fr Ra Ac Th Pa U Np Pu Am Cm Bk Cf Es Fm Md No Lr").split()
Z = {s: i + 1 for i, s in enumerate(ELEMENTS)}

COORD_RE = re.compile(r"^\s*\*\s*(xyz|xyzfile)\s+([+-]?\d+)\s+(\d+)\s*(\S+)?", re.I | re.M)
NPROCS_RE = re.compile(r"\bnprocs\s+(\d+)", re.I)
MAXCORE_RE = re.compile(r"%maxcore\s+(\d+)", re.I)
COMMENT_RE = re.compile(r"#[^\r\n]*")

TD_GRAD_OPT = ("opt", "tightopt", "looseopt", "normalopt", "verytightopt", "optts",
               "engrad", "numgrad")
META_GGA = ("m062x", "m06-2x", "tpssh", "m06", "m06l", "tpss", "r2scan", "r2scan-3c",
            "scan", "pw6b95")
FUNCTIONALS = ("b3lyp", "pbe0", "wb2plyp", "m062x", "m06-2x", "tpssh", "r2scan",
               "bp86", "pbe", "hf")


def _strip_comments(text):
    return COMMENT_RE.sub("", text)


def _read_input(path):
    """Return (text, encoding_warning) - tolerate UTF-8/BOM, flag UTF-16."""
    raw = Path(path).read_bytes()
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return None, "输入文件是 UTF-16 编码，ORCA 会在第一行停止；请另存为 UTF-8/ASCII"
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig", errors="replace"), "输入文件带 UTF-8 BOM，建议去掉"
    return raw.decode("utf-8", errors="replace"), None


def _electron_count(xyz_path, inp_dir):
    """Count electrons from an XYZ file. Returns (atoms, electrons) or (None, None)."""
    p = Path(xyz_path.strip().strip('"\''))
    if not p.is_absolute():
        p = Path(inp_dir) / p
    if not p.is_file():
        return None, None
    try:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        n = int(lines[0].strip())
        electrons = 0
        for line in lines[2:2 + n]:
            parts = line.split()
            if parts and parts[0].capitalize() in Z:
                electrons += Z[parts[0].capitalize()]
        return n, electrons
    except Exception:
        return None, None


def preflight(inp_path):
    inp_path = Path(inp_path).resolve()
    result = {"ok": True, "errors": [], "warnings": [], "info": {}}
    errors, warnings = result["errors"], result["warnings"]

    if not inp_path.is_file():
        errors.append("输入文件不存在")
        result["ok"] = False
        return result

    # ORCA 6.1 cannot run inputs whose filename has spaces or quotes
    name = inp_path.name
    if any(ch in name for ch in (' ', '"', "'")):
        errors.append(f"输入文件名含空格或引号：{name}（ORCA 6.1 无法运行）")
        result["ok"] = False

    text, enc_warn = _read_input(inp_path)
    if enc_warn:
        warnings.append(enc_warn)
    if text is None:
        errors.append("无法解析输入文件编码")
        result["ok"] = False
        return result

    code = _strip_comments(text)
    lower = code.lower()
    words = set(re.findall(r"[a-z0-9][a-z0-9\-]*", lower))

    # charge / multiplicity / electron parity
    m = COORD_RE.search(code)
    if m:
        charge, mult = int(m.group(2)), int(m.group(3))
        xyz_name = m.group(4)
        result["info"].update({"charge": charge, "multiplicity": mult})
        if mult < 1:
            errors.append(f"自旋多重度必须 >= 1，当前为 {mult}")
            result["ok"] = False
        if xyz_name and xyz_name.lower().endswith(".xyz"):
            atoms, electrons = _electron_count(xyz_name, inp_path.parent)
            if electrons:
                net = electrons - charge
                result["info"].update({"atoms": atoms, "electrons": net})
                if net <= 0:
                    errors.append(f"扣除电荷后电子数 <= 0（{electrons} - {charge}）")
                    result["ok"] = False
                elif net % 2 != (mult - 1) % 2:
                    errors.append(
                        f"电子数奇偶与自旋多重度不符：电子 {net} 个，Multiplicity {mult}。"
                        "闭壳层应为 1，三重态应为 3。")
                    result["ok"] = False
                elif mult > net + 1:
                    errors.append(f"Multiplicity {mult} 超过电子数允许的上限 {net + 1}")
                    result["ok"] = False
    else:
        warnings.append("未找到 * xyz / * xyzfile 行，未做电荷与自旋校验")

    # memory estimate
    nprocs = NPROCS_RE.search(code)
    maxcore = MAXCORE_RE.search(code)
    if nprocs and maxcore:
        p, mc = int(nprocs.group(1)), int(maxcore.group(1))
        result["info"].update({"nprocs": p, "maxcore_mb": mc})
        if p < 1 or mc < 1:
            errors.append("nprocs 与 %maxcore 必须为正数")
            result["ok"] = False
        elif p * mc > 60 * 1024:
            warnings.append(f"nprocs × %maxcore ≈ {p * mc / 1024:.1f} GB，请确认内存足够")

    # known incompatible combos
    if ("m062x" in words or "m06-2x" in words) and "d4" in words:
        errors.append("M06-2X + D4 在 ORCA 6 中不受支持；请改用 None 或 D3ZERO 色散")
        result["ok"] = False

    has_td = bool(re.search(r"^\s*%tddft\b", code, re.I | re.M))
    if has_td and any(w in words for w in TD_GRAD_OPT):
        bad = [w for w in META_GGA if w in words]
        if bad:
            errors.append(
                f"TD-DFT 几何优化 + 原生 meta-GGA 梯度不兼容：{', '.join(bad)}。"
                "请改用 LibXC %method、B3LYP 或 wB2PLYP")
            result["ok"] = False

    # duplicate functionals on the ! line
    bang_lines = [ln for ln in code.splitlines() if ln.lstrip().startswith("!")]
    if bang_lines:
        bang_words = set(re.findall(r"[a-z0-9][a-z0-9\-]*", bang_lines[0].lower()))
        functionals = [f for f in FUNCTIONALS if f in bang_words]
        if len(functionals) > 1:
            errors.append(f"! 行出现多个泛函：{', '.join(functionals)}；请只保留一个")
            result["ok"] = False

    if not re.search(r"^\s*!(?!\s*$)", code, re.I | re.M):
        warnings.append("未找到 ! 方法行，请确认输入文件完整")

    return result
