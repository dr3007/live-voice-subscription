"""Use Hermes's native runtime-command builder, then replace this process."""
import os
from pathlib import Path
import sys

home = Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes")
root = Path(os.environ.get("HERMES_AGENT_ROOT") or home / "hermes-agent")
helper = Path(__file__).resolve().with_name("credential_ipc.py")
sys.path.insert(0, str(root))
from hermes_cli._launchers import runtime_command

# Native bootstrap selects AND leases the current dependency generation.
# Its store interpreter is resolved afresh instead of pinning an install version.
command = runtime_command(
    root, args=sys.argv[1:],
    code=f"runpy.run_path({str(helper)!r}, run_name='__main__')",
    home=str(home),
)
os.execvpe(command[0], command, os.environ)
