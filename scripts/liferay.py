"""Shared client for a local Liferay portal, used by the runner and by .py scenarios.

Channels:
    Portal.groovy(script, args)   Server Administration script console (as the admin session)
    Portal.rest(method, path, ...) headless REST under /o/ (HTTP Basic auth, any user)
    Portal.jsonws(path, **params)  legacy JSON web services under /api/jsonws (Basic auth)
    Portal.fetch(path)             GET a page with the signed-in admin session (cookies)
    Portal.server_admin_info()     version and hotfixes, as System Administration shows them
    browser(script, **env)         run a Playwright .mjs scenario part (scripts/browser/lr.mjs)

Every request is traced while LR_TRACE names a file (run.py sets it): see traces.py.

Virtual instance: with a virtual host (LIFERAY_VIRTUAL_HOST, run.py --virtual-host; always
<name>.localhost), rest, jsonws, fetch and the browser go to http://<virtual host>:<port of
LIFERAY_URL> as that instance's admin (LIFERAY_INSTANCE_USER, else test@<virtual host>;
LIFERAY_INSTANCE_PASSWORD, else "test"). The script console only runs for the default
instance's administrators, so groovy still goes to LIFERAY_URL, and every script gets the
bindings VIRTUAL_HOST ("" without one) and INSTANCE_USER, to switch to that company itself
(see the Groovy template). Portal.url/user/password are the instance's; console_url,
console_user and console_password are the default instance's. Host names ending in
.localhost resolve to the loopback address (Python and Node do not do that by themselves).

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
import socket
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import traces  # noqa: E402

# RFC 6761: *.localhost is the loopback host. Browsers resolve it so; glibc and Node often do not.
_getaddrinfo = socket.getaddrinfo


def _loopback_getaddrinfo(host, *args, **kwargs):
    name = host.decode("ascii", "replace") if isinstance(host, bytes) else host
    if isinstance(name, str) and name.lower().rstrip(".").endswith(".localhost"):
        host = "localhost"
    return _getaddrinfo(host, *args, **kwargs)


socket.getaddrinfo = _loopback_getaddrinfo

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


# Screens the portal puts between sign-in and everything else, which only a person may complete.
BLOCKING_SCREENS = {
    "/c/portal/update_password": "change their password",
    "/c/portal/update_terms_of_use": "accept the terms of use",
    "/c/portal/update_reminder_query": "set a password reminder question",
    "/c/portal/verify_email_address": "verify their email address",
}


# Added to the password-change stop: a portal on Hypersonic tends to ask the admin for it after a fresh start.
HYPERSONIC_WARNING = (
    "This often happens when the portal runs on its embedded Hypersonic database. Suggest to the user "
    "that they consider an actual database instead (MySQL, PostgreSQL, MariaDB, SQL Server or DB2; in "
    "Liferay Environment Composer, enable one in gradle.properties, such as "
    "lr.docker.environment.service.enabled[mysql]=true); switching is their decision, not yours."
)


class SignInBlocked(PortalUnavailable):
    """The portal requires a person to act before this user can sign in (a password change,
    terms of use, ...). Scripts print it as "@@STOP <message>" and exit with code 5."""

    EXIT_CODE = 5

    def __init__(self, base=None, user=None, path=None, message=None):
        if message:  # relayed from a browser part's @@STOP line
            super().__init__(message)
            return
        action = BLOCKING_SCREENS.get(path, "complete a screen")
        super().__init__(
            f"The portal at {base} requires {user} to {action} before anything else: the sign-in was "
            f"redirected to {path}. A person has to do this. Do not change the password, accept anything, "
            "edit the database or the portal's properties, or work around it in any other way. Stop here, "
            f"tell the user, and ask them to sign in at {base}/c/portal/login as {user}, complete that screen, "
            "and run the script again." + (" " + HYPERSONIC_WARNING if path == "/c/portal/update_password" else "")
        )


def blocking_screen(url):
    """The blocking screen's path when url is one, else None."""
    path = urllib.parse.urlsplit(url or "").path
    return next((p for p in BLOCKING_SCREENS if path.endswith(p)), None)


def env_settings():
    return (
        os.environ.get("LIFERAY_URL", "http://localhost:8080"),
        os.environ.get("LIFERAY_USER", "test@liferay.com"),
        os.environ.get("LIFERAY_PASSWORD", "test"),
    )


VIRTUAL_HOST_SUFFIX = ".localhost"


