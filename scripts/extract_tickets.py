#!/usr/bin/env python3
"""Convert raw Jira REST exports in qa/scenarios/*.json into readable Markdown.

Usage:
    extract_tickets.py [--scenarios DIR] [--out DIR] [--cutoff ISO] [KEY ...]
    extract_tickets.py --fixes [--scenarios DIR] [KEY ...]     print KEY<TAB>fix keys; write nothing
    extract_tickets.py --dry-run [--scenarios DIR] [KEY ...]   print the usual lines; write nothing

With --cutoff, ticket.md shows the ticket as it stood then (blind mode): later
comments and pull requests, the resolution, and every link but the fix are left out.

Each JSON file may hold one issue, a list of issues, or a search result
({"issues": [...]}). For every issue, writes <out>/<KEY>/ticket.md and prints
one line per ticket: KEY<TAB>sha256-of-source<TAB>path-to-ticket.md<TAB>summary.

Standard library only.
"""

import argparse
import datetime
import hashlib
import html
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

# Liferay LPP / support custom fields. Used when the export has no "names" map.

KNOWN_FIELDS = {
    "customfield_11495": "Executive Summary",
    "customfield_11487": "Steps to Reproduce",
    "customfield_11488": "Current Behavior",
    "customfield_11489": "Expected Behavior",
    "customfield_11491": "Reproduced On",
    "customfield_14213": "Environment / Workspace Instructions",
    "customfield_10176": "Fix Pull Requests",
    "customfield_14683": "Related Support Ticket",
}

# Template boilerplate and administrative fields that carry no repro value.

IGNORED_FIELDS = {
    "customfield_10924",
    "customfield_11451",
    "customfield_12718",
    "lastViewed",
}

TEMPLATE_MARKERS = (
    "An executive summary of the issue the customer is reporting",
    "Explain the risk in detail using the following template",
    "Please tell us what you need and don't forget the details",
)

SECTION_ORDER = [
    "description",
    "customfield_11495",
    "customfield_11487",
    "customfield_11488",
    "customfield_11489",
    "customfield_11491",
    "environment",
    "customfield_14213",
    "customfield_10176",
    "customfield_14683",
]


