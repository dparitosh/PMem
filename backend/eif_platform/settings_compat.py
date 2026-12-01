"""Accept settings under their former DEPO_* names. Settings are now EIF_*.

Imported by the service runtime and the Windows launcher, so every service and worker sees EIF_* values
even when a process was started with the former names. An explicit EIF_* value always wins.
"""
import logging
import os

_logger = logging.getLogger(__name__)


def apply_legacy_setting_names(environ=os.environ) -> list[str]:
    legacy = [key for key in environ if key.startswith("DEPO_")]
    for key in legacy:
        environ.setdefault("EIF_" + key[5:], environ[key])
    if legacy:
        _logger.warning("%d former DEPO_* setting name(s) are read as EIF_*; run deploy/infra/deployment/migrate-eif-settings.py", len(legacy))
    return legacy


apply_legacy_setting_names()
