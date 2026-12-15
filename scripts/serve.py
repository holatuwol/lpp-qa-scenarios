#!/usr/bin/env python3
"""Serve qa/journeys over HTTP with Caddy, Markdown rendered, so the reports can be browsed.

Usage:
    serve.py [--root qa/journeys] [--port 8090]   start, or report the one already running
    serve.py --stop [--root qa/journeys]          stop it
    serve.py --status [--root qa/journeys]

Uses a local `caddy` binary when there is one, otherwise the `caddy` Docker image. The
server listens on 127.0.0.1 only and mounts the folder read-only. One server per folder:
calling it again prints the running server's URL instead of starting another. When the
port is taken, the next free one is used.

run.py copies this file and its Caddy config (lib/caddy/) to qa/journeys/lib, so the
folder can be browsed without the skill: python3 -I qa/journeys/lib/serve.py
(from the repository root; --root defaults to qa/journeys).

Prints `@@SERVE <url> <how>` (how: docker or binary), `@@SERVE_STOPPED`, or
`@@SERVE_UNAVAILABLE <reason>`.
Exit codes: 0 serving (or stopped), 1 could not start.
Standard library only.
"""

import argparse
import hashlib
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(HERE)
# The copy in qa/journeys/lib (run.py makes it) has its Caddy config next to it; the skill's
# own copy uses assets/caddy.
CADDY_DIR = os.path.join(HERE, "caddy")
if not os.path.isfile(os.path.join(CADDY_DIR, "Caddyfile")):
    CADDY_DIR = os.path.join(SKILL_DIR, "assets", "caddy")
STATE_DIR = os.path.join(os.path.expanduser("~"), ".cache", "lpp-qa-scenarios")
IMAGE = "caddy:2"


def ident(root):
    return "lpp-qa-journeys-" + hashlib.sha1(root.encode()).hexdigest()[:10]


def state_file(root):
    return os.path.join(STATE_DIR, ident(root) + ".json")


def port_free(port):
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def responds(url, timeout=1.0):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status == 200
    except OSError:
        return False


def wait_until_up(url, seconds=30):
    deadline = time.time() + seconds
    while time.time() < deadline:
        if responds(url):
            return True
        time.sleep(0.5)
    return False


def docker(*args, check=False):
    return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=300, check=check)


def docker_ok():
    if not shutil.which("docker"):
        return False
    try:
        return docker("info", "--format", "{{.ServerVersion}}").returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def running(root):
    """Return the saved state of this folder's server when it still answers, else None."""
    path = state_file(root)
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8") as f:
        state = json.load(f)
    if responds(state["url"]):
        return state
    stop(root, quiet=True)
    return None


def start_docker(root, port):
    name = ident(root)
    docker("rm", "-f", name)
    proc = docker(
        "run", "-d", "--rm", "--name", name,
        "-p", f"127.0.0.1:{port}:80",
        "-v", f"{root}:/srv:ro",
        "-v", f"{CADDY_DIR}:/etc/caddy:ro",
        "--label", f"lpp-qa-scenarios.root={root}",
        IMAGE,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip()[-400:])
    return {"how": "docker", "container": name}


def start_binary(root, port):
    os.makedirs(STATE_DIR, exist_ok=True)
    env = dict(os.environ, JOURNEYS=root, RENDER=CADDY_DIR, BIND="127.0.0.1", PORT=str(port))
    log = open(os.path.join(STATE_DIR, ident(root) + ".log"), "ab")
    proc = subprocess.Popen(
        ["caddy", "run", "--config", os.path.join(CADDY_DIR, "Caddyfile"), "--adapter", "caddyfile"],
        env=env, stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True,
    )
    return {"how": "binary", "pid": proc.pid}


def start(root, port):
    state = running(root)
    if state:
        print(f"@@SERVE {state['url']} {state['how']} (already running)")
        return 0
    while not port_free(port):
        port += 1
    url = f"http://127.0.0.1:{port}/"
    try:
        if shutil.which("caddy"):
            info = start_binary(root, port)
        elif docker_ok():
            info = start_docker(root, port)
        else:
            print("@@SERVE_UNAVAILABLE neither a caddy binary nor a working Docker was found")
            return 1
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as e:
        print(f"@@SERVE_UNAVAILABLE {e}")
        return 1
    state = dict(info, url=url, root=root, port=port)
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(state_file(root), "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
    if not wait_until_up(url):
        stop(root, quiet=True)
        print(f"@@SERVE_UNAVAILABLE caddy did not answer on {url}")
        return 1
    print(f"@@SERVE {url} {info['how']}")
    return 0


def stop(root, quiet=False):
    path = state_file(root)
    state = None
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            state = json.load(f)
        os.remove(path)
    if state and state.get("how") == "binary":
        try:
            os.killpg(state["pid"], signal.SIGTERM)
        except OSError:
            pass
    if docker_ok():
        docker("rm", "-f", ident(root))
    if not quiet:
        print("@@SERVE_STOPPED")
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default="qa/journeys")
    parser.add_argument("--port", type=int, default=int(os.environ.get("JOURNEYS_PORT", "8090")))
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--stop", action="store_true")
    group.add_argument("--status", action="store_true")
    args = parser.parse_args()

    root = os.path.realpath(args.root)
    if args.stop:
        return stop(root)
    if args.status:
        state = running(root)
        print(f"@@SERVE {state['url']} {state['how']}" if state else "@@SERVE_STOPPED")
        return 0
    if not os.path.isdir(root):
        print(f"@@SERVE_UNAVAILABLE {args.root} does not exist yet")
        return 1
    return start(root, args.port)


if __name__ == "__main__":
    sys.exit(main())
