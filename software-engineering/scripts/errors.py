"""Neutral error types shared by command contracts and run domains.

They live here, not in ``runs/``, so ``commands/contracts.py`` maps them to exit codes without
importing run code (ADR 0008 migration step 1). ``runs.baseline`` and ``runs.lifecycle`` re-export
them for compatibility.
"""

from __future__ import annotations


class BaselineError(ValueError):
    """A baseline is invalid, tampered with, or incompatible."""


class LifecycleError(ValueError):
    """A lifecycle run is invalid, incomplete, or immutable."""