def normalize_virtual_host(name):
    """'' for the default instance; otherwise a lower-case host name that ends in .localhost.

    Accepts "lrhc-1", "lrhc-1.localhost", "http://lrhc-1.localhost:8080/". "localhost" itself
    means the default instance.
    """
    name = (name or "").strip().lower()
    if "://" in name:
        name = urllib.parse.urlsplit(name).hostname or ""
    name = name.split("/")[0].split(":")[0].strip(".")
    if name in ("", "localhost", "127.0.0.1"):
        return ""
    if not name.endswith(VIRTUAL_HOST_SUFFIX):
        name += VIRTUAL_HOST_SUFFIX
    if not re.fullmatch(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*", name):
        raise ValueError(f"not a valid host name: {name}")
    return name


def instance_url(url, virtual_host):
    """url with its host replaced by virtual_host (scheme and port kept)."""
    if not virtual_host:
        return url.rstrip("/")
    parts = urllib.parse.urlsplit(url)
    netloc = virtual_host + (f":{parts.port}" if parts.port else "")
    return urllib.parse.urlunsplit((parts.scheme, netloc, "", "", "")).rstrip("/")


def instance_settings(virtual_host=None, user=None, password=None):
    """(virtual host, instance admin email, password) from the arguments, then the environment."""
    vh = normalize_virtual_host(os.environ.get("LIFERAY_VIRTUAL_HOST", "") if virtual_host is None else virtual_host)
    if not vh:
        return "", None, None
    return (
        vh,
        user or os.environ.get("LIFERAY_INSTANCE_USER") or f"test@{vh}",
        password or os.environ.get("LIFERAY_INSTANCE_PASSWORD") or "test",
    )


def is_local(url):
    host = urllib.parse.urlparse(url).hostname or ""
    return host in ("localhost", "127.0.0.1", "::1") or host.endswith(".localhost")


def _cookie_opener():
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


class Portal:
    def __init__(self, url=None, user=None, password=None, timeout=600, virtual_host=None,
                 instance_user=None, instance_password=None):
        d_url, d_user, d_password = env_settings()
        # The default instance: script console, portal log, System Administration.
        self.console_url = (url or d_url).rstrip("/")
        self.console_user = user or d_user
        self.console_password = password or d_password
        self.console_opener = _cookie_opener()
        # The instance the scenario runs in: REST, JSON-WS, pages, browser.
        self.virtual_host, i_user, i_password = instance_settings(virtual_host, instance_user, instance_password)
        if self.virtual_host:
            self.url = instance_url(self.console_url, self.virtual_host)
            self.user, self.password = i_user, i_password
            self.opener = _cookie_opener()
        else:
            self.url, self.user, self.password = self.console_url, self.console_user, self.console_password
            self.opener = self.console_opener
        self.timeout = timeout
        self.signed_in = False
        self.instance_signed_in = False

    # ---- session (cookie) requests -------------------------------------------------

    def _request(self, path, data=None, base=None, opener=None):
        base = base or self.console_url
        body = urllib.parse.urlencode(data).encode("utf-8") if data else None
        request = urllib.request.Request(base + path, data=body)
        try:
            with (opener or self.console_opener).open(request, timeout=self.timeout) as response:
                return response.geturl(), response.read().decode("utf-8", "replace")
        except (urllib.error.URLError, OSError) as e:
            if isinstance(e, urllib.error.HTTPError):
                return e.geturl(), e.read().decode("utf-8", "replace")
            raise PortalUnavailable(f"{base}: {e}") from e

    @staticmethod
    def _auth_token(page):
        # Older portals: Liferay.authToken = '...'; newer ones (2025.q4+): authToken: '...' inside the Liferay object.
        match = re.search(r"Liferay\.authToken\s*=\s*['\"]([^'\"]+)['\"]", page) or re.search(
            r"\bauthToken\s*:\s*['\"]([^'\"]+)['\"]", page
        )
        return match.group(1) if match else None

    def _sign_in(self, base, opener, user, password):
        _, page = self._request("/c/portal/login", base=base, opener=opener)
        token = self._auth_token(page)
        if not token:
            raise PortalUnavailable(f"{base}: no Liferay.authToken on the sign-in page.")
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
        landed, _ = self._request(
            f"/web/guest/home?{query}",
            {f"{ns}login": user, f"{ns}password": password},
            base=base, opener=opener,
        )
        # A blocking screen shows up as a redirect, after sign-in or on the next page.
        for url in (landed, self._request("/", base=base, opener=opener)[0]):
            screen = blocking_screen(url)
            if screen:
                raise SignInBlocked(base, user, screen)

    def login(self):
        """Sign in to the default instance and check that the script console loads."""
        if self.signed_in:
            return self
        self._sign_in(self.console_url, self.console_opener, self.console_user, self.console_password)
        _, page = self._request(self._console_path())
        if f"_{SERVER_ADMIN_PORTLET}_script" not in page and "allowScriptContentToBeExecutedOrIncluded" not in page:
            raise PortalUnavailable(
                f"Signed in as {self.console_user}, but the script console did not load. "
                "Check the credentials and that the user is an administrator of the default instance."
            )
        self.signed_in = True
        return self

    def login_instance(self):
        """Sign in to the virtual instance's own session, for fetch (the default instance's without one)."""
        if not self.virtual_host:
            return self.login()
        if self.instance_signed_in:
            return self
        self._sign_in(self.url, self.opener, self.user, self.password)
        # The home page's themeDisplay says who is signed in (headless over a session wants a CSRF token).
        _, page = self._request("/", base=self.url, opener=self.opener)
        signed_in = re.search(r"isSignedIn\s*:\s*(?:\(\)\s*=>|function\s*\(\)\s*\{\s*return)\s*(true|false)", page)
        email = re.search(r"getUserEmailAddress\s*:\s*(?:\(\)\s*=>|function\s*\(\)\s*\{\s*return)\s*['\"]([^'\"]*)", page)
        email = re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), email.group(1)) if email else ""
        if not signed_in or signed_in.group(1) != "true" or email.lower() != self.user.lower():
            raise PortalUnavailable(
                f"{self.url}: could not sign in as {self.user} (signed in: {email or 'nobody'}). Does the instance "
                f"exist? Run instance.py ensure {self.virtual_host}"
            )
        self.instance_signed_in = True
        return self

    def instance_bindings(self):
        """Bindings that tell a Groovy script which company to switch to ("" = the console's)."""
        return {"VIRTUAL_HOST": self.virtual_host, "INSTANCE_USER": self.user if self.virtual_host else ""}

    def fetch(self, path):
        """GET a portal path with the admin session of the instance. Returns (status, bytes)."""
        self.login_instance()
        return self._fetch(self.url, self.opener, path)

    def console_fetch(self, path):
        """GET a path of the default instance with its admin session (System Administration)."""
        self.login()
        return self._fetch(self.console_url, self.console_opener, path)

    def _fetch(self, base, opener, path):
        try:
            with opener.open(base + path, timeout=self.timeout) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()
        except (urllib.error.URLError, OSError) as e:
            raise PortalUnavailable(f"{base}: {e}") from e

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
        VIRTUAL_HOST and INSTANCE_USER are always bound (instance_bindings()).
        """
        self.login()
        bindings = dict(self.instance_bindings(), **(bindings or {}))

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
            status, body = self.console_fetch(path)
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


# Switches the script console's thread to the company of VIRTUAL_HOST (bound by Portal.groovy) and its
# admin INSTANCE_USER, and back in finally. Generated scenario scripts carry the same code (assets/template.groovy);
# in_instance() wraps the skill's own scripts with it. Defines companyId and instanceUser for the body.
INSTANCE_PRELUDE = r"""
String instanceVirtualHost = binding.hasVariable("VIRTUAL_HOST") ? VIRTUAL_HOST : ""
long consoleCompanyId = com.liferay.portal.kernel.security.auth.CompanyThreadLocal.getCompanyId()
def instanceCompany = instanceVirtualHost ?
	com.liferay.portal.kernel.service.CompanyLocalServiceUtil.getCompanyByVirtualHost(instanceVirtualHost) :
	com.liferay.portal.kernel.service.CompanyLocalServiceUtil.getCompany(consoleCompanyId)
