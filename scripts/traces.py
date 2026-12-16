"""Request and state traces of scenario runs, and how to compare them.

Recording (automatic while LR_TRACE names a file; run.py sets it per script and run):
  - every HTTP request a Python scenario makes through urllib (liferay.Portal, urlopen,
    or its own opener) becomes {"k": "req", "ch": "py", ...}: method, URL, final status,
    content type, and who made it (the Basic auth user, the user an opener signed in as,
    or "guest"); a 2xx image response also gets "fp", a fingerprint of its body (the
    caller still reads the body as usual);
  - every final response a browser context of lr.mjs receives becomes {"ch": "browser"},
    with redirects folded into the request that started them; for a 2xx image, a
    {"k": "fp", "id": ...} event with its body's fingerprint follows, merged by id;
  - after every Groovy call, every POST to a Publications endpoint, and before and after
    each browser part, a probe snapshot {"k": "probe"}: whether Publications is on, which
    publication each user works in, and the status of each publication;
  - @@CHECK lines of every channel become {"k": "check"}, and @@STATE key=value lines
    (optional: a script states what no probe can see) become {"k": "state"}.

Reading:
  load(path) -> events; requests(events) -> one dict per request with its shape (method,
  path with ids, UUIDs, run ids and, under /documents, /web, /group, /image and /user,
  names replaced, sorted query names), its state features (who, publications, working,
  preview), its outcome class, and whether a failing check covers it (it came after the
  previous failing check and before this one).

Standard library only.
"""

import base64
import hashlib
import io
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.response

ENV = "LR_TRACE"
_local = threading.local()
_original_open = urllib.request.OpenerDirector.open
_installed = False

LOGIN_FIELD = "_com_liferay_login_web_portlet_LoginPortlet_login"
CONSOLE_PATH = "/group/control_panel/manage"
CT_URL = re.compile(r"change[-_]tracking", re.I)
SKIP_QUERY = {"t", "p_auth", "_", "doAsUserId", "p_l_mode"}
RUN_ID = re.compile(r"qa-[a-z]+-\d+-\d+", re.I)
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
NAMED_ROOTS = {"documents", "web", "group", "image", "user"}
KEYWORDS = {"d", "portlet_file_entry", "documents", "web", "group", "image", "user", "o", "c",
            "api", "jsonws", "portal", "-"}
STATUS_NAMES = {0: "published", 1: "pending", 2: "in progress", 3: "expired", 7: "scheduled", 8: "failed"}


# ---- recording --------------------------------------------------------------------


def enabled():
    return bool(os.environ.get(ENV)) and not getattr(_local, "off", False)


