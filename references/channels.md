# Choosing a Channel: Groovy, REST, JSON-WS or Browser

Every scenario talks to the portal through one or more channels. Read this before you plan a ticket's scripts. `run.py` runs all of them, and all use the same output protocol (`-- step`, `@@CHECK`, one `@@RESULT`).

| Channel | File | What it exercises | Cost |
|---|---|---|---|
| Groovy console | `*.groovy`, `*.part.groovy` | Services, persistence, caches, thread locals, configuration. Skips the UI, request parsing, and (with `*LocalService`) permission checks. | Fast. Fragile across versions (signatures). |
| Headless REST | `*.py` with `portal.rest(...)` | The same endpoints the React UIs and integrations call: JSON (de)serialization, permissions as a real user, validation, ERC lookups, pagination, `nestedFields`, `Accept-Language`. | Fast. Stable public contract. |
| JSON-WS | `*.py` with `portal.jsonws(...)` | Legacy `*Service` remote methods (permission-checked) for entities without a headless API. | Fast. |
| Browser | `*.mjs`, `*.part.mjs` | The real page: MVC action commands with their request parameters, JavaScript, rendering, redirects, localized URLs, images and resources loading, console errors. | Slow (seconds per page). Selectors break between versions. |

## The Rule

**Observe the symptom through the most faithful channel that can decide it; build the state through the cheapest channel that builds it correctly.**

- *Observe*: if the customer saw the bug in a page, the deciding check belongs in the browser, unless a server-side value provably decides it (then check both, and say which one decided). If the customer saw it in an API response, check it through REST as the same kind of user.
- *Build*: create data through REST when an endpoint exists (it runs the same validation the UI does), through Groovy when it does not (Publications settings, scheduling internals, configuration, back-dating, states the UI cannot reach quickly), and through the browser only when the UI step itself is suspected (the fix diff touched an `*MVCActionCommand`, a JSP or a React component).
- A Groovy-only reproduction that bypasses the code the fix changed proves nothing. Check the fix diff's file list: when it changed web-layer code (`*-web`, `*.jsp`, `*.js`, `*MVC*Command`, `*DisplayContext`), the deciding step must go through that layer (browser, or `@@FETCH` of the rendered page).

## Typical Shapes

1. **Pure Groovy** (`reproduce.groovy`): the symptom is a stored value, a service result or an exception. Example: a count is wrong after a publish.
2. **Groovy + fetch** (`reproduce.groovy` with `@@FETCH`): the symptom is in server-rendered HTML, with no JavaScript needed to decide it.
3. **REST** (`reproduce.py`): the ticket is about an API, a permission or an integration, or the UI is a React app over a headless endpoint (Objects, Content Dashboard, Publications' newer screens, Site Initializer content).
4. **Hybrid** (`reproduce.py` + `setup.part.groovy` + `observe.part.mjs`): Groovy or REST builds the state, the browser checks what a person sees. This is the most common shape for UI tickets.
5. **Pure browser** (`reproduce.mjs`): the bug is in the click path itself (a form loses a value, a modal posts the wrong parameter, a redirect goes to the wrong locale).

## Headless REST Patterns (`portal.rest`)

- `status, body = portal.rest("GET", "/o/headless-delivery/v1.0/sites/{siteId}/structured-contents", params={"pageSize": 100})`. Body is parsed JSON when possible.
- **Discover endpoints** on the running portal rather than guessing: `/o/openapi/openapi.json` lists every API and version; `/o/<api>/<version>/openapi.json` gives the paths and schemas. In source, the API is defined in `modules/apps/**/*-rest-impl/rest-openapi.yaml`.
- **As another user**: create the user (REST `POST /o/headless-admin-user/v1.0/user-accounts` with a `password`, or Groovy), then `portal.rest(..., auth=(email, password))`. Basic auth on `/o/` works for any active user. Use this for every permission hypothesis: it goes through the real permission checks, which `*LocalService` calls skip.
- **Locale**: pass `headers={"Accept-Language": "ja-JP"}`; for writes, `Content-Language` and the `*_i18n` fields.
- **Raw bytes** (documents, images): `portal.rest("GET", url, raw=True)`; uploads go as `multipart/form-data` (build it by hand, or create the file in Groovy).
- **Batch** endpoints (`/o/headless-batch-engine/...`, `.../batch`) are a separate code path from single-item endpoints; a bug in one is a related-issue hypothesis for the other.
- **JSON-WS**: `portal.jsonws("journal.journalarticle/get-article", groupId=..., articleId=...)`. List the methods at `/api/jsonws?contextName=...` in a browser or with `portal.fetch`.

## Browser Patterns (`scripts/browser/lr.mjs`)

Set up once per machine: `python3 -I SKILL_DIR/scripts/setup_browser.py` (copies a cached `playwright-core`; `--install` downloads it, which needs the network: ask the user first). `probe_portal.py` reports whether the browser channel works. A repository's runtime copy (`qa/journeys/lib`) sets itself up instead: its `lr.mjs` runs `lib/setup_browser.py` on first use, which installs the `playwright-core` version `lib/package.json` pins, and Chromium, with no prompt.

```js
const lr = await import(process.env.LR_BROWSER_LIB);

await lr.run('LPP-12345', async ({ page, goto, step, check, note, images, shot, saveHtml, params, consoleErrors, networkErrors }) => {
	step('4.2 Review Changes');
	await goto(params.reviewUrl);                          // waits for the network to settle
	const broken = (await images(page)).filter((i) => i.visible && !i.ok);
	check('images load', [], broken.map((i) => i.src));
	await shot(page, 'review');
}, { locale: 'ja-JP' });
```

- `run` signs in through the login form as `LIFERAY_USER` (or `login(page, email, pw)` for another user; pass `{ signIn: false }` for guest) and records, for the whole run, every console error (`@@CONSOLE`), uncaught page error, failed request and response `>= 400` (`@@NET`). Those are evidence even when the checks pass: report them.
- `images(page)` covers every frame: Publications, Web Content preview and many diff views render inside iframes.
- Prefer role and text locators (`page.getByRole('button', { name: 'Publish' })`) over CSS ids, which carry portlet namespaces and change between versions. When you need a namespace, read it from the page (`data-fm-namespace`, `Liferay.Util.ns`).
- Localized URLs: `goto('/ja' + path)` or `{ locale: 'ja-JP' }`. The two are different code paths (URL prefix vs browser `Accept-Language`); test the one the ticket used, then the other as a variant.
- Wait for a condition, never for time: `await page.waitForSelector(...)`, `await page.waitForResponse((r) => r.url().includes('/o/...'))`.
- `shot(page, name)` and `saveHtml(page, name)` write into `<script>.artifacts/`. Take one at the deciding moment of every browser script, and link it from the report.
- Browser parts take parameters from the `.py` caller: `s.browser("observe.part.mjs", reviewUrl=url)` → `params.reviewUrl`.

## Mixing Channels Safely

- One scenario, one run id: pass `s.run_id` to every part, and name everything with it.
- State made through one channel may not be visible to another yet: indexing, the cache cluster and the scheduler are asynchronous. Poll (REST or Groovy) until the state is there before you open the page.
- Groovy runs as the console's administrator; REST and browser run as whoever signs in. When a symptom depends on the user, build as the admin and observe as the user from the ticket.
- The runner snapshots the portal log before and after each top-level script, so parts are covered automatically.