long companyId = instanceCompany.getCompanyId()
def instanceUser = com.liferay.portal.kernel.service.UserLocalServiceUtil.getUser(
	com.liferay.portal.kernel.security.auth.PrincipalThreadLocal.getUserId())
List<Closure> instanceRestores = []
if (companyId != consoleCompanyId) {
	String instanceUserEmail = binding.hasVariable("INSTANCE_USER") ? INSTANCE_USER : ""
	instanceUser = instanceUserEmail ?
		com.liferay.portal.kernel.service.UserLocalServiceUtil.getUserByEmailAddress(companyId, instanceUserEmail) :
		com.liferay.portal.kernel.service.UserLocalServiceUtil.getUser(
			com.liferay.portal.kernel.service.UserLocalServiceUtil.getRoleUserIds(
				com.liferay.portal.kernel.service.RoleLocalServiceUtil.getRole(companyId, "Administrator").getRoleId())[0])
	String consoleName = com.liferay.portal.kernel.security.auth.PrincipalThreadLocal.getName()
	def consolePermissionChecker = com.liferay.portal.kernel.security.permission.PermissionThreadLocal.getPermissionChecker()
	def companySafeCloseable = com.liferay.portal.kernel.security.auth.CompanyThreadLocal.setCompanyIdWithSafeCloseable(companyId)
	com.liferay.portal.kernel.security.auth.PrincipalThreadLocal.setName(instanceUser.getUserId())
	com.liferay.portal.kernel.security.permission.PermissionThreadLocal.setPermissionChecker(
		com.liferay.portal.kernel.security.permission.PermissionCheckerFactoryUtil.create(instanceUser))
	instanceRestores << {
		com.liferay.portal.kernel.security.permission.PermissionThreadLocal.setPermissionChecker(consolePermissionChecker)
		com.liferay.portal.kernel.security.auth.PrincipalThreadLocal.setName(consoleName)
		companySafeCloseable.close()
	}
}
"""


def in_instance(script):
    """Wrap a Groovy script (imports first, then a body without class or method declarations) so its body
    runs in the company of VIRTUAL_HOST as INSTANCE_USER, with companyId and instanceUser defined."""
    lines = script.strip("\n").split("\n")
    imports = [i for i, l in enumerate(lines) if re.match(r"\s*import\s", l)]
    at = imports[-1] + 1 if imports else 0
    return "\n".join(
        lines[:at] + [INSTANCE_PRELUDE, "try {"] + lines[at:]
        + ["}", "finally {", "\tinstanceRestores.reverse().each { it() }", "}"]
    ) + "\n"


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
    """Environment of a .py or .mjs child: LIFERAY_* is the default instance (script console),
    LIFERAY_INSTANCE_* the instance the scenario runs in (the same one without a virtual host)."""
    portal = portal or Portal()
    env = dict(os.environ)
    env.update(
        {
            "LIFERAY_URL": portal.console_url,
            "LIFERAY_USER": portal.console_user,
            "LIFERAY_PASSWORD": portal.console_password,
            "LIFERAY_VIRTUAL_HOST": portal.virtual_host,
            "LIFERAY_INSTANCE_URL": portal.url,
            "LIFERAY_INSTANCE_USER": portal.user,
            "LIFERAY_INSTANCE_PASSWORD": portal.password,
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
    """LR_CLEANUP from the runner: keep (default: test data stays for inspection; cleanup.py
    removes it later), on-pass, or always."""
    mode = os.environ.get("LR_CLEANUP", "keep")
    return mode if mode in CLEANUP_MODES else "keep"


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
        try:
            self.portal.login()
            self.portal.login_instance()
        except SignInBlocked as e:
            print(f"@@STOP {e}", flush=True)
            print("@@RESULT ERROR sign-in blocked: a person has to act on the portal first (see @@STOP)", flush=True)
            sys.exit(SignInBlocked.EXIT_CODE)
        print(f"run={self.run_id} url={self.portal.url} user={self.portal.user}"
              + (f" virtualHost={self.portal.virtual_host}" if self.portal.virtual_host else ""), flush=True)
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
        blocked = re.search(r"^@@STOP (.*)$", output, re.M)
        print(re.sub(r"(?m)^@@STOP .*\n?", "", output).rstrip(), flush=True)
        if blocked:
            raise SignInBlocked(message=blocked.group(1))
        parts = re.findall(r"^@@PART\s+(\S+)", output, re.M)
        part = parts[-1] if parts else None
        if part in (None, "ERROR") or code not in (0,):
            raise RuntimeError(f"browser part {os.path.basename(script)} failed (exit {code}, result {part})")
        return part, output

    def __exit__(self, exc_type, exc, tb):
        blocked = isinstance(exc, SignInBlocked)
        if blocked:
            print(f"@@STOP {exc}", flush=True)
            self.verdict("ERROR", "sign-in blocked: a person has to act on the portal first (see @@STOP)")
        elif exc is not None:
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
        if blocked:
            sys.exit(SignInBlocked.EXIT_CODE)
        return True
