#!/usr/bin/env python3
"""Make Playwright (playwright-core + Chromium) available to .mjs scenarios.

Usage:
    setup_browser.py [--check] [--install]

Looks for playwright-core in SKILL_DIR/node_modules. When it is missing, copies the
newest playwright-core found in the yarn or npm caches (offline). With --install it
runs "npm install playwright-core" into SKILL_DIR instead (needs the network; ask the
user first). Then launches headless Chromium once to prove it works.

In the runtime copy in qa/journeys/lib (run.py makes it, with a package.json pinning
playwright-core), it installs instead, without asking: playwright-core at the pinned
version into lib/node_modules (npm), then the Chromium build it expects (Playwright's
own download, into its per-machine cache), and writes node_modules/.lr-browser-ready.
lib/browser/lr.mjs runs it on its own when that marker is missing, so a clone of the
repository needs nothing installed by hand. LR_NO_AUTO_INSTALL=1 turns that off.

Prints "@@SETUP <what>" lines, then BROWSER_READY or BROWSER_UNAVAILABLE.
Exit codes: 0 ready, 1 not ready (the message says what to do).
Standard library only.
"""

import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(HERE)
# The runtime copy (qa/journeys/lib) installs into itself, from its package.json.
LIB_MODE = os.path.isfile(os.path.join(HERE, "package.json")) and os.path.isfile(os.path.join(HERE, "liferay.py"))
ROOT = HERE if LIB_MODE else SKILL_DIR
TARGET = os.path.join(ROOT, "node_modules", "playwright-core")
MARKER = os.path.join(ROOT, "node_modules", ".lr-browser-ready")

SMOKE = """
const { chromium } = await import('playwright-core');
const b = await chromium.launch();
const v = b.version();
await b.close();
console.log('chromium ' + v);
"""


def read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def pinned_version():
    return read_json(os.path.join(ROOT, "package.json")).get("dependencies", {}).get("playwright-core")


def installed_version():
    return read_json(os.path.join(TARGET, "package.json")).get("version")


def ready():
    """The runtime copy is set up: the marker names the pinned version."""
    try:
        with open(MARKER, encoding="utf-8") as f:
            return f.read().strip() == (pinned_version() or "")
    except OSError:
        return False


def install_lib():
    """Install the pinned playwright-core and its Chromium into the runtime copy. Returns 0 or 1."""
    pin = pinned_version()
    if not pin:
        print("BROWSER_UNAVAILABLE: package.json pins no playwright-core version")
        return 1
    if installed_version() != pin:
        npm = shutil.which("npm")
        if not npm:
            print("BROWSER_UNAVAILABLE: npm is not on PATH; install Node.js (it comes with npm) and run again")
            return 1
        print(f"@@SETUP installing playwright-core {pin} into {os.path.dirname(TARGET)}", flush=True)
        proc = subprocess.run(
            [npm, "install", "--prefix", ROOT, "--no-package-lock", "--no-audit", "--no-fund", "--omit=dev"],
            capture_output=True, text=True,
        )
        if proc.returncode != 0 or installed_version() != pin:
            print(f"BROWSER_UNAVAILABLE: npm install failed: {(proc.stdout + proc.stderr).strip()[-600:]}")
            return 1
    ok, message = smoke()
    if not ok and missing_browser(message):
        print("@@SETUP downloading the Chromium build playwright-core expects (once per machine; several hundred MB on disk)", flush=True)
        proc = download_chromium()
        if proc.returncode != 0:
            print(f"BROWSER_UNAVAILABLE: Chromium download failed: {(proc.stdout + proc.stderr).strip()[-600:]}")
            return 1
        ok, message = smoke()
    if not ok:
        print(f"BROWSER_UNAVAILABLE: {message}")
        if "shared libraries" in message or "missing dependencies" in message.lower():
            print(f"  Chromium needs system libraries: node {TARGET}/cli.js install-deps chromium (needs root; ask the user)")
        return 1
    with open(MARKER, "w", encoding="utf-8") as f:
        f.write(pin)
    print(f"BROWSER_READY {message}")
    return 0


