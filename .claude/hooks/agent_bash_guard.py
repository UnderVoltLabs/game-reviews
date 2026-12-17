"""PreToolUse hook on Bash: limit the restricted sub-agents to their own list of commands.

Claude Code adds `agent_type` (the agent's name) to the hook input when the tool call comes
from a sub-agent. For each agent named in ALLOWED, every simple command of the line must start
with one of that agent's allowed prefixes, word for word, and must not use a flag that writes
files or changes code; anything else is blocked with exit code 2. Other agents and the main
session are not checked. This is a guard rail, not a sandbox: `pytest` runs test code, for one.
"""

import json
import shlex
import sys
from typing import NoReturn

Prefix = tuple[str, ...]

GIT_READ: tuple[Prefix, ...] = (
    ("git", "diff"),
    ("git", "log"),
    ("git", "status"),
    ("git", "show"),
)
START_DB: Prefix = ("docker", "compose", "up", "-d", "db")
PYTEST: Prefix = ("uv", "run", "pytest")

ALLOWED: dict[str, tuple[Prefix, ...]] = {
    "reviewer": GIT_READ,
    "security": (
        *GIT_READ,
        ("uv", "export"),
        ("uvx", "pip-audit"),
    ),
    "tester": (
        *GIT_READ,
        START_DB,
        PYTEST,
        ("uv", "run", "mypy"),
        ("uv", "run", "ruff", "check"),
        ("uv", "run", "ruff", "format", "--check"),
        ("uv", "run", "ruff", "format", "--diff"),
    ),
    "design": (
        *GIT_READ,
        START_DB,
        PYTEST,
        (
            "DJANGO_SETTINGS_MODULE=config.settings_test",
            "uv",
            "run",
            "manage.py",
            "tailwind",
            "build",
        ),
    ),
}

# Flags that make an allowed command write files, change code or run other programs
FORBIDDEN_FLAGS = (
    "--output",  # git diff/log/show, pip-audit
    "-o",  # pip-audit, pytest (-o overrides ini options)
    "--output-file",  # uv export
    "--ext-diff",
    "--textconv",
    "--open-files-in-pager",
    "--fix",  # ruff, pip-audit
    "--fix-only",
    "--unsafe-fixes",
    "--add-noqa",
)
PUNCTUATION = ";&|<>()"


def block(agent: str, reason: str) -> NoReturn:
    """Print the reason and the agent's allowed commands, then block the tool call."""
    allowed = ", ".join(" ".join(prefix) for prefix in ALLOWED[agent])
    print(
        f"Blocked by .claude/hooks/agent_bash_guard.py: {reason} "
        f"The {agent} agent may only run: {allowed}.",
        file=sys.stderr,
    )
    sys.exit(2)


def is_forbidden(word: str) -> bool:
    """Tell whether a word is one of the forbidden flags, alone, with `=value` or glued."""
    for flag in FORBIDDEN_FLAGS:
        if word == flag or word.startswith(flag + "="):
            return True
        if len(flag) == 2 and word.startswith(flag):  # short flag with its value glued: -ofile
            return True
    return False


def check_simple_command(agent: str, words: list[str]) -> None:
    """Block a simple command unless it starts with one of the agent's allowed prefixes."""
    if words[0] == "git":  # `git --no-pager diff` is still `git diff`
        words = ["git", *(word for word in words[1:] if word != "--no-pager")]
    for prefix in ALLOWED[agent]:
        if tuple(words[: len(prefix)]) == prefix:
            for word in words[len(prefix) :]:
                if is_forbidden(word):
                    block(agent, f"'{word}' can write files or change code.")
            return
    block(agent, f"'{' '.join(words)}' is not allowed (options go after the command).")


def main() -> None:
    """Check every simple command of a Bash call made by a restricted sub-agent."""
    payload = json.load(sys.stdin)
    agent = payload.get("agent_type")
    if agent not in ALLOWED:
        return
    command = payload.get("tool_input", {}).get("command", "")
    if any(sign in command for sign in ("`", "$(", "<(", ">(")):
        block(agent, "command substitution is not allowed.")
    try:
        # A newline separates commands for bash, but shlex would read it as a space
        lexer = shlex.shlex(command.replace("\n", ";"), posix=True, punctuation_chars=PUNCTUATION)
        lexer.whitespace_split = True
        lexer.commenters = ""
        tokens = list(lexer)
    except ValueError:
        block(agent, "the command could not be parsed.")
    words: list[str] = []
    for token in [*tokens, ";"]:
        if token and set(token) <= set(PUNCTUATION):
            if set(token) & set("<>()"):
                block(agent, f"'{token}' (redirections and subshells) is not allowed.")
            if words:
                check_simple_command(agent, words)
            words = []
        else:
            words.append(token)


if __name__ == "__main__":
    main()
