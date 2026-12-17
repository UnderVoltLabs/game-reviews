"""Tell which agent definition a hook call comes from, for sub-agents and agent-team teammates.

A sub-agent's hook input carries its definition in `agent_type` (`security`). A teammate's
carries its teammate name instead (`security-audit`), with no field naming its definition.
Claude Code records it at spawn time, in files that are internals, not documented hook fields:
- `<transcript_path without .jsonl>/subagents/agent-<agent_id>.meta.json`: `agentType` (the
  definition for a sub-agent, the name for a teammate); a teammate also has `teamName`, and
  `spawnedAgentType`/`customAgentType` when it was spawned from a definition;
- `<config dir>/teams/<teamName>/config.json`: the teammate's member entry, with `agentType`.
A teammate the team config lists with no type in either file is `general-purpose`.
A call with `agent_type` but no `agent_id` is a main session started with `claude --agent`.

The hooks fail closed: if any name found is a restricted agent, its rules apply (two different
restricted names are UNRESOLVED); otherwise the definition must be known (an agents folder's
front matter, BUILT_IN, or a `plugin:agent`), and anything else is UNRESOLVED and blocked.
"""

import json
import os
import re
import sys
from collections.abc import Callable, Collection
from pathlib import Path
from typing import Any, NoReturn

UNRESOLVED = "<unresolved>"
GENERAL_PURPOSE = "general-purpose"
SAFE_ID = re.compile(r"[A-Za-z0-9_-]+")
NAME_LINE = re.compile(r"^name:\s*['\"]?([^'\"\s]+)", re.MULTILINE)
# Claude Code's built-in agents; a new one is blocked until it is added here
BUILT_IN = {GENERAL_PURPOSE, "Explore", "Plan", "statusline-setup", "claude-code-guide"}
BUILT_IN |= {"web-fetch", "claude", "fork"}


def read_json(path: Path | None) -> dict[str, Any] | None:
    """Return a JSON object read from a file, or None when it is missing or not an object."""
    try:
        data = json.loads(path.read_text()) if path else None
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def meta_path(payload: dict[str, Any]) -> Path | None:
    """Return the metadata file Claude Code wrote for the calling agent, if the input names one."""
    agent_id, transcript = payload.get("agent_id"), payload.get("transcript_path")
    if not isinstance(agent_id, str) or not SAFE_ID.fullmatch(agent_id):
        return None
    if not isinstance(transcript, str) or not transcript.endswith(".jsonl"):
        return None
    return Path(transcript).with_suffix("") / "subagents" / f"agent-{agent_id}.meta.json"


def config_dir() -> Path:
    """Return Claude Code's user configuration folder."""
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def team_member_type(team: object, name: object) -> tuple[bool, str | None]:
    """Return whether the team config lists the teammate, and the agent type it records."""
    if not (isinstance(team, str) and SAFE_ID.fullmatch(team) and isinstance(name, str)):
        return False, None
    config = read_json(config_dir() / "teams" / team / "config.json")
    members = config.get("members") if config else None
    for member in members if isinstance(members, list) else ():
        if isinstance(member, dict) and member.get("name") == name:
            found = member.get("agentType")
            return True, found if isinstance(found, str) else None
    return False, None


def known_definitions(payload: dict[str, Any]) -> set[str]:
    """Return the names of the agents defined in the project's and the user's agents folders."""
    project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or payload.get("cwd") or ".")
    names: set[str] = set()
    for folder in (project / ".claude" / "agents", config_dir() / "agents"):
        for file in folder.glob("*.md") if folder.is_dir() else ():
            try:
                parts = file.read_text().split("---", 2)
            except (OSError, ValueError):
                continue
            found = NAME_LINE.search(parts[1]) if len(parts) == 3 else None
            names.add(found.group(1) if found else file.stem)
    return names


def candidates(payload: dict[str, Any]) -> tuple[list[Any], str]:
    """Return every agent name found for a call (definition first), or why there is none."""
    agent = payload.get("agent_type")
    if "agent_id" not in payload:
        return [agent], ""
    meta = read_json(meta_path(payload))
    if meta is None:
        return [], f"its metadata file ({meta_path(payload)}) is missing or unreadable"
    if not isinstance(meta.get("agentType"), str) or not meta["agentType"]:
        return [], f"its metadata file ({meta_path(payload)}) has no agentType"
    names = [meta.get("spawnedAgentType"), meta.get("customAgentType")]
    if "teamName" in meta:  # a teammate: agentType and agent_type are only its name
        listed, team_type = team_member_type(meta.get("teamName"), meta.get("name"))
        typed = [name for name in [*names, team_type] if isinstance(name, str) and name]
        if not typed and not listed:
            return [], f"team '{meta.get('teamName')}' has no readable entry for this teammate"
        return [*(typed or [GENERAL_PURPOSE]), meta["agentType"], agent], ""
    return [*names, meta["agentType"], agent], ""


def resolve(payload: dict[str, Any], restricted: Collection[str]) -> tuple[str | None, str]:
    """Return the definition behind a call (None for a plain main session), or why it is unknown."""
    if not payload.get("agent_type") and "agent_id" not in payload:
        return None, ""
    found, why = candidates(payload)
    names = [name for name in found if isinstance(name, str) and name]
    if not names:
        return UNRESOLVED, why or "the hook input names no agent"
    flagged = sorted({name for name in names if name in restricted})
    if len(flagged) > 1:
        return UNRESOLVED, f"it is named after several restricted agents ({', '.join(flagged)})"
    if flagged:
        return flagged[0], ""
    if names[0] in BUILT_IN or ":" in names[0] or names[0] in known_definitions(payload):
        return names[0], ""
    return UNRESOLVED, f"'{names[0]}' is not a known agent definition (nor a new built-in?)"


def check_agent(hook: str, payload: dict[str, Any], restricted: Collection[str]) -> str | None:
    """Return the calling agent's definition, blocking the call when it cannot be resolved."""
    agent, why = resolve(payload, restricted)
    if agent == UNRESOLVED:
        block(
            hook,
            f"cannot tell which agent definition this call runs under: {why}. If Claude Code "
            "changed how it records agents, update .claude/hooks/agent_identity.py.",
        )
    return agent


def run_hook(hook: str, check: Callable[[dict[str, Any]], None]) -> None:
    """Run a hook's check, blocking an agent's call (not the main session's) if it fails."""
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError("the hook input is not a JSON object")
        check(payload)
    except Exception as error:  # an error exit (1) would let the call run unchecked
        if "agent_type" in raw or "agent_id" in raw:
            block(hook, f"the hook failed ({error!r}).")
        raise


def block(hook: str, reason: str) -> NoReturn:
    """Print the reason and block the tool call."""
    print(f"Blocked by .claude/hooks/{hook}: {reason}", file=sys.stderr)
    sys.exit(2)