def download_chromium():
    """node cli.js install chromium. A playwright-core older than the OS (a newer Ubuntu than it
    lists) refuses to download; then retry as the newest Ubuntu it supports, Playwright's own
    PLAYWRIGHT_HOST_PLATFORM_OVERRIDE, which smoke() and lr.mjs then need too (see platform_env)."""
    command = ["node", os.path.join(TARGET, "cli.js"), "install", "chromium"]
    proc = subprocess.run(command, capture_output=True, text=True)
    unsupported = re.search(r"does not support chromium on ubuntu[\d.]+-(\w+)", proc.stdout + proc.stderr)
    if proc.returncode == 0 or not unsupported or os.environ.get("PLAYWRIGHT_HOST_PLATFORM_OVERRIDE"):
        return proc
    platform = f"ubuntu24.04-{unsupported.group(1)}"
    print(f"@@SETUP this playwright-core does not know this Ubuntu release; using its {platform} build", flush=True)
    proc = subprocess.run(command, capture_output=True, text=True, env=dict(os.environ, PLAYWRIGHT_HOST_PLATFORM_OVERRIDE=platform))
    if proc.returncode == 0:
        os.environ["PLAYWRIGHT_HOST_PLATFORM_OVERRIDE"] = platform
        with open(os.path.join(ROOT, "node_modules", ".lr-host-platform"), "w", encoding="utf-8") as f:
            f.write(platform)
    return proc


def missing_browser(message):
    return "Executable doesn't exist" in message or "browserType.launch" in message


def version_key(path):
    m = re.search(r"playwright-core-(\d+)\.(\d+)\.(\d+)", path)
    if m:
        return tuple(int(x) for x in m.groups())
    v = re.match(r"(\d+)\.(\d+)\.(\d+)", read_json(os.path.join(path, "package.json")).get("version", ""))
    return tuple(int(x) for x in v.groups()) if v else (0, 0, 0)


def cached_copies():
    home = os.path.expanduser("~")
    patterns = [
        f"{home}/.cache/yarn/v*/npm-playwright-core-*/node_modules/playwright-core",
        f"{home}/.npm/_npx/*/node_modules/playwright-core",
        f"{home}/.local/share/pnpm/store/*/node_modules/playwright-core",
        # the runtime copy of the repository the skill runs in (installed on first browser use)
        os.path.join(os.getcwd(), "qa", "journeys", "lib", "node_modules", "playwright-core"),
    ]
    found = []
    for p in patterns:
        found += [x for x in glob.glob(p) if os.path.isfile(os.path.join(x, "package.json"))]
    return sorted(found, key=version_key, reverse=True)


def platform_env():
    """The environment with the host platform download_chromium() had to use, if any."""
    env = dict(os.environ)
    try:
        with open(os.path.join(ROOT, "node_modules", ".lr-host-platform"), encoding="utf-8") as f:
            env.setdefault("PLAYWRIGHT_HOST_PLATFORM_OVERRIDE", f.read().strip())
    except OSError:
        pass
    return env


def smoke():
    if not shutil.which("node"):
        return False, "node is not on PATH"
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", SMOKE],
        cwd=ROOT, capture_output=True, text=True, timeout=120, env=platform_env(),
    )
    out = (proc.stdout + proc.stderr).strip()
    if proc.returncode == 0:
        return True, out.splitlines()[-1] if out else ""
    # Node ends a crash with its version; the error itself is the line naming it.
    lines = [x.strip() for x in out.splitlines() if x.strip()]
    errors = [x for x in lines if "Error" in x or "doesn't exist" in x or "error while loading" in x]
    return False, (errors[0] if errors else (lines[-1] if lines else "node failed"))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="only report, change nothing")
    parser.add_argument("--install", action="store_true", help="npm install playwright-core (network)")
    args = parser.parse_args()

    if LIB_MODE and not args.check:
        if os.environ.get("LR_NO_AUTO_INSTALL") == "1" and not ready():
            print("BROWSER_UNAVAILABLE: not set up, and LR_NO_AUTO_INSTALL=1")
            return 1
        return 0 if ready() and installed_version() == pinned_version() else install_lib()

    if not os.path.isdir(TARGET) and not args.check:
        if args.install:
            subprocess.run(["npm", "install", "--prefix", SKILL_DIR, "--no-save", "playwright-core"], check=False)
        else:
            copies = cached_copies()
            if copies:
                os.makedirs(os.path.dirname(TARGET), exist_ok=True)
                shutil.copytree(copies[0], TARGET)
                print(f"copied {copies[0]}")

    if not os.path.isdir(TARGET):
        print("BROWSER_UNAVAILABLE: playwright-core not found. Run setup_browser.py --install (needs npm and the network).")
        return 1

    ok, message = smoke()
    if ok:
        print(f"BROWSER_READY {message}")
        return 0
    if missing_browser(message):
        print(
            "BROWSER_UNAVAILABLE: Chromium for this playwright-core is not downloaded. Run:\n"
            f"  node {TARGET}/cli.js install chromium\n"
            f"({message})"
        )
    else:
        print(f"BROWSER_UNAVAILABLE: {message}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
