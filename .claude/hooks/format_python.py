"""PostToolUse hook on Edit|Write: run ruff format and ruff check --fix on a changed .py file.

Claude Code sends the tool call as JSON on stdin. The file is already written when this runs.
If ruff leaves errors it cannot fix, exit code 2 shows them to Claude so it fixes them.
"""

import json
import os
import subprocess
import sys
from pathlib import Path


def run_ruff(args: list[str], project: Path) -> subprocess.CompletedProcess[str]:
    """Run a ruff command through uv from the project directory."""
    return subprocess.run(
        ["uv", "run", "ruff", *args],
        cwd=project,
        capture_output=True,
        text=True,
        check=False,
    )


def main() -> None:
    """Format and lint the edited file when it is a Python file inside the project."""
    payload = json.load(sys.stdin)
    file_path = payload.get("tool_input", {}).get("file_path", "")
    project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or payload.get("cwd") or ".").resolve()
    path = Path(file_path).resolve()
    if path.suffix != ".py" or not path.is_file() or not path.is_relative_to(project):
        return
    run_ruff(["format", str(path)], project)
    result = run_ruff(["check", "--fix", str(path)], project)
    if result.returncode != 0:
        print(f"ruff found errors it cannot fix in {path}:\n{result.stdout}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
