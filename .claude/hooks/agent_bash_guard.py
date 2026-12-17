"""PreToolUse hook on Bash: limit the restricted agents to their own list of commands.

The calling agent's definition is found by agent_identity.resolve_agent, for sub-agents and
agent-team teammates alike (a teammate named `security-audit` is still the security agent).
For each agent named in RULES, every simple command of the line must start
with one of that agent's allowed prefixes, word for word, and what follows the prefix must pass
the rule's argument check (an allowlist, so abbreviated or unknown flags are refused); anything
else is blocked with exit code 2. Other agents and a plain main session (no `--agent`) are not
checked, except that any agent whose definition cannot be resolved is blocked.
git's leading `--no-pager` and `-C <dir>` options are dropped first when git ends up in the
project folder (each `-C` relative to the previous one, no `~`): `git -C <project> status` is
`git status`, while git sent to any other folder is refused.
This is a guard rail, not a sandbox: `pytest` runs test code, for one.
"""

import os
import shlex
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn

from agent_identity import check_agent, run_hook

Prefix = tuple[str, ...]
# Returns why the words after the prefix are refused, or None when they are fine
ArgsCheck = Callable[[list[str]], str | None]

# Characters bash rewrites after the hook has read the line: quoting ($'...'), brace and
# glob expansion, variables, command substitution, and backslashes (a backslash-newline joins
# two lines into one word), and carriage returns (shlex splits words on them, bash does not).
# A flag could hide behind any of them.
SHELL_REWRITES = ("$", "`", "{", "}", "*", "?", "[", "\\", "\r")
PUNCTUATION = ";&|<>()"

# git options that write files or run other programs (also refused when abbreviated)
GIT_FORBIDDEN = ("--output", "--ext-diff", "--textconv", "--open-files-in-pager")
PYTEST_FLAGS = {"-x", "-q", "-v", "-vv", "-s", "-l", "-ra", "--lf", "--ff", "--sw", "--no-header"}
PYTEST_FLAGS |= {f"--tb={style}" for style in ("short", "long", "line", "no")}


def no_args(rest: list[str]) -> str | None:
    """Refuse anything after the command: it must be run exactly as allowed."""
    return f"'{' '.join(rest)}': this command takes no other argument." if rest else None


def paths_only(rest: list[str]) -> str | None:
    """Allow paths, refuse every flag."""
    flags = [word for word in rest if word.startswith("-")]
    return f"'{flags[0]}': no flag is allowed here, only paths." if flags else None


def git_args(rest: list[str]) -> str | None:
    """Allow git read options, except those that write files or run programs."""
    for word in rest:
        name = word.split("=", 1)[0]
        if name.startswith("--") and len(name) > 3:
            if any(flag.startswith(name) for flag in GIT_FORBIDDEN):
                return f"'{word}' can write files or run programs."
    return None


def pytest_args(rest: list[str]) -> str | None:
    """Allow test paths under tests/, `-k <expression>` and a few reporting flags."""
    words = iter(rest)
    for word in words:
        if word == "-k":
            expression = next(words, "")
            if not expression or expression.startswith("-"):
                return "'-k' needs an expression."
        elif word.startswith("-"):
            if word not in PYTEST_FLAGS:
                return f"'{word}' is not allowed (allowed: -k, {', '.join(sorted(PYTEST_FLAGS))})."
        elif not (word == "tests" or word.startswith("tests/")) or ".." in word.split("/"):
            return f"'{word}': tests must be under tests/."
    return None


@dataclass(frozen=True)
class Rule:
    """An allowed command: its first words, then the check on the words that follow."""

    prefix: Prefix
    check: ArgsCheck = no_args


GIT_READ = tuple(Rule(("git", sub), git_args) for sub in ("diff", "log", "status", "show"))
START_DB = Rule(("docker", "compose", "up", "-d", "db"))
UV_RUN = ("uv", "run")
# The lock file as pinned requirements, for pip-audit; --frozen keeps uv.lock untouched
PIP_AUDIT_EXPORT = (
    *("uv", "export", "--frozen", "--format", "requirements-txt"),
    *("--no-emit-project", "--quiet"),
)

RULES: dict[str, tuple[Rule, ...]] = {
    "reviewer": GIT_READ,
    "security": (
        *GIT_READ,
        Rule(PIP_AUDIT_EXPORT),
        Rule(("uvx", "pip-audit", "--disable-pip", "-r", "/dev/stdin")),
    ),
    "tester": (
        *GIT_READ,
        START_DB,
        Rule((*UV_RUN, "pytest"), pytest_args),
        Rule((*UV_RUN, "mypy"), paths_only),
        Rule((*UV_RUN, "ruff", "check"), paths_only),
        Rule((*UV_RUN, "ruff", "format", "--check"), paths_only),
        Rule((*UV_RUN, "ruff", "format", "--diff"), paths_only),
    ),
    "design": (
        *GIT_READ,
        START_DB,
        Rule((*UV_RUN, "pytest")),
        Rule(
            (
                "DJANGO_SETTINGS_MODULE=config.settings_test",
                *UV_RUN,
                "manage.py",
                "tailwind",
                "build",
            )
        ),
    ),
}


def block(agent: str, reason: str) -> NoReturn:
    """Print the reason and the agent's allowed commands, then block the tool call."""
    allowed = ", ".join(" ".join(rule.prefix) for rule in RULES[agent])
    print(
        f"Blocked by .claude/hooks/agent_bash_guard.py: {reason} "
        f"The {agent} agent may only run: {allowed}.",
        file=sys.stderr,
    )
    sys.exit(2)


def strip_git_options(words: list[str], cwd: Path, project: Path) -> list[str]:
    """Drop git's leading `--no-pager` and `-C <dir>` options when git ends up in the project."""
    rest, folder, moved = words[1:], cwd, False
    while rest:
        if rest[0] == "--no-pager":
            rest = rest[1:]
        elif rest[0] == "-C" and len(rest) > 1 and not rest[1].startswith("~"):
            try:  # each -C is relative to the previous one, as git reads them
                folder = (folder / rest[1]).resolve()
            except (OSError, ValueError, RuntimeError):
                return words
            rest, moved = rest[2:], True
        else:
            break
    return words if moved and folder != project else ["git", *rest]


def check_simple_command(agent: str, words: list[str], cwd: Path, project: Path) -> None:
    """Block a simple command unless an allowed rule matches it, arguments included."""
    if words[0] == "git":  # `git --no-pager -C <project> diff` is still `git diff`
        words = strip_git_options(words, cwd, project)
    refusal = f"'{' '.join(words)}' is not allowed."
    # Longest prefix first, so an exact command wins over a shorter one
    for rule in sorted(RULES[agent], key=lambda rule: -len(rule.prefix)):
        if tuple(words[: len(rule.prefix)]) == rule.prefix:
            reason = rule.check(words[len(rule.prefix) :])
            if reason is None:
                return
            refusal = reason
    block(agent, refusal)


def check(payload: dict[str, Any]) -> None:
    """Check every simple command of a Bash call made by a restricted agent."""
    agent = check_agent("agent_bash_guard.py", payload, RULES)
    if agent not in RULES:
        return
    cwd = Path(payload.get("cwd") or ".").resolve()
    project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or cwd).resolve()
    command = payload.get("tool_input", {}).get("command", "")
    found = [sign for sign in SHELL_REWRITES if sign in command]
    if found:
        block(agent, f"'{found[0]}' is not allowed (expansions, substitutions and globs).")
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
                check_simple_command(agent, words, cwd, project)
            words = []
        else:
            words.append(token)


if __name__ == "__main__":
    run_hook("agent_bash_guard.py", check)
