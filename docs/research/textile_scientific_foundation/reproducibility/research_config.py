"""Portable path resolution for TaqaMind Textile Scientific Foundation utilities.

Uses environment variables with clean relative fallbacks; contains no hardcoded
local drive letters or user-specific paths.
"""

from __future__ import annotations

import os
from pathlib import Path


def get_publication_root() -> Path:
    """Return the docs/research/textile_scientific_foundation directory."""
    return Path(__file__).resolve().parent.parent


def get_raw_data_root() -> Path:
    """Resolve the external raw CC BY 4.0 datasets root directory."""
    env_raw = os.environ.get("TAQAMIND_RAW_DATA_ROOT")
    if env_raw:
        return Path(env_raw).resolve()
    env_res = os.environ.get("TAQAMIND_RESEARCH_ROOT")
    if env_res:
        candidate = Path(env_res).resolve() / "External_Data" / "raw"
        if candidate.exists():
            return candidate
    raise FileNotFoundError(
        "Set TAQAMIND_RAW_DATA_ROOT (or TAQAMIND_RESEARCH_ROOT containing External_Data/raw) "
        "to execute bounded physical verification against authorized external CC BY 4.0 files."
    )


def get_output_dir() -> Path:
    """Return directory for optional local verification outputs."""
    env_out = os.environ.get("TAQAMIND_VERIFICATION_OUT_DIR")
    if env_out:
        out = Path(env_out).resolve()
    else:
        out = Path.cwd()
    out.mkdir(parents=True, exist_ok=True)
    return out
