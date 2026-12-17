"""PreToolUse hook on Edit|Write|NotebookEdit: keep each agent inside the files it owns.

The calling agent's definition is found by agent_identity.resolve_agent, for sub-agents and
agent-team teammates alike (a teammate named `design-home` is still the design agent).
Agents named in SCOPES may only write inside their scope (an empty scope
means read-only). The design agent is the only agent that may write its own files
(DESIGN_OWNED), so any other agent is blocked there, and it may only write markup, style,
docs and image files (DESIGN_EXTENSIONS): no Python it could then run through pytest.
Only Edit, Write and NotebookEdit go through this hook: Bash writes are not seen here.
The main session is not checked; any agent whose definition cannot be resolved is blocked.
"""

import os
import sys
from pathlib import Path
from typing import Any, NoReturn

from agent_identity import UNRESOLVED, resolve_agent, run_hook, unresolved_reason

DESIGN = "design"
# A path ending in "/" is a folder: everything under it matches
DESIGN_OWNED = ("templates/base.html", "frontend/", "static/")
DESIGN_EXTENSIONS = (
    ".html",
    ".css",
    ".js",
    ".md",
    ".svg",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".ico",
)
SCOPES: dict[str, tuple[str, ...]] = {
    "tester": ("tests/",),
    DESIGN: ("templates/", "frontend/", "static/", "DESIGN.md"),
    "reviewer": (),
    "security": (),
}


def block(reason: str) -> NoReturn:
    """Print the reason for the agent and block the tool call."""
    print(f"Blocked by .claude/hooks/agent_file_scope.py: {reason}", file=sys.stderr)
    sys.exit(2)


def matches(relative: str, patterns: tuple[str, ...]) -> bool:
    """Tell whether a project-relative path is one of the patterns or inside one of them."""
    return any(
        relative.startswith(pattern) if pattern.endswith("/") else relative == pattern
        for pattern in patterns
    )


def check(payload: dict[str, Any]) -> None:
    """Block a file change made by an agent outside the files it may change."""
    agent = resolve_agent(payload, SCOPES)
    if agent is None:
        return
    if agent == UNRESOLVED:
        block(unresolved_reason(payload))
    tool_input = payload.get("tool_input", {})
    file_path = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
    project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or payload.get("cwd") or ".").resolve()
    path = (project / file_path).resolve()  # an absolute file_path replaces project
    relative = path.relative_to(project).as_posix() if path.is_relative_to(project) else None

    if agent in SCOPES:
        scope = SCOPES[agent]
        if not scope:
            block(f"the {agent} agent is read-only.")
        if relative is None or not matches(relative, scope):
            block(f"the {agent} agent may only change {', '.join(scope)} (not {file_path}).")
        if agent == DESIGN and path.suffix.lower() not in DESIGN_EXTENSIONS:
            block(f"the design agent may only write {', '.join(DESIGN_EXTENSIONS)} files.")
    elif relative is not None and matches(relative, DESIGN_OWNED):
        block(
            f"{relative} belongs to the design agent: {', '.join(DESIGN_OWNED)} "
            "are changed only by it. Hand the change over to the design agent."
        )


if __name__ == "__main__":
    run_hook("agent_file_scope.py", check)