class HtmlToMarkdown(HTMLParser):
    """Small, forgiving HTML -> Markdown converter for Jira renderedFields."""

    def __init__(self, base=""):
        super().__init__(convert_charrefs=True)
        self.out = []
        self.lists = []
        self.href = None
        self.in_pre = False
        self.row = None
        self.saved = []
        self.base = base

    def _nl(self, n=1):
        text = "".join(self.out)
        stripped = text.rstrip(" ")
        trailing = len(stripped) - len(stripped.rstrip("\n"))
        if stripped and trailing < n:
            self.out.append("\n" * (n - trailing))

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ("p", "div", "table"):
            self._nl(2)
        elif tag == "br":
            self.out.append("\n")
        elif tag == "hr":
            self._nl(2)
            self.out.append("---")
            self._nl(2)
        elif tag in ("ol", "ul"):
            self._nl(1)
            self.lists.append([tag, 0])
        elif tag == "li":
            self._nl(1)
            indent = "   " * max(len(self.lists) - 1, 0)
            if self.lists and self.lists[-1][0] == "ol":
                self.lists[-1][1] += 1
                self.out.append(f"{indent}{self.lists[-1][1]}. ")
            else:
                self.out.append(f"{indent}- ")
        elif tag in ("b", "strong"):
            self.out.append("**")
        elif tag in ("i", "em"):
            self.out.append("_")
        elif tag in ("tt", "code"):
            self.out.append("`")
        elif tag == "pre":
            self._nl(2)
            self.out.append("```\n")
            self.in_pre = True
        elif tag == "a":
            self.href = attrs.get("href")
            self.out.append("[")
        elif tag == "tr":
            self.row = []
        elif tag in ("td", "th"):
            self.saved.append(self.out)
            self.out = []
        elif tag == "img":
            src = attrs.get("src", "")
            if not src.startswith("/images/icons"):
                self.out.append(f"![{attrs.get('alt', 'image')}]({self._abs(src)})")
        elif re.fullmatch(r"h[1-6]", tag):
            self._nl(2)
            self.out.append("#" * (int(tag[1]) + 2) + " ")

    def handle_endtag(self, tag):
        if tag in ("p", "div", "table"):
            self._nl(2)
        elif tag in ("ol", "ul"):
            if self.lists:
                self.lists.pop()
            self._nl(1)
        elif tag in ("b", "strong"):
            self.out.append("**")
        elif tag in ("i", "em"):
            self.out.append("_")
        elif tag in ("tt", "code"):
            self.out.append("`")
        elif tag == "pre":
            self._nl(1)
            self.out.append("```")
            self._nl(2)
            self.in_pre = False
        elif tag == "a":
            self._close_link()
        elif tag in ("td", "th"):
            cell = re.sub(r"\s+", " ", "".join(self.out)).strip()
            self.out = self.saved.pop() if self.saved else []
            if self.row is not None:
                self.row.append(cell)
        elif tag == "tr":
            if self.row is not None:
                self._nl(1)
                self.out.append("| " + " | ".join(self.row) + " |")
                self._nl(1)
            self.row = None
        elif re.fullmatch(r"h[1-6]", tag):
            self._nl(2)

    def _abs(self, url):
        if url and url.startswith("/") and self.base:
            return self.base + url
        return url

    def _close_link(self):
        # Collapse profile links to the plain name and drop empty links.

        start = len(self.out) - 1 - self.out[::-1].index("[") if "[" in self.out else None
        text = "".join(self.out[start + 1:]) if start is not None else ""
        href = self.href or ""
        if start is not None and ("ViewProfile" in href or not text.strip()):
            del self.out[start:]
            self.out.append(text if text.strip() else "")
        else:
            self.out.append(f"]({self._abs(href)})" if href else "]")
        self.href = None

    def handle_data(self, data):
        if not self.in_pre:
            data = re.sub(r"\s+", " ", data)
            if not "".join(self.out).strip() or "".join(self.out).endswith("\n"):
                data = data.lstrip()
        self.out.append(data)

    def markdown(self):
        text = "".join(self.out)
        text = text.replace(" ", " ")
        text = re.sub(r"[ \t]+\n", "\n", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip()


def html_to_md(value, base=""):
    parser = HtmlToMarkdown(base)
    parser.feed(value)
    parser.close()
    return parser.markdown()


def adf_to_md(node, depth=0):
    """Fallback for Atlassian Document Format when renderedFields is absent."""
    if node is None:
        return ""
    if isinstance(node, list):
        return "".join(adf_to_md(n, depth) for n in node)
    if not isinstance(node, dict):
        return str(node)
    t = node.get("type")
    content = node.get("content", [])
    if t == "text":
        return node.get("text", "")
    if t == "hardBreak":
        return "\n"
    if t in ("paragraph", "heading"):
        return adf_to_md(content, depth) + "\n\n"
    if t in ("orderedList", "bulletList"):
        lines = []
        for i, item in enumerate(content, 1):
            marker = f"{i}." if t == "orderedList" else "-"
            body = adf_to_md(item.get("content", []), depth + 1).strip()
            lines.append("   " * depth + f"{marker} {body}")
        return "\n".join(lines) + "\n\n"
    if t == "codeBlock":
        return "```\n" + adf_to_md(content, depth) + "\n```\n\n"
    if t == "tableRow":
        cells = [adf_to_md(c.get("content", []), depth).strip().replace("\n", " ") for c in content]
        return "| " + " | ".join(cells) + " |\n"
    if t in ("inlineCard", "blockCard"):
        return node.get("attrs", {}).get("url", "")
    if t == "mention":
        return node.get("attrs", {}).get("text", "")
    return adf_to_md(content, depth)


def base_url(issue):
    m = re.match(r"(https?://[^/]+)", issue.get("self", ""))
    return m.group(1) if m else ""


def field_text(issue, key):
    rendered = (issue.get("renderedFields") or {}).get(key)
    if isinstance(rendered, str) and rendered.strip():
        return html_to_md(rendered, base_url(issue)) if "<" in rendered else html.unescape(rendered).strip()
    raw = (issue.get("fields") or {}).get(key)
    if isinstance(raw, dict) and raw.get("type") == "doc":
        return re.sub(r"\n{3,}", "\n\n", adf_to_md(raw)).strip()
    if isinstance(raw, str):
        return raw.strip()
    return ""


def is_template(text):
    return any(marker in text for marker in TEMPLATE_MARKERS)


def names_of(items, attr="name"):
    return ", ".join(i.get(attr, "") for i in (items or []) if isinstance(i, dict))


FIX_RELATIONS = {"is fixed by"}
BLIND_LINKS = {"is fixed by", "fixes"}


def parse_when(value):
    """Epoch seconds of a Jira or ISO timestamp; a bare date means the end of that day (UTC)."""
    value = (value or "").strip().replace("Z", "+00:00")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        value += "T23:59:59+00:00"
    value = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", value)  # Jira's -0700
    try:
        moment = datetime.datetime.fromisoformat(value)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=datetime.timezone.utc)
    return moment.timestamp()


