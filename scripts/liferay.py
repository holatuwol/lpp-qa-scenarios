"""Shared client for a local Liferay portal, used by the runner and by .py scenarios.

Channels:
    Portal.groovy(script, args)   Server Administration script console (as the admin session)
    Portal.rest(method, path, ...) headless REST under /o/ (HTTP Basic auth, any user)
    Portal.jsonws(path, **params)  legacy JSON web services under /api/jsonws (Basic auth)
    Portal.fetch(path)             GET a page with the signed-in admin session (cookies)
    Portal.server_admin_info()     version and hotfixes, as System Administration shows them
    browser(script, **env)         run a Playwright .mjs scenario part (scripts/browser/lr.mjs)

Every request is traced while LR_TRACE names a file (run.py sets it): see traces.py.

Scenario helpers (same output protocol as the Groovy template):
    with Scenario("LPP-12345") as s:
        s.step("1.1 Enable Publications")
        s.check("images load", True, ok)
    prints @@CHECK lines and exactly one @@RESULT line.

Standard library only.
"""

import base64
import html
import http.cookiejar
import json
import os
import re
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import traces  # noqa: E402

traces.install()

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(SCRIPTS_DIR)

LOGIN_PORTLET = "com_liferay_login_web_portlet_LoginPortlet"
SERVER_ADMIN_PORTLET = "com_liferay_server_admin_web_portlet_ServerAdminPortlet"

PRE_START = re.compile(r"<pre[^>]*>")


class PortalUnavailable(Exception):
    pass


class ConsoleDisabled(Exception):
    pass


def env_settings():
    return (
        os.environ.get("LIFERAY_URL", "http://localhost:8080"),
        os.environ.get("LIFERAY_USER", "test@liferay.com"),
        os.environ.get("LIFERAY_PASSWORD", "test"),
    )


def is_local(url):
    host = urllib.parse.urlparse(url).hostname or ""
    return host in ("localhost", "127.0.0.1", "::1") or host.endswith(".localhost")


