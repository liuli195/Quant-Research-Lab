"""Separate installed tools from user-owned project inputs."""
import os
from pathlib import Path

TOOL_ROOT = Path(__file__).resolve().parent.parent


def project_root():
    selected = os.environ.get("QUANT_PROJECT_ROOT")
    if selected:
        return Path(selected).resolve()
    if TOOL_ROOT.parent.name == "skills" and TOOL_ROOT.parent.parent.name == ".agents":
        return TOOL_ROOT.parents[2]
    return Path.cwd()
