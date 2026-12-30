"""Runtime for the Agno layer: is agno installed, is a live model configured.

Contract: apex/agents/CONTEXT.md

Dry-run is the default. A live model needs BOTH `APEX_AGENT_MODEL` (model id) and a
provider key in the environment; without either, nothing leaves the machine.
"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path

APEX_ROOT = Path(__file__).resolve().parent.parent
AGENTS_DIR = Path(__file__).resolve().parent

DEFAULT_MODEL_ID = "gpt-5.4-mini"
MODEL_ENV = "APEX_AGENT_MODEL"
PROVIDER_KEY_ENVS = ("OPENAI_API_KEY",)

LIVE = "live"
DRY_RUN = "dry_run"


def agno_available() -> bool:
    return importlib.util.find_spec("agno") is not None


def live_model_id() -> str | None:
    """Model id for a live agent run, or None for dry-run (no network)."""
    if not agno_available():
        return None
    model_id = os.environ.get(MODEL_ENV, "").strip()
    if not model_id:
        return None
    if not any(os.environ.get(key, "").strip() for key in PROVIDER_KEY_ENVS):
        return None
    return model_id
