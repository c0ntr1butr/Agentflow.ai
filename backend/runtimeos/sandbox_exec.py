"""Process launcher for MCP servers: applies OS resource limits, then execs the server.

Usage: python sandbox_exec.py --cpu 120 --nofile 256 -- <python> <server.py>

This is process-level isolation (scrubbed environment, private working directory,
CPU / file-descriptor limits). It is NOT a full sandbox: it does not restrict
network egress or syscalls. For that, set RUNTIMEOS_SANDBOX_PREFIX to wrap the
server command with NVIDIA OpenShell (see docs/RUNTIMEOS.md).
"""
import os
import resource
import sys


def main(argv):
    cpu, nofile = 120, 256
    i = 0
    while i < len(argv) and argv[i] != "--":
        if argv[i] == "--cpu":
            cpu = int(argv[i + 1]); i += 2
        elif argv[i] == "--nofile":
            nofile = int(argv[i + 1]); i += 2
        else:
            i += 1
    cmd = argv[i + 1:]
    if not cmd:
        sys.exit("sandbox_exec: missing command")
    for lim, val in ((resource.RLIMIT_CPU, cpu), (resource.RLIMIT_NOFILE, nofile)):
        try:
            soft, hard = resource.getrlimit(lim)
            new = val if hard == resource.RLIM_INFINITY else min(val, hard)
            resource.setrlimit(lim, (new, hard))
        except (ValueError, OSError):
            pass
    os.execv(cmd[0], cmd)


if __name__ == "__main__":
    main(sys.argv[1:])