def link_of(link):
    other = link.get("outwardIssue") or link.get("inwardIssue") or {}
    direction = "outward" if "outwardIssue" in link else "inward"
    relation = (link.get("type") or {}).get(direction, (link.get("type") or {}).get("name", ""))
    return relation, other


def fix_keys(issue):
    return [other.get("key") for relation, other in map(link_of, (issue.get("fields") or {}).get("issuelinks") or [])
            if relation.lower() in FIX_RELATIONS and other.get("key")]


def after(value, cutoff):
    when = parse_when(value)
    return cutoff is not None and when is not None and when > cutoff


def render_issue(issue, cutoff=None):
    """Render a ticket as Markdown. With cutoff (epoch seconds), render it as it stood
    then: comments posted later, pull requests created later, the resolution, and every
    link but the fix are left out, since links carry no date and may name regressions."""
    fields = issue.get("fields") or {}
    names = issue.get("names") or {}
    key = issue.get("key", "UNKNOWN")

    def label(k):
        return names.get(k) or KNOWN_FIELDS.get(k) or k.capitalize()

    lines = [f"# {key}: {fields.get('summary', '')}", ""]
    if cutoff is not None:
        stamp = datetime.datetime.fromtimestamp(cutoff, datetime.timezone.utc).isoformat()
        lines += [f"> Blind extract as of {stamp}: later comments and pull requests, the "
                  "resolution, and links other than the fix are left out. Fields without "
                  "dates (description, steps, custom fields) are shown as they are now.", ""]
    resolved_later = after(fields.get("resolutiondate"), cutoff)

    meta = [
        ("Status", (fields.get("status") or {}).get("name")),
        ("Resolution", (fields.get("resolution") or {}).get("name")),
        ("Priority", (fields.get("priority") or {}).get("name")),
        ("Components", names_of(fields.get("components"))),
        ("Affects Versions", names_of(fields.get("versions"))),
        ("Fix Versions", names_of(fields.get("fixVersions"))),
        ("Labels", ", ".join(fields.get("labels") or [])),
        ("Created", fields.get("created")),
        ("Resolved", fields.get("resolutiondate")),
    ]
    for name, value in meta:
        if resolved_later and name in ("Status", "Resolution", "Resolved"):
            continue
        if value:
            lines.append(f"- **{name}:** {value}")

    links = []
    for link in fields.get("issuelinks") or []:
        relation, other = link_of(link)
        if cutoff is not None and relation.lower() not in BLIND_LINKS:
            continue
        summary = ((other.get("fields") or {}).get("summary")) or ""
        links.append(f"  - {relation} **{other.get('key', '?')}** {summary}".rstrip())
    if links:
        lines.append("- **Links:**")
        lines.extend(links)

    attachments = [a.get("filename", "") for a in fields.get("attachment") or []]
    if attachments:
        lines.append("- **Attachments:** " + ", ".join(attachments))

    seen = set()
    sections = []
    candidates = list(SECTION_ORDER) + sorted(
        set((issue.get("renderedFields") or {}).keys()) | set(fields.keys())
    )
    for k in candidates:
        if k in seen or k in IGNORED_FIELDS or k == "comment":
            continue
        seen.add(k)
        if k not in SECTION_ORDER and not k.startswith("customfield_"):
            continue
        text = field_text(issue, k)
        if text and cutoff is not None:
            # Table rows of later pull requests ("Created: 2026-03-27") are dropped.
            text = "\n".join(l for l in text.split("\n")
                             if not any(after(d, cutoff) for d in re.findall(r"Created:\s*(\d{4}-\d{2}-\d{2})", l)))
        if not text or is_template(text) or len(text) < 3:
            continue
        if k not in SECTION_ORDER and k not in KNOWN_FIELDS and (
            len(text) < 40 or " " not in text
        ):
            continue
        sections.append((label(k), text))

    for title, text in sections:
        lines += ["", f"## {title}", "", text]

    comments = ((issue.get("renderedFields") or {}).get("comment") or {}).get("comments")
    raw_comments = (fields.get("comment") or {}).get("comments") or []
    if not comments:
        comments = raw_comments
    if cutoff is not None:
        created = {c.get("id"): c.get("created") for c in raw_comments}
        comments = [c for c in comments
                    if not after(created.get(c.get("id"), c.get("created")), cutoff)
                    and (c.get("id") in created or parse_when(c.get("created")) is not None)]
    if comments:
        lines += ["", "## Comments"]
        for c in comments:
            author = (c.get("author") or {}).get("displayName", "")
            if "automation" in author.lower():
                continue
            body = c.get("body")
            text = html_to_md(body, base_url(issue)) if isinstance(body, str) else adf_to_md(body).strip()
            lines += ["", f"### {c.get('created', '')} {author}".rstrip(), "", text]

    return key, "\n".join(lines).rstrip() + "\n"


