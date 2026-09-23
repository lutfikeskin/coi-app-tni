"""PostToolUse hook: format and lint Python files Claude edits with the project's Ruff."""

import json
import subprocess
import sys

data = json.load(sys.stdin)
path = (data.get("tool_input") or {}).get("file_path", "")
if not path.endswith((".py", ".pyi")):
    sys.exit(0)

# sys.executable is the project venv interpreter, so the pinned Ruff runs.
ruff = [sys.executable, "-m", "ruff"]
result = subprocess.run(
    [*ruff, "check", "--fix", "--quiet", path], capture_output=True, text=True, check=False
)
subprocess.run([*ruff, "format", "--quiet", path], check=False)
if result.returncode != 0:
    # Exit code 2 feeds the remaining lint errors back to Claude.
    sys.stderr.write(result.stdout + result.stderr)
    sys.exit(2)
