"""Tell which agent definition a hook call comes from, for sub-agents and agent-team teammates.

A sub-agent's hook input carries its definition in `agent_type` (`security`). A teammate's
carries its teammate name instead (`security-audit`), with no field naming its definition.
Claude Code records the definition of both in a metadata file written at spawn time:
`<transcript_path without .jsonl>/subagents/agent-<agent_id>.meta.json`, where a teammate has
`spawnedAgentType` and a sub-agent only `agentType`. That file is a Claude Code internal, not a
documented hook field: when it cannot be read, the call is reported as UNRESOLVED so the hooks
block it instead of letting a restricted agent through unchecked.
"""

import json
import re
from pathlib import Path

UNRESOLVED = "<unresolved>"
AGENT_ID = re.compile(r"[A-Za-z0-9_-]+")


def meta_path(payload: dict[str, object]) -> Path | None:
    """Return the metadata file Claude Code wrote for the calling agent, if the input names one."""
    agent_id, transcript = payload.get("agent_id"), payload.get("transcript_path")
    if not isinstance(agent_id, str) or not AGENT_ID.fullmatch(agent_id):
        return None
    if not isinstance(transcript, str) or not transcript.endswith(".jsonl"):
        return None
    return Path(transcript).with_suffix("") / "subagents" / f"agent-{agent_id}.meta.json"


def resolve_agent(payload: dict[str, object]) -> str | None:
    """Return the agent definition behind a hook call, None for the main session."""
    agent = payload.get("agent_type")
    if not isinstance(agent, str) or not agent:
        return None
    path = meta_path(payload)
    try:
        meta = json.loads(path.read_text()) if path else None
    except (OSError, ValueError):
        meta = None
    if not isinstance(meta, dict):
        return UNRESOLVED
    definition = meta.get("spawnedAgentType") or meta.get("agentType")
    return definition if isinstance(definition, str) and definition else UNRESOLVED


def unresolved_reason(payload: dict[str, object]) -> str:
    """Explain why an agent call is blocked when its definition could not be found."""
    return (
        f"cannot tell which agent definition '{payload.get('agent_type')}' runs: its metadata "
        f"file ({meta_path(payload)}) is missing or unreadable. Claude Code may have changed "
        "where it records agents; update .claude/hooks/agent_identity.py."
    )
