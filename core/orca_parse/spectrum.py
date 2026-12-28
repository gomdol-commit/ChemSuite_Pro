# -*- coding: utf-8 -*-
"""spectrum —— 线状谱展宽（源自 spectrum_viewer/plot.py）。

把离散峰 (x, y) 按洛伦兹/高斯展宽成连续谱；峰高保持，FWHM 只改变宽度。
优先用 numpy（exe 内已有）；无 numpy 时用纯 Python 兜底（本地源码/测试环境）。
"""
from __future__ import annotations
import math
try:
    import numpy as np
    HAS_NUMPY = True
except ImportError:  # pragma: no cover - fallback for source runs without numpy
    np = None
    HAS_NUMPY = False


def _broaden_numpy(peaks, xmin, xmax, n, fwhm, shape):
    xs = np.linspace(xmin, xmax, n, dtype=np.float64)
    ys = np.zeros(n, dtype=np.float64)
    nz = [(float(x0), float(a)) for x0, a in peaks if a != 0.0]
    if not nz:
        return xs, ys
    pts = np.asarray(nz, dtype=np.float64)
    x0_all, a_all = pts[:, 0], pts[:, 1]
    fwhm_f = float(fwhm)
    chunk = 256
    if shape == "gaussian":
        inv_w2 = -4.0 * math.log(2.0) / (fwhm_f * fwhm_f)
        for s0 in range(0, len(x0_all), chunk):
            s1 = min(len(x0_all), s0 + chunk)
            dx = xs[None, :] - x0_all[s0:s1, None]
            ys += np.sum(a_all[s0:s1, None] * np.exp(inv_w2 * (dx * dx)), axis=0)
    else:
        g2_sq = (0.5 * fwhm_f) ** 2
        for s0 in range(0, len(x0_all), chunk):
            s1 = min(len(x0_all), s0 + chunk)
            dx = xs[None, :] - x0_all[s0:s1, None]
            ys += np.sum((a_all[s0:s1, None] * g2_sq) / (dx * dx + g2_sq), axis=0)
    return xs, ys


def _broaden_pure(peaks, xmin, xmax, n, fwhm, shape):
    xs = [xmin + (xmax - xmin) * i / (n - 1) for i in range(n)]
    ys = [0.0] * n
    nz = [(float(x0), float(a)) for x0, a in peaks if a != 0.0]
    if not nz:
        return xs, ys
    f = float(fwhm)
    if shape == "gaussian":
        inv_w2 = -4.0 * math.log(2.0) / (f * f)
        for x0, a in nz:
            for i, x in enumerate(xs):
                ys[i] += a * math.exp(inv_w2 * (x - x0) ** 2)
    else:
        g2 = (0.5 * f) ** 2
        for x0, a in nz:
            for i, x in enumerate(xs):
                ys[i] += a * g2 / ((x - x0) ** 2 + g2)
    return xs, ys


def broaden(peaks, xmin, xmax, n=2000, fwhm=20.0, shape="lorentzian"):
    if not peaks or fwhm <= 0:
        if HAS_NUMPY:
            return np.zeros(n), np.zeros(n)
        return [0.0] * n, [0.0] * n
    if HAS_NUMPY:
        return _broaden_numpy(peaks, xmin, xmax, n, fwhm, shape)
    return _broaden_pure(peaks, xmin, xmax, n, fwhm, shape)


def autoscale(peaks, pad=0.06, fwhm=0.0):
    if not peaks:
        return 0.0, 1.0
    xs = [p[0] for p in peaks]
    lo, hi = min(xs), max(xs)
    span = hi - lo
    if span <= 0:
        span = max(1.0, float(fwhm) * 6.0 if fwhm > 0 else 10.0)
    margin = max(pad * span, 2.5 * float(fwhm))
    return lo - margin, hi + margin


def to_transmittance(ys, ref_max=None):
    seq = list(ys)
    if not seq:
        return []
    peak = float(ref_max) if ref_max is not None else max(seq)
    if peak <= 1e-12:
        return [100.0] * len(seq)
    return [100.0 * (10.0 ** (-(max(0.0, y) / peak))) for y in seq]