class Portal:
    def __init__(self, url=None, user=None, password=None, timeout=600):
        d_url, d_user, d_password = env_settings()
        self.url = (url or d_url).rstrip("/")
        self.user = user or d_user
        self.password = password or d_password
        self.timeout = timeout
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
        )
        self.signed_in = False

    # ---- session (cookie) requests -------------------------------------------------

    def _request(self, path, data=None):
        body = urllib.parse.urlencode(data).encode("utf-8") if data else None
        request = urllib.request.Request(self.url + path, data=body)
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                return response.geturl(), response.read().decode("utf-8", "replace")
        except (urllib.error.URLError, OSError) as e:
            if isinstance(e, urllib.error.HTTPError):
                return e.geturl(), e.read().decode("utf-8", "replace")
            raise PortalUnavailable(f"{self.url}: {e}") from e

    @staticmethod
    def _auth_token(page):
        # Older portals: Liferay.authToken = '...'; newer ones (2025.q4+): authToken: '...' inside the Liferay object.
        match = re.search(r"Liferay\.authToken\s*=\s*['\"]([^'\"]+)['\"]", page) or re.search(
            r"\bauthToken\s*:\s*['\"]([^'\"]+)['\"]", page
        )
        return match.group(1) if match else None

    def login(self):
        if self.signed_in:
            return self
        _, page = self._request("/c/portal/login")
        token = self._auth_token(page)
        if not token:
            raise PortalUnavailable("No Liferay.authToken on the sign-in page.")
        ns = f"_{LOGIN_PORTLET}_"
        query = urllib.parse.urlencode(
            {
                "p_p_id": LOGIN_PORTLET,
                "p_p_lifecycle": "1",
                "p_p_state": "normal",
                "p_p_mode": "view",
                f"{ns}javax.portlet.action": "/login/login",
                f"{ns}jakarta.portlet.action": "/login/login",  # Jakarta portlets (2025.q4+)
                "p_auth": token,
            }
        )
        self._request(
            f"/web/guest/home?{query}",
            {f"{ns}login": self.user, f"{ns}password": self.password},
        )
        _, page = self._request(self._console_path())
        if f"_{SERVER_ADMIN_PORTLET}_script" not in page and "allowScriptContentToBeExecutedOrIncluded" not in page:
            raise PortalUnavailable(
                f"Signed in as {self.user}, but the script console did not load. "
                "Check the credentials and that the user is an administrator."
            )
        self.signed_in = True
        return self

    def fetch(self, path):
        """GET a portal path with the admin session. Returns (status, bytes)."""
        self.login()
        try:
            with self.opener.open(self.url + path, timeout=self.timeout) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()
        except (urllib.error.URLError, OSError) as e:
            raise PortalUnavailable(f"{self.url}: {e}") from e

    # ---- Groovy script console ------------------------------------------------------

    @staticmethod
    def _render_query():
        ns = f"_{SERVER_ADMIN_PORTLET}_"
        return {
            "p_p_id": SERVER_ADMIN_PORTLET,
            "p_p_lifecycle": "0",
            "p_p_state": "maximized",
            "p_p_mode": "view",
            f"{ns}mvcRenderCommandName": "/server_admin/view",
            f"{ns}tabs1": "script",
        }

    def _console_path(self):
        return "/group/control_panel/manage?" + urllib.parse.urlencode(self._render_query())

    def groovy(self, script, args=None, bindings=None):
        """Run Groovy in the script console. Returns (ok, output_text).

        args (a JSON-serializable dict) is made available to the script as ARGS.
        bindings ({name: JSON value}) become binding variables, which a script can test
        with binding.hasVariable("NAME"); the runner passes CLEANUP_MODE this way.
        """
        self.login()

        def literal(value):
            payload = json.dumps(value).replace("\\", "\\\\").replace("'''", "\\'\\'\\'")
            return "new groovy.json.JsonSlurper().parseText('''" + payload + "''')"

        injected = []
        if args is not None:
            injected.append("def ARGS = " + literal(args))
        for name, value in (bindings or {}).items():
            injected.append(f"{name} = " + literal({"v": value}) + ".v")
        if injected:
            lines = script.split("\n")
            imports = [i for i, l in enumerate(lines) if re.match(r"\s*import\s", l)]
            at = imports[-1] + 1 if imports else 0
            script = "\n".join(lines[:at] + injected + lines[at:])
        _, page = self._request(self._console_path())
        if "allowScriptContentToBeExecutedOrIncluded" in page or (
            f"_{SERVER_ADMIN_PORTLET}_script" not in page
        ):
            raise ConsoleDisabled(
                "The script console is not available. Enable it in Control Panel > "
                "System Settings > Script Management."
            )
        token = self._auth_token(page)
        ns = f"_{SERVER_ADMIN_PORTLET}_"
        query = urllib.parse.urlencode(
            {
                "p_p_id": SERVER_ADMIN_PORTLET,
                "p_p_lifecycle": "1",
                "p_p_state": "maximized",
                "p_p_mode": "view",
                f"{ns}javax.portlet.action": "/server_admin/edit_server",
                f"{ns}jakarta.portlet.action": "/server_admin/edit_server",  # Jakarta portlets (2025.q4+)
                "p_auth": token,
            }
        )
        _, page = self._request(
            # /en/: the console page is rendered in the session language, and parse_console looks for the
            # English "Output" label; a script that loaded a localized URL (/ja/...) would otherwise lose its output.
            f"/en/group/control_panel/manage?{query}",
            {
                f"{ns}cmd": "runScript",
                f"{ns}language": "groovy",
                f"{ns}output": "text",
                f"{ns}redirect": self._console_path(),
                f"{ns}script": script,
            },
        )
        ok, text = parse_console(page)
        traces.record_output(text, "groovy")
        return ok, text

    def groovy_file(self, path, args=None):
        with open(path, encoding="utf-8") as f:
            return self.groovy(f.read(), args)

    # ---- headless REST and JSON-WS --------------------------------------------------

    def _basic(self, auth):
        user, password = auth or (self.user, self.password)
        return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()

    def rest(self, method, path, body=None, params=None, auth=None, headers=None, raw=False):
        """Call a headless endpoint. Returns (status, json-or-text).

        path is relative to the portal (e.g. "/o/headless-delivery/v1.0/sites/20117/structured-contents").
        auth=(email, password) calls as another user; default is the admin.
        """
        url = self.url + path
        if params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params, doseq=True)
        data = None
        hdrs = {"Accept": "application/json", "Authorization": self._basic(auth)}
        if body is not None:
            if isinstance(body, (bytes, bytearray)):
                data = bytes(body)
            else:
                data = json.dumps(body).encode("utf-8")
                hdrs["Content-Type"] = "application/json"
        hdrs.update(headers or {})
        request = urllib.request.Request(url, data=data, method=method.upper(), headers=hdrs)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                status, content = response.status, response.read()
        except urllib.error.HTTPError as e:
            status, content = e.code, e.read()
        except (urllib.error.URLError, OSError) as e:
            raise PortalUnavailable(f"{self.url}: {e}") from e
        if raw:
            return status, content
        text = content.decode("utf-8", "replace")
        try:
            return status, json.loads(text) if text.strip() else None
        except json.JSONDecodeError:
            return status, text

    def jsonws(self, path, auth=None, **params):
        """POST /api/jsonws/<path> (e.g. "group/get-group") with form params."""
        url = f"{self.url}/api/jsonws/{path.lstrip('/')}"
        request = urllib.request.Request(
            url,
            data=urllib.parse.urlencode(params).encode("utf-8"),
            headers={"Authorization": self._basic(auth)},
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                status, text = response.status, response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            status, text = e.code, e.read().decode("utf-8", "replace")
        except (urllib.error.URLError, OSError) as e:
            raise PortalUnavailable(f"{self.url}: {e}") from e
        try:
            return status, json.loads(text)
        except json.JSONDecodeError:
            return status, text

    # ---- portal facts and log ---------------------------------------------------------

    def server_admin_info(self):
        """Read the version and hotfix banner of Control Panel > System Administration.

        The Resources tab shows ReleaseInfo.getReleaseInfo() and, when patcher.properties
        lists any, the installed patches (hotfixes): what a support engineer quotes. Read
        through the admin session, so it works when the script console is disabled.
        Returns {"releaseInfo", "patches", "uptime", "text", "path"}, or {"error"}.
        """
        ns = f"_{SERVER_ADMIN_PORTLET}_"
        query = dict(self._render_query(), **{f"{ns}tabs1": "resources"})
        path = "/group/control_panel/manage?" + urllib.parse.urlencode(query)
        try:
            status, body = self.fetch(path)
        except PortalUnavailable as e:
            return {"error": str(e), "path": path}
        return dict(parse_server_admin(body.decode("utf-8", "replace"), status), path=path)

    def info(self):
        ok, text = self.groovy(INFO_GROOVY)
        if not ok:
            raise RuntimeError(text)
        return json.loads(text.strip().splitlines()[-1])

    def fingerprints(self, classes=(), jsps=()):
        """sha256 (12 chars) and origin of the running bytes of classes and module JSPs."""
        if not classes and not jsps:
            return {}
        ok, text = self.groovy(FINGERPRINT_GROOVY, {"classes": list(classes), "jsps": list(jsps)})
        if not ok:
            return {"error": text.strip()[-300:]}
        return json.loads(text.strip().splitlines()[-1])

    def log_mark(self):
        ok, text = self.groovy(LOG_MARK_GROOVY)
        if not ok:
            return None
        return json.loads(text.strip().splitlines()[-1])

    def log_since(self, mark, limit=400):
        """Return the ERROR/WARN entries (with their stack lines) logged since mark."""
        if not mark:
            return []
        ok, text = self.groovy(LOG_SINCE_GROOVY, {"mark": mark, "limit": limit})
        if not ok:
            return [f"(could not read the portal log: {text.strip()[:200]})"]
        return text.rstrip("\n").splitlines() if text.strip() else []


def parse_server_admin(page, status=200):
    """Parse the info alert of the System Administration Resources tab.

    Its markup is "<strong>Info</strong>: <release> [<strong>Patch</strong>: <a, b>]
    <strong>Uptime</strong>: <time>". The labels are translated, so fields are told
    apart by position: the patch field exists only when three labels are present.
    """
    match = re.search(r'<div class="alert alert-info">(.*?)</div>', page, re.S)
    if status != 200 or not match:
        return {"error": f"HTTP {status}: no info alert on the System Administration page"}
    parts = re.split(r"<strong>.*?</strong>\s*:", match.group(1), flags=re.S)[1:]
    values = [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", p))).strip() for p in parts]
    if len(values) < 2:
        return {"error": "unexpected System Administration markup", "text": values}
    patches = [p.strip() for p in values[1].split(",") if p.strip()] if len(values) > 2 else []
    return {
        "releaseInfo": values[0],
        "patches": patches,
        "uptime": values[-1],
        "text": " | ".join(values),
    }


def parse_console(page):
    """Return (ok, text) from the console page that follows the runScript action.

    EditServerMVCActionCommand._runScript stores the output only when the script ran
    without a ScriptingException, and script.jsp prints the "Output" label only when
    that output is not empty. So the label means success, and is checked first:
    error boxes elsewhere on the page (captcha, theme, other portlets) cannot be
    mistaken for the script's error. Without the label, the only <pre> left on the
    page is the ScriptingException's. Output has no size limit.
    """

    def pre_after(index):
        start = PRE_START.search(page, index)
        if not start:
            return None
        end = page.find("</pre>", start.end())
        if end < 0:
            return None
        return html.unescape(page[start.end():end])

    label = re.search(r"<b>\s*Output\s*</b>", page, re.I)
    if label:
        text = pre_after(label.end())
        if text is not None:
            return True, text
        return False, "The console printed an Output label but no readable <pre> block; check the portal log."
    alert = re.search(r'class="[^"]*alert-danger[^"]*"', page)
    if alert:
        text = pre_after(alert.start())
        if text is not None:
            return False, text
        return False, "The console reported an error without details; check the portal log."
    return True, ""


INFO_GROOVY = r"""
import com.liferay.portal.kernel.util.PropsUtil
import com.liferay.portal.kernel.util.ReleaseInfo
import com.liferay.portal.kernel.security.auth.CompanyThreadLocal
def m = [
	releaseInfo: ReleaseInfo.getReleaseInfo(),
	version: ReleaseInfo.getVersion(),
	buildNumber: ReleaseInfo.getBuildNumber(),
	groovy: GroovySystem.getVersion(),
	java: System.getProperty("java.version"),
	liferayHome: PropsUtil.get("liferay.home"),
	patches: { try { Class.forName("com.liferay.portal.kernel.patcher.PatcherValues").INSTALLED_PATCH_NAMES as List } catch (Throwable t) { [] } }(),
	companyId: CompanyThreadLocal.getCompanyId()
]
out.println(groovy.json.JsonOutput.toJson(m))
"""

FINGERPRINT_GROOVY = r"""
import com.liferay.portal.kernel.module.util.SystemBundleUtil
import com.liferay.portal.kernel.util.PortalClassLoaderUtil
import java.security.MessageDigest
def sha = { InputStream is ->
	try { MessageDigest.getInstance("SHA-256").digest(is.bytes).encodeHex().toString().take(12) } finally { is.close() }
}
def bundles = SystemBundleUtil.getBundleContext().getBundles()
def result = [:]
def find = { String key, String entry ->
	def url = key.endsWith(".jsp") || key.endsWith(".jspf") ? null : PortalClassLoaderUtil.getClassLoader().getResource(entry)
	if (url != null && !url.toString().contains("/osgi/")) { result[key] = [sha: sha(url.openStream()), from: "portal " + url.toString().replaceAll(".*/([^/]+[.]jar)!.*", '$1')]; return }
	def bsn = key.contains(":") ? key.split(":")[0] : null
	for (b in bundles) {
		if (bsn != null && b.getSymbolicName() != bsn) { continue }
		def e = b.getEntry(entry)
		if (e != null) { result[key] = [sha: sha(e.openStream()), from: b.getSymbolicName() + " " + b.getVersion() + " state=" + b.getState()]; return }
	}
	result[key] = [sha: null, from: "not found"]
}
ARGS.classes.each { c -> find(c, c.replace(".", "/") + ".class") }
ARGS.jsps.each { j -> find(j, "META-INF/resources" + (j.contains(":") ? j.split(":", 2)[1] : j)) }
out.println(groovy.json.JsonOutput.toJson(result))
"""

LOG_MARK_GROOVY = r"""
import com.liferay.portal.kernel.util.PropsUtil
def dir = new File(PropsUtil.get("liferay.home"), "logs")
def f = dir.listFiles().findAll { it.name ==~ /liferay\..*\.log/ }.sort { it.lastModified() }
def last = f ? f[-1] : null
out.println(groovy.json.JsonOutput.toJson([file: last?.absolutePath, size: last ? last.length() : 0]))
"""

LOG_SINCE_GROOVY = r"""
import com.liferay.portal.kernel.util.PropsUtil
def dir = new File(PropsUtil.get("liferay.home"), "logs")
def files = dir.listFiles().findAll { it.name ==~ /liferay\..*\.log/ }.sort { it.lastModified() }
def chunks = []
files.each { f ->
	long from = 0
	if (f.absolutePath == ARGS.mark.file) { from = ARGS.mark.size as long }
	else if (f.lastModified() < new File(ARGS.mark.file ?: f.absolutePath).lastModified()) { return }
	if (f.length() <= from) { return }
	def raf = new RandomAccessFile(f, "r")
	try {
		raf.seek(from)
		byte[] b = new byte[(int)(f.length() - from)]
		raf.readFully(b)
		chunks << new String(b, "UTF-8")
	} finally { raf.close() }
}
def lines = chunks.join("").split("\n") as List
def keep = []
boolean inEntry = false
lines.each { l ->
	if (l =~ /^\d{4}-\d{2}-\d{2} [\d:.]+ (ERROR|WARN) /) { inEntry = true; keep << l }
	else if (l =~ /^\d{4}-\d{2}-\d{2} [\d:.]+ \w+ /) { inEntry = false }
	else if (inEntry && l.trim()) { keep << l }
}
if (keep.size() > (ARGS.limit as int)) { keep = keep.take(ARGS.limit as int) + ["... (truncated)"] }
keep.each { out.println(it) }
"""


# ---- signatures: stable keys for comparing side signals across runs ------------------


def _norm(text):
    text = re.sub(r"qa-[\w-]+?-\d{10,}", "<run>", text)
    text = re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "<uuid>", text, flags=re.I)
    text = re.sub(r"\b[0-9a-f]{16,}\b", "<hex>", text, flags=re.I)
    text = re.sub(r"\d+", "#", text)
    return text.strip()[:240]


def log_signature(head):
    """'2026-.. ERROR [thread][Class:123] message' -> 'ERROR Class message' (normalized)."""
    m = re.match(r"^\S+ \S+ (\w+)\s+\[[^\]]*\]\[([\w$.]+)(?::\d+)?\]\s*(.*)$", head)
    if not m:
        return _norm(head)
    return f"{m.group(1)} {m.group(2)} {_norm(m.group(3))}"


def url_signature(url):
    parsed = urllib.parse.urlparse(url)
    return _norm(parsed.path)


def side_signals(text):
    """Collect normalized console, network and log signatures from a run's output."""
    console, net = set(), set()
    for m in re.finditer(r"^@@CONSOLE (\S+) (.*)$", text, re.M):
        console.add(f"{m.group(1)} {_norm(m.group(2))}")
    for m in re.finditer(r"^@@NET (\S+) (\S+) (\S+)", text, re.M):
        net.add(f"{m.group(1)} {m.group(2)} {url_signature(m.group(3))}")
    return sorted(console), sorted(net)


def checks_of(text):
    """{check name: PASS|FAIL}; a name checked several times keeps its worst result."""
    result = {}
    for m in re.finditer(r"^@@CHECK (PASS|FAIL) (.*?) expected=", text, re.M):
        name = _norm(m.group(2))
        if result.get(name) != "FAIL":
            result[name] = m.group(1)
    return result


# ---- browser bridge ------------------------------------------------------------------


def browser_env(portal=None, artifacts=None):
    url, user, password = env_settings()
    if portal:
        url, user, password = portal.url, portal.user, portal.password
    env = dict(os.environ)
    env.update(
        {
            "LIFERAY_URL": url,
            "LIFERAY_USER": user,
            "LIFERAY_PASSWORD": password,
            "LR_BROWSER_LIB": "file://" + os.path.join(SCRIPTS_DIR, "browser", "lr.mjs"),
        }
    )
    if artifacts:
        env["LR_ARTIFACTS"] = artifacts
    return env


def browser(script, portal=None, artifacts=None, timeout=600, **params):
    """Run a Playwright .mjs part from a .py scenario. Returns (exit_code, output).

    params are passed as the JSON env var LR_PARAMS (read with lr.params() in the .mjs).
    Its @@CHECK lines count as observations; its @@RESULT line is relabelled @@PART.
    """
    env = browser_env(portal, artifacts or os.path.splitext(script)[0] + ".artifacts")
    env["LR_PARAMS"] = json.dumps(params)
    traces.probe()
    proc = subprocess.run(
        ["node", script], env=env, capture_output=True, text=True, timeout=timeout
    )
    traces.probe()
    output = (proc.stdout + proc.stderr).replace("@@RESULT", "@@PART")
    return proc.returncode, output


# ---- scenario protocol for .py scripts ------------------------------------------------


CLEANUP_MODES = ("always", "on-pass", "keep")


def cleanup_mode():
    """LR_CLEANUP from the runner: always (default), on-pass, or keep."""
    mode = os.environ.get("LR_CLEANUP", "always")
    return mode if mode in CLEANUP_MODES else "always"


def should_clean(mode, result):
    """MANUAL_CHECK always keeps its data: a person still has to look at it."""
    if result == "MANUAL_CHECK" or mode == "keep":
        return False
    return mode == "always" or result == "NOT_REPRODUCED"


class Scenario:
    """Context manager that mirrors assets/template.groovy for Python scenarios."""

    def __init__(self, key, cleanup=None, portal=None):
        self.key = key
        self.run_id = f"qa-{key}-{int(time.time() * 1000)}"
        self.cleanup_mode = cleanup or cleanup_mode()
        self.cleanups = []
        self.failures = []
        self.result = None
        self.portal = portal or Portal()
        self.vars = {}

    def __enter__(self):
        self.portal.login()
        print(f"run={self.run_id} url={self.portal.url} user={self.portal.user}", flush=True)
        return self

    def step(self, name):
        print(f"-- {name}", flush=True)

    def check(self, what, expected, actual):
        ok = expected == actual
        print(f"@@CHECK {'PASS' if ok else 'FAIL'} {what} expected={expected} actual={actual}", flush=True)
        traces.write({"k": "check", "ch": "py", "ok": ok, "what": str(what)[:200]})
        if not ok:
            self.failures.append(what)
        return ok

    def state(self, **kv):
        """State no probe can see, e.g. s.state(working=0) after a Groovy checkout of another
        user (keys: publications=on|off, working=<ctCollectionId of the admin>,
        working:<email>=<id>). Requests made after it are compared with this state."""
        text = " ".join(f"{k}={v}" for k, v in kv.items())
        print(f"@@STATE {text}", flush=True)
        traces.write({"k": "state", "ch": "py", "kv": traces.parse_state(text)})

    def look(self, url, correct, broken):
        """For MANUAL_CHECK only: an end state a person should look at (no actions for them)."""
        print(f"@@LOOK {url} :: {correct} :: {broken}", flush=True)

    def note(self, text):
        print(f"   {text}", flush=True)

    def verdict(self, value, reason):
        if self.result is None:
            self.result = value
            print(f"@@RESULT {value} {reason}", flush=True)

    def on_cleanup(self, fn):
        self.cleanups.append(fn)
        return fn

    def groovy(self, script, args=None, relay=True):
        """Run Groovy; relay its output (its @@RESULT becomes @@PART); parse @@VAR k v lines."""
        ok, text = self.portal.groovy(script, args, {"CLEANUP_MODE": self.cleanup_mode})
        for line in text.splitlines():
            m = re.match(r"^@@VAR\s+(\S+)\s+(.*)$", line)
            if m:
                self.vars[m.group(1)] = m.group(2)
        if relay:
            print(text.rstrip().replace("@@RESULT", "@@PART"), flush=True)
        if not ok:
            raise RuntimeError("Groovy part failed: " + text.strip().splitlines()[-1][:300] if text.strip() else "Groovy part failed")
        return text

    def groovy_file(self, path, args=None, relay=True):
        if not os.path.isabs(path):
            path = os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), path)
        with open(path, encoding="utf-8") as f:
            return self.groovy(f.read(), args, relay)

    def browser(self, script, **params):
        if not os.path.isabs(script):
            script = os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), script)
        code, output = browser(script, portal=self.portal, **params)
        print(output.rstrip(), flush=True)
        parts = re.findall(r"^@@PART\s+(\S+)", output, re.M)
        part = parts[-1] if parts else None
        if part in (None, "ERROR") or code not in (0,):
            raise RuntimeError(f"browser part {os.path.basename(script)} failed (exit {code}, result {part})")
        return part, output

    def __exit__(self, exc_type, exc, tb):
        if exc is not None:
            traceback.print_exception(exc_type, exc, tb, file=sys.stdout)
            self.verdict("ERROR", f"{exc_type.__name__}: {exc}")
        elif self.result is None:
            if self.failures:
                self.verdict("REPRODUCED", "failed checks: " + ", ".join(self.failures))
            else:
                self.verdict("NOT_REPRODUCED", "all checks passed")
        if should_clean(self.cleanup_mode, self.result):
            for fn in reversed(self.cleanups):
                try:
                    fn()
                except Exception as e:  # noqa: BLE001
                    print(f"cleanup failed: {e}", flush=True)
        else:
            print(f"@@KEPT {self.run_id} cleanup={self.cleanup_mode} result={self.result}", flush=True)
        sys.stdout.flush()
        return True
