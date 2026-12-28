# -*- coding: utf-8 -*-
"""Cooperative checkpoints shared by parsers (no-op-safe stub for ChemSuite)."""
from __future__ import annotations

from concurrent.futures import CancelledError
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Event, local
from time import monotonic, sleep

_current = ContextVar("orca_cancelled", default=None)


def checkpoint() -> None:
    cancelled = _current.get()
    if cancelled is not None and cancelled():
        raise CancelledError()


_slices = local()


def parsing_checkpoint():
    checkpoint()
    if _current.get() is not None and monotonic() >= getattr(_slices, "deadline", 0.0):
        sleep(.001)
        _slices.deadline = monotonic() + .016
        checkpoint()


def capture_checkpoint():
    cancelled = _current.get()
    def check():
        if cancelled is not None and cancelled():
            raise CancelledError()
    return check


@contextmanager
def cancellation_scope(cancelled):
    token = _current.set(cancelled)
    try:
        checkpoint()
        yield
        checkpoint()
    finally:
        _current.reset(token)


class CancellationToken:
    def __init__(self):
        self._event = Event()
    def cancel(self):
        self._event.set()
    def cancelled(self):
        return self._event.is_set()
