"""Shared support for tests that execute single functions extracted from source.

Extracted functions run against the real module's globals, with the test's
explicit stubs layered on top, so new helpers in the module do not break them.
"""
import importlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def module_name(path) -> str:
    resolved = Path(path)
    if not resolved.is_absolute():
        resolved = ROOT / resolved
    relative = resolved.resolve().relative_to(ROOT).with_suffix('')
    return '.'.join(relative.parts)


def real_globals(path, overrides=None) -> dict:
    """A copy of the real module's globals, with the test's stubs applied."""
    scope = dict(vars(importlib.import_module(module_name(path))))
    scope.update(overrides or {})
    return scope