def load_issues(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict) and "issues" in data:
        data = data["issues"]
    if isinstance(data, dict):
        data = [data]
    for issue in data:
        if isinstance(issue, dict) and issue.get("key"):
            yield issue


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenarios", default="qa/scenarios")
    parser.add_argument("--out", default="qa/journeys")
    parser.add_argument("--cutoff", help="blind extract: the ticket as it stood at this ISO date-time")
    parser.add_argument("--fixes", action="store_true",
                        help="print KEY and its fix tickets (is fixed by), and write nothing")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the usual KEY/sha lines without writing ticket.md (to see if an export changed)")
    parser.add_argument("keys", nargs="*")
    args = parser.parse_args()
    cutoff = parse_when(args.cutoff) if args.cutoff else None
    if args.cutoff and cutoff is None:
        sys.exit(f"Cannot read --cutoff {args.cutoff}")

    scenarios = Path(args.scenarios)
    if not scenarios.is_dir():
        sys.exit(f"No scenarios folder at {scenarios.resolve()}")

    wanted = {k.upper() for k in args.keys}
    found = 0
    for path in sorted(scenarios.glob("*.json")):
        try:
            issues = list(load_issues(path))
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            print(f"SKIP\t{path}\t{e}", file=sys.stderr)
            continue
        for issue in issues:
            if wanted and issue["key"].upper() not in wanted:
                continue
            if args.fixes:
                print(f"{issue['key']}\t{','.join(fix_keys(issue))}")
                found += 1
                continue
            key, markdown = render_issue(issue, cutoff)
            digest = hashlib.sha256(
                json.dumps(issue, sort_keys=True).encode("utf-8")
            ).hexdigest()[:16]
            target = Path(args.out) / key / "ticket.md"
            if not args.dry_run:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(markdown, encoding="utf-8")
            summary = (issue.get("fields") or {}).get("summary", "")
            print(f"{key}\t{digest}\t{target}\t{summary}")
            found += 1

    if not found:
        sys.exit("No matching tickets found.")


if __name__ == "__main__":
    main()
