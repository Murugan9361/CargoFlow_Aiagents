"""Finds files that live in the repo's shared/ folder (flow, config, prompts, knowledge base).

Locally the package is installed editable, so shared/ is its parent folder. In Docker the package
is copied into site-packages and the folder stays at /srv/shared.
"""

import os
from pathlib import Path


def shared_dir() -> Path:
    candidates = [os.environ.get("CARGOFLOW_SHARED_DIR"), Path(__file__).resolve().parents[1], "/srv/shared"]
    for candidate in candidates:
        if candidate and (Path(candidate) / "flow" / "agent_flow.json").exists():
            return Path(candidate)
    raise FileNotFoundError("shared/ folder not found; set CARGOFLOW_SHARED_DIR")


def shared_file(*parts: str) -> Path:
    return shared_dir().joinpath(*parts)
