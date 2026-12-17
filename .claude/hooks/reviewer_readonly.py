"""PreToolUse hook on Bash: inside the reviewer sub-agent, allow only read-only git commands.

Claude Code adds `agent_type` (the agent's name) to the hook input when the tool call comes
from a sub-agent. For the reviewer, every command in the line must be `git diff`, `git log`,
`git status` or `git show`; anything else is blocked with exit code 2.
"""

import json
import shlex
import sys
from typing import NoReturn

REVIEWER = "reviewer"
ALLOWED = {"diff", "log", "status", "show"}
# Flags that make these commands write files or run other programs
FORBIDDEN_FLAGS = ("--output", "--ext-diff", "--textconv", "--open-files-in-pager")
PUNCTUATION = ";&|<>()"


def block(reason: str) -> NoReturn:
    """Print the reason for the reviewer and block the tool call."""
    print(
        f"Blocked by .claude/hooks/reviewer_readonly.py: {reason} "
        "The reviewer may only run git diff, git log, git status or git show.",
        file=sys.stderr,
    )
    sys.exit(2)


def check_simple_command(words: list[str]) -> None:
    """Block a simple command unless it is an allowed read-only git command."""
    if words[0] != "git":
        block(f"'{words[0]}' is not allowed.")
    i = 1
    while i < len(words) and words[i] == "--no-pager":
        i += 1
    if i >= len(words) or words[i] not in ALLOWED:
        found = words[i] if i < len(words) else "nothing"
        block(f"'git {found}' is not allowed (git options before the subcommand are not either).")
    for word in words[i + 1 :]:
        if word.startswith(FORBIDDEN_FLAGS):
            block(f"'{word}' can write files or run programs.")


def main() -> None:
    """Check every simple command of a Bash call made by the reviewer sub-agent."""
    payload = json.load(sys.stdin)
    if payload.get("agent_type") != REVIEWER:
        return
    command = payload.get("tool_input", {}).get("command", "")
    if any(sign in command for sign in ("`", "$(", "<(", ">(")):
        block("command substitution is not allowed.")
    try:
        # A newline separates commands for bash, but shlex would read it as a space
        lexer = shlex.shlex(command.replace("\n", ";"), posix=True, punctuation_chars=PUNCTUATION)
        lexer.whitespace_split = True
        lexer.commenters = ""
        tokens = list(lexer)
    except ValueError:
        block("the command could not be parsed.")
    words: list[str] = []
    for token in [*tokens, ";"]:
        if token and set(token) <= set(PUNCTUATION):
            if set(token) & set("<>()"):
                block(f"'{token}' (redirections and subshells) is not allowed.")
            if words:
                check_simple_command(words)
            words = []
        else:
            words.append(token)


if __name__ == "__main__":
    main()
