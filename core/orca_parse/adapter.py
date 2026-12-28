# -*- coding: utf-8 -*-
"""orca_parse.adapter —— 对外统一入口（供 backend/api.py 调用）。

只暴露两个稳定接口：
  parse_out(path) -> dict      完整解析一个 ORCA .out/.log
  spectrum(doc, kind, fwhm, shape, transmittance) -> {xs, ys, peaks}

解析层源自 OrcaView (MIT)，已适配为自包含；缺失数据一律返回 None/空，不猜测。
"""
from __future__ import annotations

from pathlib import Path

from .parsing.orca_out import parse_orca_out

# 九种谱 -> doc 内的字段名
SPECTRA = {
    "ir":            ("frequencies", "intensity"),
    "raman":         ("raman", "intensity"),
    "uvvis":         ("uvvis", "fosc"),
    "ecd":           ("ecd", "rot"),
    "vcd":           ("vcd", "rot_strength"),
    "nmr":           ("nmr", "shift"),
    "fluorescence":  ("fluorescence", "intensity"),
    "xps":           ("xps", "intensity"),
    "xas":           ("xas", "fosc"),
}


def parse_out(path: str | Path) -> dict:
    """解析 ORCA 输出文件，返回 schema dict。失败返回 {'success': False, 'error': ...}。"""
    path = str(path)
    if not path or not Path(path).is_file():
        return {"success": False, "error": "文件不存在: %s" % path}
    try:
        doc = parse_orca_out(path)
        doc = dict(doc or {})
        doc["success"] = True
        return doc
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "error": "%s: %s" % (type(exc).__name__, exc)}


def _peaks_from_uvvis(items):
    out = []
    for it in items or []:
        wl = it.get("wavelength_nm")
        f = it.get("fosc")
        if wl is not None and f is not None:
            out.append((float(wl), float(f)))
    return out


def spectrum_peaks(doc: dict, kind: str) -> list[tuple[float, float]]:
    """从解析结果提取 (x, 强度) 峰列表，供前端展宽/绘图。"""
    kind = (kind or "").lower()
    peaks = []
    if kind == "ir":
        for f in doc.get("frequencies") or []:
            if f.get("kind") in ("translation", "rotation"):
                continue
            w, i = f.get("freq"), f.get("intensity")
            if w is not None and i is not None:
                peaks.append((float(w), float(i)))
    elif kind == "uvvis":
        peaks = _peaks_from_uvvis(doc.get("uvvis"))
        if not peaks:
            peaks = _peaks_from_uvvis(doc.get("uvvis_soc"))
    elif kind in ("ecd", "vcd"):
        for it in doc.get(kind) or []:
            x = it.get("wavelength_nm") or it.get("freq")
            y = it.get("rot") or it.get("rot_strength")
            if x is not None and y is not None:
                peaks.append((float(x), float(y)))
    elif kind == "raman":
        for it in doc.get("raman") or []:
            x = it.get("freq") or it.get("shift")
            y = it.get("intensity")
            if x is not None and y is not None:
                peaks.append((float(x), float(y)))
    elif kind == "nmr":
        for it in doc.get("nmr") or []:
            x, y = it.get("shift"), it.get("intensity", 1.0)
            if x is not None:
                peaks.append((float(x), float(y)))
    elif kind in ("fluorescence", "xps", "xas"):
        for it in doc.get(kind) or []:
            x = it.get("wavelength_nm") or it.get("energy_ev") or it.get("binding_ev")
            y = it.get("intensity") or it.get("fosc")
            if x is not None and y is not None:
                peaks.append((float(x), float(y)))
    return peaks


def spectrum_doc(doc: dict, kind: str, fwhm: float = 20.0, shape: str = "lorentzian",
                 transmittance: bool = False) -> dict:
    """计算展宽后的 (xs, ys) 与原始峰；需要 numpy（exe 内已有）。"""
    try:
        from .spectrum import broaden, autoscale, to_transmittance
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "error": "numpy 不可用: %s" % exc}
    peaks = spectrum_peaks(doc, kind)
    if not peaks:
        return {"success": True, "kind": kind, "peaks": [], "xs": [], "ys": [],
                "note": "该输出未包含此类谱数据"}
    xmin, xmax = autoscale(peaks, fwhm=fwhm)
    xs, ys = broaden(peaks, xmin, xmax, n=2000, fwhm=fwhm, shape=shape)
    if kind == "ir" and transmittance:
        ys = to_transmittance(ys)
    return {
        "success": True,
        "kind": kind,
        "peaks": [{"x": p[0], "y": p[1]} for p in peaks],
        "xs": [round(float(x), 6) for x in xs],
        "ys": [round(float(y), 6) for y in ys],
        "xmin": xmin, "xmax": xmax,
        "xlabel": {"ir": "Wavenumber (cm-1)", "raman": "Raman shift (cm-1)",
                   "uvvis": "Wavelength (nm)", "ecd": "Wavelength (nm)",
                   "vcd": "Wavenumber (cm-1)", "nmr": "Chemical shift (ppm)",
                   "fluorescence": "Wavelength (nm)", "xps": "Binding energy (eV)",
                   "xas": "Energy (eV)"}.get(kind, "x"),
        "ylabel": "Transmittance (%)" if (kind == "ir" and transmittance) else "Intensity",
    }


def available_spectra(doc: dict) -> list[str]:
    """列出该输出里实际有数据的谱种类。"""
    return [k for k in SPECTRA if spectrum_peaks(doc, k)]
