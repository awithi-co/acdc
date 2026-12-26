"""Keep unsupported hosts, missing prerequisites and runtime errors out of CLI hook failures.

This entry point intentionally uses only older Python syntax and the standard
library so version/platform checks run before importing the runtime.
"""

import json
import runpy
from pathlib import Path
import shutil
import sys


def main():
    if sys.platform not in ("linux", "darwin", "win32") or sys.version_info < (3, 11):
        reason = "CLI collaboration requires Linux, macOS or Windows and Python 3.11+; recall skills remain available."
    elif shutil.which("uv") is None:
        reason = "Install uv and reopen this session to enable CLI collaboration."
    else:
        try:
            runpy.run_path(str(Path(__file__).with_name("session.py")), run_name="__main__")
            return 0
        except (OSError, ValueError) as error:
            reason = "This session cannot collaborate. " + str(error)
    # Claude Code drops the stderr and exit code of background hooks and shows a
    # systemMessage only from foreground ones, so SessionStart alone tells the user.
    print("ACDC: " + reason, file=sys.stderr)
    if len(sys.argv) > 1 and sys.argv[1] == "start":
        print(json.dumps({"systemMessage": "ACDC: " + reason}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
