"""PreToolUse hook on Bash: block pushes to main, pushes from main and force pushes.

Claude Code sends the tool call as JSON on stdin. Exit code 2 blocks the call and shows
stderr to Claude; exit code 0 lets it run.
"""

import json
import re
import shlex
import subprocess
import sys
from typing import NoReturn

PROTECTED = "main"
FORCE_FLAGS = {"--force", "--force-with-lease", "--force-if-includes", "--mirror"}
# git options that take a value as the next word, before the subcommand
GIT_OPTS_WITH_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace"}


def block(reason: str) -> NoReturn:
    """Print the reason for Claude and block the tool call."""
    print(f"Blocked by .claude/hooks/guard_push.py: {reason}", file=sys.stderr)
    sys.exit(2)


def split_commands(command: str) -> list[list[str]]:
    """Split a shell command line into the words of each simple command."""
    # A newline separates commands for bash, but shlex would read it as a space
    lexer = shlex.shlex(command.replace("\n", ";"), posix=True, punctuation_chars=";&|")
    lexer.whitespace_split = True
    lexer.commenters = ""
    commands: list[list[str]] = [[]]
    for token in lexer:
        if token and set(token) <= set(";&|"):
            commands.append([])
        else:
            commands[-1].append(token)
    return [words for words in commands if words]


def push_args(words: list[str]) -> tuple[list[str], str | None] | None:
    """Return the push arguments and the -C directory if the words are a git push."""
    if "git" not in words:
        return None
    i = words.index("git") + 1
    directory = None
    while i < len(words) and words[i].startswith("-"):
        if words[i] == "-C" and i + 1 < len(words):
            directory = words[i + 1]
        i += 2 if words[i] in GIT_OPTS_WITH_VALUE else 1
    if i < len(words) and words[i] == "push":
        return words[i + 1 :], directory
    return None


def current_branch(cwd: str) -> str:
    """Return the branch checked out in cwd, or an empty string if it cannot be read."""
    result = subprocess.run(
        ["git", "-C", cwd, "rev-parse", "--abbrev-ref", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip()


def targets_main(arg: str) -> bool:
    """Tell whether a push refspec writes to the protected branch."""
    destination = arg.lstrip("+").split(":")[-1]
    return destination in {PROTECTED, f"refs/heads/{PROTECTED}"}


def check(args: list[str], cwd: str) -> None:
    """Block the push if it forces, targets main, pushes everything, or runs on main."""
    for arg in args:
        is_short_force = re.fullmatch(r"-[a-zA-Z]*f[a-zA-Z]*", arg) is not None
        if arg in FORCE_FLAGS or arg.startswith("--force") or is_short_force:
            block(f"force push ({arg}) is not allowed. Push normally, or ask the user.")
        if arg.startswith("+"):
            block(f"'{arg}' is a forced refspec. Push without the leading '+'.")
        if arg == "--all":
            block("'git push --all' would also push main. Push your feature branch only.")
        if targets_main(arg):
            block("pushing to main is not allowed. Push a feature branch and open a PR.")
    if current_branch(cwd) == PROTECTED:
        block("the current branch is main. Create a branch first (git switch -c feature/<name>).")


def main() -> None:
    """Read the tool call from stdin and check every git push in its command."""
    payload = json.load(sys.stdin)
    command = payload.get("tool_input", {}).get("command", "")
    cwd = payload.get("cwd") or "."
    if "push" not in command:
        return
    try:
        commands = split_commands(command)
    except ValueError:
        # Unbalanced quotes: we cannot parse it, so we refuse any push in it
        if re.search(r"\bgit\b.*\bpush\b", command):
            block("could not parse this command safely. Write the git push on its own.")
        return
    for words in commands:
        found = push_args(words)
        if found is not None:
            args, directory = found
            check(args, directory or cwd)


if __name__ == "__main__":
    main()
