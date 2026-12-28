# -*- coding: utf-8 -*-
"""vibration —— 振动模式的纯计算层（无 Qt，源自 vibration_viewer/model.py）。

ORCA NORMAL MODES 表输出向量已是真实笛卡尔位移（已乘 1/√m），不再乘 √m。
每个模式按最大 3D 原子位移归一到 1 Å，UI 振幅即真实 Å。
"""
from __future__ import annotations
import math
from dataclasses import dataclass
import numpy as np

from .core.cancellation import checkpoint


@dataclass
class Mode:
    index: int
    freq: float
    intensity: float | None
    imaginary: bool
    vectors: np.ndarray
    kind: str = "vibration"
    has_vectors: bool = True

    @property
    def can_animate(self):
        return self.has_vectors and not self.is_transrot

    @property
    def is_transrot(self):
        return self.kind in ("translation", "rotation")


def build_modes(data):
    geometry = data.get("geometry") or []
    if not geometry:
        return []
    n_atoms = len(geometry)
    freq_by_mode = {int(f["mode"]): f for f in (data.get("frequencies") or [])}
    vec_by_mode = {int(nm["mode"]): nm["vectors"] for nm in (data.get("normal_modes") or [])}
    out = []
    for idx in sorted(freq_by_mode):
        f = freq_by_mode[idx]
        kind = str(f.get("kind", "vibration"))
        checkpoint()
        vec = vec_by_mode.get(idx)
        vec = np.asarray(vec, dtype=np.float64) if vec is not None else None
        if vec is None or vec.shape != (n_atoms, 3):
            vec = np.zeros((n_atoms, 3))
        peak = float(np.linalg.norm(vec, axis=1).max())
        has_vectors = bool(np.isfinite(peak) and peak >= 1e-8)
        cart = vec / peak if has_vectors else np.zeros_like(vec)
        out.append(Mode(index=idx, freq=float(f.get("freq", 0.0)),
                        intensity=f.get("intensity"),
                        imaginary=bool(f.get("imaginary", False)),
                        vectors=cart, kind=kind, has_vectors=has_vectors))
    out.sort(key=lambda m: m.index)
    return out


def displacement(modes, amps, phases=None, t=0.0, animate=False):
    if not modes:
        return np.zeros((0, 3))
    phases = phases or [0.0] * len(modes)
    ref = max((abs(m.freq) for m in modes), default=1.0) or 1.0
    total = np.zeros_like(modes[0].vectors)
    for mode, amp, ph in zip(modes, amps, phases):
        if animate:
            speed = abs(mode.freq) / ref
            factor = math.sin(2.0 * math.pi * speed * t + ph)
        else:
            factor = 1.0
        total += float(amp) * factor * mode.vectors
    return total


def mode_frames(data, mode_index, n_frames=30, amp=1.0):
    """Return per-frame displaced coordinates for one mode (for 3D animation)."""
    modes = build_modes(data)
    geometry = data.get("geometry") or []
    if not geometry or not modes:
        return []
    target = next((m for m in modes if m.index == mode_index), None)
    if target is None or not target.can_animate:
        return []
    base = np.array([[a["x"], a["y"], a["z"]] for a in geometry], dtype=np.float64)
    symbols = [a["symbol"] for a in geometry]
    frames = []
    for k in range(n_frames):
        t = k / n_frames
        d = displacement([target], [amp], [0.0], t=t, animate=True)
        frames.append({
            "symbols": symbols,
            "coords": (base + d).tolist(),
        })
    return frames