def write(event):
    path = os.environ.get(ENV)
    if not path or getattr(_local, "off", False):
        return
    event = dict(event, t=int(time.time() * 1000))
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(event, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _who(opener, request):
    auth = request.get_header("Authorization") or ""
    if auth.startswith("Basic "):
        try:
            return base64.b64decode(auth[6:]).decode("utf-8", "replace").split(":", 1)[0]
        except ValueError:
            return "basic"
    if request.get_header("Cookie"):
        return getattr(opener, "_lr_who", None) or "cookie"
    return getattr(opener, "_lr_who", None) or "guest"


FP_MAX = 50 * 1024 * 1024


def fingerprint(body):
    """A short content fingerprint of a response body: which bytes were served."""
    return hashlib.sha256(body).hexdigest()[:16]


class _Buffered(urllib.response.addinfourl):
    """A response whose body was read to fingerprint it, still readable by the caller."""

    def getheader(self, name, default=None):
        return self.headers.get(name, default)


def _fingerprinted(response, ctype):
    """Read a 2xx image body to fingerprint it, and hand the caller an equivalent response."""
    length = response.headers.get("Content-Length")
    if not (200 <= response.status < 300 and ctype.startswith("image/")) or (
            length and length.isdigit() and int(length) > FP_MAX):
        return response, None
    body = response.read()
    response.close()
    return _Buffered(io.BytesIO(body), response.headers, response.geturl(), response.status), fingerprint(body)


def _traced_open(self, fullurl, data=None, timeout=None, **kw):
    if not enabled():
        if timeout is None:
            return _original_open(self, fullurl, data, **kw)
        return _original_open(self, fullurl, data, timeout, **kw)
    request = fullurl if isinstance(fullurl, urllib.request.Request) else urllib.request.Request(fullurl, data)
    body = data if data is not None else request.data
    url = request.full_url
    path = urllib.parse.urlsplit(url).path
    if body and isinstance(body, (bytes, bytearray)) and LOGIN_FIELD.encode() in bytes(body):
        values = urllib.parse.parse_qs(bytes(body).decode("utf-8", "replace"))
        login = values.get(LOGIN_FIELD, [None])[0]
        if login:
            self._lr_who = login
    groovy = path.startswith(CONSOLE_PATH) and body is not None and b"runScript" in bytes(body)
    console = path.startswith(CONSOLE_PATH) or "LoginPortlet" in url or path.startswith("/c/portal/login")
    status, ctype, final, fp = None, "", url, None
    try:
        if timeout is None:
            response = _original_open(self, fullurl, data, **kw)
        else:
            response = _original_open(self, fullurl, data, timeout, **kw)
        status, ctype, final = response.status, response.headers.get("Content-Type", ""), response.geturl()
        if not console:
            response, fp = _fingerprinted(response, ctype.split(";")[0].strip())
        return response
    except urllib.error.HTTPError as e:
        status, ctype, final = e.code, (e.headers.get("Content-Type", "") if e.headers else ""), e.geturl()
        raise
    except Exception:
        status = "FAILED"
        raise
    finally:
        if not console:
            write({"k": "req", "ch": "py", "m": request.get_method(), "url": _local_url(url),
                   "final": _local_url(final) if final != url else None, "status": status,
                   "ct": ctype.split(";")[0].strip(), "who": _who(self, request),
                   **({"fp": fp} if fp else {})})
        if groovy or (request.get_method() != "GET" and CT_URL.search(url) and not console):
            probe()


def _local_url(url):
    parts = urllib.parse.urlsplit(url or "")
    return parts.path + ("?" + parts.query if parts.query else "")


def install():
    global _installed
    if not _installed:
        urllib.request.OpenerDirector.open = _traced_open
        _installed = True


PROBE_GROOVY = r"""
import com.liferay.portal.kernel.module.util.SystemBundleUtil
import com.liferay.portal.kernel.security.auth.CompanyThreadLocal
import com.liferay.portal.kernel.service.UserLocalServiceUtil
def call = { String name, Closure body -> SystemBundleUtil.callService(name, { s -> s == null ? null : body(s) }) }
def result = [publications: null, sandbox: null, working: [:], status: [:]]
try {
	result.publications = call("com.liferay.change.tracking.configuration.helper.CTSettingsConfigurationHelper") { h -> h.isEnabled(companyId) }
	try {
		result.sandbox = call("com.liferay.change.tracking.configuration.helper.CTSettingsConfigurationHelper") { h -> h.isSandboxEnabled(companyId) }
	} catch (Throwable t) {}
	call("com.liferay.change.tracking.service.CTPreferencesLocalService") { s ->
		s.getCTPreferenceses(-1, -1).each { p ->
			if (p.getUserId() > 0) {
				def u = UserLocalServiceUtil.fetchUser(p.getUserId())
				result.working[u == null ? String.valueOf(p.getUserId()) : u.getEmailAddress()] = p.getCtCollectionId()
			}
		}
	}
	call("com.liferay.change.tracking.service.CTCollectionLocalService") { s ->
		new ArrayList(s.getCTCollections(-1, -1)).sort { -it.getCtCollectionId() }.take(200).each { c -> result.status[String.valueOf(c.getCtCollectionId())] = c.getStatus() }
	}
} catch (Throwable t) { result.error = String.valueOf(t) }
out.println("@@PROBE " + groovy.json.JsonOutput.toJson(result))
"""


def probe():
    """Record a snapshot of the Publications state, as the admin, without tracing itself."""
    if not enabled():
        return
    _local.off = True
    try:
        import liferay  # noqa: PLC0415 (circular at import time)
        portal = getattr(_local, "admin", None)
        if portal is None:
            portal = _local.admin = liferay.Portal()
        # companyId: the scenario's instance (VIRTUAL_HOST), not the script console's.
        ok, text = portal.groovy(liferay.in_instance(PROBE_GROOVY))
        m = re.search(r"^@@PROBE (.*)$", text, re.M)
        snapshot = json.loads(m.group(1)) if (ok and m) else {"error": text.strip()[-300:]}
    except Exception as e:  # noqa: BLE001
        snapshot = {"error": str(e)[:300]}
    finally:
        _local.off = False
    write(dict(snapshot, k="probe"))


def record_output(text, ch):
    """@@CHECK and @@STATE lines of a part's output (Groovy, or a relayed browser part)."""
    if not enabled():
        return
    for line in text.splitlines():
        m = re.match(r"^@@CHECK (PASS|FAIL) (.*?)(?: expected=.*)?$", line)
        if m:
            write({"k": "check", "ch": ch, "ok": m.group(1) == "PASS", "what": m.group(2)[:200]})
        m = re.match(r"^@@STATE\s+(.*)$", line)
        if m:
            write({"k": "state", "ch": ch, "kv": parse_state(m.group(1))})


def parse_state(text):
    return dict(kv.split("=", 1) for kv in text.split() if "=" in kv)


# ---- reading ----------------------------------------------------------------------


def load(path):
    events = []
    if path and os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    return events


def _segment(seg, root, index):
    base, dot, ext = seg.rpartition(".")
    ext_part = (dot + ext.lower()) if dot and base and len(ext) <= 5 and ext.isalnum() else ""
    stem = base if ext_part else seg
    if stem.isdigit():
        return "<n>" + ext_part
    if UUID.match(stem):
        return "<uuid>" + ext_part
    if root in NAMED_ROOTS and index > 0 and seg not in KEYWORDS:
        return "<w>" + ext_part
    if RUN_ID.search(seg):
        return "<run>" + ext_part
    return seg


def shape(method, url):
    parts = urllib.parse.urlsplit(url)
    segs = [s for s in parts.path.split("/") if s]
    root = segs[0] if segs else ""
    path = "/" + "/".join(_segment(s, root, i) for i, s in enumerate(segs))
    names = sorted({k for k, _ in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)} - SKIP_QUERY)
    return f"{method} {path}" + ("?" + "&".join(names) if names else "")


