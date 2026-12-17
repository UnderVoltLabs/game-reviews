"""Tell which agent definition a hook call comes from, for sub-agents and agent-team teammates.

A sub-agent's hook input carries its definition in `agent_type` (`security`). A teammate's
carries its teammate name instead (`security-audit`), with no field naming its definition.
Claude Code records the definition of both in a metadata file written at spawn time:
`<transcript_path without .jsonl>/subagents/agent-<agent_id>.meta.json`, where a teammate has
`spawnedAgentType` and a sub-agent only `agentType`. A call with `agent_type` but no `agent_id`
is a main session started with `claude --agent <name>`, whose `agent_type` is its definition.

That file is a Claude Code internal, not a documented hook field, so the hooks fail closed:
- if any name found (`agent_type`, `spawnedAgentType`, `agentType`) is a restricted agent, its
  rules apply, so a renamed or dropped field cannot hide a restricted teammate behind its name;
- otherwise the definition must be a known one (a file in an agents folder, a built-in, or a
  `plugin:agent`); a teammate name, an unreadable file or anything else is UNRESOLVED and blocked.
"""

import json
import os
import re
import sys
from collections.abc import Callable, Collection
from pathlib import Path
from typing import Any, NoReturn

UNRESOLVED = "<unresolved>"
AGENT_ID = re.compile(r"[A-Za-z0-9_-]+")
NAME_LINE = re.compile(r"^name:\s*['\"]?([^'\"\s]+)", re.MULTILINE)
# Claude Code's built-in agents; a new one is blocked until it is added here
BUILT_IN = {
    "general-purpose",
    "Explore",
    "Plan",
    "statusline-setup",
    "claude-code-guide",
    "web-fetch",
    "claude",
    "fork",
}


def meta_path(payload: dict[str, Any]) -> Path | None:
    """Return the metadata file Claude Code wrote for the calling agent, if the input names one."""
    agent_id, transcript = payload.get("agent_id"), payload.get("transcript_path")
    if not isinstance(agent_id, str) or not AGENT_ID.fullmatch(agent_id):
        return None
    if not isinstance(transcript, str) or not transcript.endswith(".jsonl"):
        return None
    return Path(transcript).with_suffix("") / "subagents" / f"agent-{agent_id}.meta.json"


def read_meta(payload: dict[str, Any]) -> dict[str, Any] | None:
    """Return the calling agent's metadata, or None when it cannot be read."""
    path = meta_path(payload)
    try:
        meta = json.loads(path.read_text()) if path else None
    except (OSError, ValueError):
        return None
    return meta if isinstance(meta, dict) else None


def known_definitions(payload: dict[str, Any]) -> set[str]:
    """Return the names of the agents defined in the project's and the user's agents folders."""
    project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or payload.get("cwd") or ".")
    user = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    names: set[str] = set()
    for folder in (project / ".claude" / "agents", user / "agents"):
        for file in folder.glob("*.md") if folder.is_dir() else ():
            try:
                found = NAME_LINE.search(file.read_text())
            except (OSError, ValueError):
                continue
            names.add(found.group(1) if found else file.stem)
    return names


def resolve_agent(payload: dict[str, Any], restricted: Collection[str]) -> str | None:
    """Return the agent definition behind a hook call, None for the main session."""
    agent = payload.get("agent_type")
    has_id = "agent_id" in payload
    if not has_id and not (isinstance(agent, str) and agent):
        return None
    meta = read_meta(payload) if has_id else None
    if has_id and meta is None:
        return UNRESOLVED
    found = [agent] if not meta else [meta.get("spawnedAgentType"), meta.get("agentType"), agent]
    names: list[str] = [name for name in found if isinstance(name, str) and name]
    flagged = {name for name in names if name in restricted}
    if flagged:
        return flagged.pop() if len(flagged) == 1 else UNRESOLVED
    if not names:
        return UNRESOLVED
    definition = names[0]
    if definition in BUILT_IN or ":" in definition or definition in known_definitions(payload):
        return definition
    return UNRESOLVED


def unresolved_reason(payload: dict[str, Any]) -> str:
    """Explain why an agent call is blocked when its definition could not be found."""
    path = meta_path(payload)
    return (
        f"cannot tell which agent definition '{payload.get('agent_type')}' runs (metadata file: "
        f"{path or 'none in the hook input'}). Claude Code may have changed how it records "
        "agents, or this is a new built-in agent: update .claude/hooks/agent_identity.py."
    )


def run_hook(hook: str, check: Callable[[dict[str, Any]], None]) -> None:
    """Run a hook's check, blocking an agent's call (not the main session's) if the check fails."""
    payload = json.load(sys.stdin)
    try:
        check(payload)
    except Exception as error:  # an error exit (1) would let the call run unchecked
        if payload.get("agent_type") or "agent_id" in payload:
            block(hook, f"the hook failed ({error!r}).")
        raise


def block(hook: str, reason: str) -> NoReturn:
    """Print the reason and block the tool call."""
    print(f"Blocked by .claude/hooks/{hook}: {reason}", file=sys.stderr)
    sys.exit(2)
