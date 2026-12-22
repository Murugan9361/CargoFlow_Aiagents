"""RM4 to RM7: the desktop agent (mouse and keyboard control) is gone from the repository and the service."""

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.db import Base
from app.main import app

ROOT = Path(__file__).resolve().parents[3]
SKIP = {"node_modules", ".venv", ".git", "dist", "__pycache__", "profile-scqY6m", ".pytest_cache", "screenshots"}
TEXT = {".py", ".ts", ".tsx", ".md", ".yml", ".yaml", ".json", ".css", ".bat", ".txt", ".toml", ".ini", ".example", ".env", ""}
# Built from pieces so this file does not find itself.
FOLDER = "desk" + "top-agent"
NAMES = [FOLDER, "desk" + "top_agent", "DESK" + "TOP_AGENT", "run" + r"\.bat", "Agent " + "activity", "screen" + "_action"]
CONTROL = ["py" + "autogui", "py" + "nput", "py" + "directinput", "mouse" + "_event", "Send" + "Input", "robot" + "js", "nut" + "js"]


# These files have to name what must be gone, so they are not searched.
TESTS_ABOUT_THE_REMOVAL = {"test_removal.py", "desktopAgentGone.test.ts", "ResearchTabs.test.tsx"}


def repo_files():
    for path in ROOT.rglob("*"):
        if path.is_file() and not SKIP & set(path.relative_to(ROOT).parts) and path.suffix.lower() in TEXT:
            if path.name in ("package-lock.json",) or path.stat().st_size > 2_000_000:
                continue
            yield path


def scan(patterns, *, only=None):
    found = []
    for path in repo_files():
        if path.name in TESTS_ABOUT_THE_REMOVAL or (only and path.suffix not in only):
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        found += [f"{path.relative_to(ROOT)}: {p}" for p in patterns if re.search(p, text, re.I)]
    return found


def test_RM4_no_desktop_agent_route_is_defined_and_the_paths_are_404() -> None:
    paths = [getattr(r, "path", "") for r in app.routes]
    assert not [p for p in paths if re.search(r"desktop|screen|mouse|keyboard", p, re.I)]
    client = TestClient(app)
    for path in ("/desktop", "/desktop/health", "/desktop/events", "/desktop/chat", "/agent/desktop", "/activity"):
        assert client.get(path).status_code == 404, path


def test_RM5_no_desktop_agent_folder_and_no_reference_to_it_anywhere() -> None:
    assert not any(p.name == FOLDER for p in ROOT.rglob(FOLDER) if not SKIP & set(p.relative_to(ROOT).parts))
    assert not list(ROOT.glob("desktop-agent*"))  # also its log file
    assert scan(NAMES) == []


def test_RM5_docker_compose_scripts_env_files_and_docs_do_not_mention_it() -> None:
    wanted = [*ROOT.glob("infra/docker-compose*.yml"), *ROOT.glob("infra/.env*"), *ROOT.glob("scripts/*"), *ROOT.glob("*.md"), *ROOT.glob("docs/*")]
    assert wanted
    for path in wanted:
        if path.is_file() and path.suffix != ".png":
            text = path.read_text(encoding="utf-8", errors="ignore")
            assert not re.search(r"desktop[-_ ]agent", text, re.I), path


def test_RM6_no_mouse_or_keyboard_control_library_or_call_in_any_code_or_requirements() -> None:
    patterns = [rf"\b{p}\b" for p in CONTROL] + [r"(import|from)\s+key" + r"board\b", r"\bkey" + r"board\.(press|write|send)\b"]
    hits = scan(patterns, only={".py", ".txt", ".toml", ".ts", ".tsx"})
    # Browser key events (onKeyDown, e.key) are not control of this computer's keyboard.
    assert hits == []


def test_RM7_there_are_no_desktop_agent_tables_and_the_research_tables_are_intact() -> None:
    tables = set(Base.metadata.tables)
    assert not [t for t in tables if re.search(r"desktop|screen|mouse|keyboard|activity", t)]
    assert {"research_runs", "companies_found", "research_results", "company_enrichment"} <= tables
    migrations = "".join(p.read_text(encoding="utf-8") for p in (Path(__file__).parents[1] / "migrations/versions").glob("*.py"))
    assert not re.search(r"desktop|screen_action|mouse", migrations, re.I)
