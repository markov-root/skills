"""Passive and explicit active repository-inspection contracts."""

from .hygiene import render_hygiene, run_hygiene
from .passive import inspect_repository
from .profiles import run_active_inspection
from .rendering import render_active_inspection, render_inspection

__all__ = (
    "inspect_repository",
    "render_active_inspection",
    "render_hygiene",
    "render_inspection",
    "run_active_inspection",
    "run_hygiene",
)
