# -*- coding: utf-8 -*-
"""Minimal i18n shim for the migrated parsing layer.

OrcaView's real core/i18n.py is a 117 KB UI string library. The parsing code
only calls tr(text, **kwargs) for display notes. This shim returns the text
with kwargs substituted, so no UI dependency is pulled in.
"""
from __future__ import annotations


def tr(text: str, **kwargs) -> str:
    if not kwargs:
        return text
    try:
        return text.format(**kwargs)
    except (KeyError, IndexError, ValueError):
        return text