def family(shape_text):
    method, _, rest = shape_text.partition(" ")
    segs = rest.split("?")[0].strip("/").split("/")
    return f"{method} /" + "/".join(segs[:2])


def outcome(status, ctype):
    if status in (None, "FAILED"):
        return "failed"
    kind = "other"
    for name, pattern in (("image", "image/"), ("html", "html"), ("json", "json"), ("css", "css"),
                          ("js", "javascript"), ("text", "text/")):
        if pattern in (ctype or ""):
            kind = name
            break
    return f"{int(status) // 100}xx {kind}"


def requests(events, admin=None):
    """Requests with shape, state features, outcome and failing-check window flags."""
    state = {"publications": None, "working": {}, "status": {}}
    result, window, by_id = [], [], {}
    for e in events:
        k = e.get("k")
        if k == "fp":
            if e.get("id") in by_id:
                by_id[e["id"]]["fp"] = e.get("fp")
            continue
        if k == "start":
            admin = admin or e.get("admin")
        elif k == "probe" and any(e.get(x) not in (None, {}) for x in ("publications", "working", "status")):
            state = {"publications": e.get("publications"), "working": dict(e.get("working") or {}),
                     "status": {str(i): v for i, v in (e.get("status") or {}).items()}}
        elif k == "state":
            kv = e.get("kv") or {}
            if "publications" in kv:
                state["publications"] = kv["publications"] in ("on", "true", "1")
            for key, value in kv.items():
                if key == "working" and admin:
                    state["working"][admin] = int(value) if str(value).lstrip("-").isdigit() else value
                elif key.startswith("working:"):
                    state["working"][key[8:]] = int(value) if str(value).lstrip("-").isdigit() else value
        elif k == "req":
            r = dict(e)
            r["shape"] = shape(e.get("m", "GET"), e.get("url", ""))
            r["family"] = family(r["shape"])
            r["outcome"] = outcome(e.get("status"), e.get("ct"))
            r["state"] = features(e, state, admin)
            r["in_failing_window"] = False
            if e.get("id"):
                by_id[e["id"]] = r
            result.append(r)
            window.append(r)
        elif k == "check" and not e.get("ok"):
            # A failing check covers every request since the previous failing check: scripts
            # often make a passing check (e.g. "the image element exists") between the request
            # and the check that fails on it.
            for r in window:
                r["in_failing_window"] = True
                r.setdefault("failing_checks", []).append(e.get("what"))
            window = []
    return result


def features(e, state, admin):
    who = e.get("who") or "guest"
    kind = "guest" if who == "guest" else ("admin" if admin and who == admin else "user")
    pubs = state.get("publications")
    query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(e.get("url", "")).query))
    preview = query.get("previewCTCollectionId")
    if preview is None:
        preview_state = "none"
    elif not preview.lstrip("-").isdigit():
        preview_state = "malformed"
    elif int(preview) == 0:
        preview_state = "production"
    else:
        code = state["status"].get(str(int(preview)))
        preview_state = STATUS_NAMES.get(code, f"status {code}") if code is not None else (
            "unknown publication" if state["status"] else "?")
    if kind == "guest":
        working = "production"
    elif who in state["working"]:
        w = state["working"][who]
        working = ("production" if w == 0 else
                   "previewed publication" if preview is not None and str(w) == preview else
                   "another publication")
    else:
        working = "production" if pubs is not None else "?"
    return {"who": kind, "publications": "?" if pubs is None else ("on" if pubs else "off"),
            "working": working, "preview": preview_state}
