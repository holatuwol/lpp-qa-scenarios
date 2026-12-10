#!/usr/bin/env python3
"""Make Playwright (playwright-core + Chromium) available to .mjs scenarios.

Usage:
    setup_browser.py [--check] [--install]

Looks for playwright-core in SKILL_DIR/node_modules. When it is missing, copies the
newest playwright-core found in the yarn or npm caches (offline). With --install it
runs "npm install playwright-core" into SKILL_DIR instead (needs the network; ask the
user first). Then launches headless Chromium once to prove it works.

Exit codes: 0 ready, 1 not ready (the message says what to do).
Standard library only.
"""

import argparse
import glob
import os
import re
import shutil
import subprocess
import sys

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TARGET = os.path.join(SKILL_DIR, "node_modules", "playwright-core")

SMOKE = """
const { chromium } = await import('playwright-core');
const b = await chromium.launch();
const v = b.version();
await b.close();
console.log('chromium ' + v);
"""


def version_key(path):
    m = re.search(r"playwright-core-(\d+)\.(\d+)\.(\d+)", path)
    return tuple(int(x) for x in m.groups()) if m else (0, 0, 0)


def cached_copies():
    home = os.path.expanduser("~")
    patterns = [
        f"{home}/.cache/yarn/v*/npm-playwright-core-*/node_modules/playwright-core",
        f"{home}/.npm/_npx/*/node_modules/playwright-core",
        f"{home}/.local/share/pnpm/store/*/node_modules/playwright-core",
    ]
    found = []
    for p in patterns:
        found += [x for x in glob.glob(p) if os.path.isfile(os.path.join(x, "package.json"))]
    return sorted(found, key=version_key, reverse=True)


def smoke():
    if not shutil.which("node"):
        return False, "node is not on PATH"
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", SMOKE],
        cwd=SKILL_DIR, capture_output=True, text=True, timeout=120,
    )
    out = (proc.stdout + proc.stderr).strip()
    return proc.returncode == 0, out.splitlines()[-1] if out else ""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="only report, change nothing")
    parser.add_argument("--install", action="store_true", help="npm install playwright-core (network)")
    args = parser.parse_args()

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
    if "Executable doesn't exist" in message or "browserType.launch" in message:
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
