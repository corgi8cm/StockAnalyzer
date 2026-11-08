import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / ".githooks" / "pre-push"


def _ci_checks() -> list[str]:
    """The ``python -m <tool>`` commands CI runs, e.g. ``ruff check .``."""
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    commands = [step.get("run", "") for step in workflow["jobs"]["test"]["steps"]]
    return [
        match.group(1)
        for command in commands
        if (match := re.match(r"python -m (ruff check \.|mypy|pytest)(?=\s|$)", command))
    ]


def test_pre_push_hook_runs_every_ci_check() -> None:
    hook = HOOK.read_text(encoding="utf-8")
    checks = _ci_checks()

    assert checks == ["ruff check .", "mypy", "pytest"]
    for check in checks:
        assert f'"$PYTHON" -m {check}' in hook


def test_pre_push_hook_stops_at_the_first_failure() -> None:
    lines = HOOK.read_text(encoding="utf-8").splitlines()

    assert lines[0] == "#!/bin/sh"
    assert "set -e" in lines


def test_hooks_keep_lf_line_endings() -> None:
    assert ".githooks/* text eol=lf" in (ROOT / ".gitattributes").read_text(encoding="utf-8")
    assert b"\r\n" not in HOOK.read_bytes()


def test_ci_tests_each_pushed_commit_once() -> None:
    # master is rebased onto develop and pushed with it: the same commit.
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    triggers = workflow.get("on", workflow.get(True))

    assert triggers["push"] == {"branches": ["develop"]}
    assert {"pull_request", "workflow_dispatch"} <= triggers.keys()
