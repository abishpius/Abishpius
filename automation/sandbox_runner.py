"""Run article examples in a locked-down container. Without the image, nothing is executed."""
from __future__ import annotations

import shutil
import subprocess
import uuid

from .common import log

IMAGE = "blog-sandbox"
MAX_OUTPUT = 2000


def available() -> bool:
    if not shutil.which("docker"):
        return False
    try:
        return subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True, timeout=20).returncode == 0
    except (subprocess.SubprocessError, OSError):
        return False


def run_python(code: str, timeout: int = 60) -> tuple[bool, str]:
    """Return (succeeded, combined output). The code gets no network, secrets or writable host files."""
    name = f"blog-{uuid.uuid4().hex[:12]}"
    command = ["docker", "run", "--rm", "-i", "--name", name, "--network", "none", "--read-only",
               "--tmpfs", "/tmp:size=64m", "--memory", "1g", "--cpus", "2", "--pids-limit", "128",
               "--cap-drop", "ALL", "--security-opt", "no-new-privileges", IMAGE, "python", "-I", "-"]
    try:
        # `docker run` does not forward this process's environment to the container.
        done = subprocess.run(command, input=code.encode(), capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        subprocess.run(["docker", "kill", name], capture_output=True, timeout=20)
        return False, f"timed out after {timeout}s"
    if done.returncode:
        log.info("sandboxed example failed with exit code %d", done.returncode)
        return False, done.stderr.decode("utf-8", "replace")[-MAX_OUTPUT:]
    return True, done.stdout.decode("utf-8", "replace")[:MAX_OUTPUT]
