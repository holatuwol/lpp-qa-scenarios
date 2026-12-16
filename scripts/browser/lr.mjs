// Browser helper for .mjs scenarios (Playwright, Chromium, headless).
//
// Use from a scenario script:
//   const lr = await import(process.env.LR_BROWSER_LIB);
//   await lr.run('LPP-12345', async ({ page, step, check, verdict, note }) => { ... });
//
// The runner (run.py) and liferay.py's browser() set LIFERAY_URL / LIFERAY_USER /
// LIFERAY_PASSWORD (the default instance), LIFERAY_INSTANCE_URL / LIFERAY_INSTANCE_USER /
// LIFERAY_INSTANCE_PASSWORD (the instance the scenario runs in: a *.localhost virtual host,
// or the default instance again) / LR_ARTIFACTS / LR_PARAMS. URL, USER and PASSWORD below are
// the instance's: never hard-code a host, port or admin email in a scenario. Output follows the same protocol as
// the Groovy template: "-- step", "@@CHECK", one "@@RESULT", plus:
//   @@CONSOLE <type> <text>          browser console errors and uncaught page errors
//   @@NET <status|FAILED> <method> <url>   failed requests and responses >= 400
//   @@SHOT <file>                    screenshot saved in LR_ARTIFACTS
//   @@STATE key=value ...            optional: state no probe can see (see traces.py)
//
// While LR_TRACE names a file, every final response a traced context receives (redirects
// folded into the request that started them), every check and every state() is appended
// to it as JSON lines, for traces.py. run()'s context is traced, and so is every context
// that signs in through login(); call trace(context) for any other context.

import { spawnSync } from 'node:child_process';
import crypto from 'node:crypto';
import dns from 'node:dns';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

// RFC 6761: *.localhost is the loopback host. Chromium resolves it so; Node (Playwright's
// APIRequestContext, fetch) asks the system resolver, which often does not.
const isLoopbackName = (host) => typeof host === 'string' && host.toLowerCase().replace(/\.$/, '').endsWith('.localhost');
const originalLookup = dns.lookup;
dns.lookup = (host, ...rest) => originalLookup.call(dns, isLoopbackName(host) ? 'localhost' : host, ...rest);
const originalPromisesLookup = dns.promises.lookup;
dns.promises.lookup = (host, ...rest) => originalPromisesLookup.call(dns.promises, isLoopbackName(host) ? 'localhost' : host, ...rest);

// In the runtime copy (qa/journeys/lib: a package.json pinning playwright-core next to
// setup_browser.py), install playwright-core and Chromium on first use, so a clone of the
// repository needs nothing installed by hand. node_modules is not committed.
const LIB_DIR = path.dirname(path.dirname(fileURLToPath(import.meta.url)));

function setUpRuntimeCopy() {
	const setup = path.join(LIB_DIR, 'setup_browser.py');
	const packageJson = path.join(LIB_DIR, 'package.json');
	if (!fs.existsSync(setup) || !fs.existsSync(packageJson)) {
		return;
	}
	let pin = '';
	let marker = '';
	try {
		pin = JSON.parse(fs.readFileSync(packageJson, 'utf8')).dependencies['playwright-core'];
		marker = fs.readFileSync(path.join(LIB_DIR, 'node_modules', '.lr-browser-ready'), 'utf8').trim();
	}
	catch {
		// not set up yet
	}
	if (pin && marker === pin) {
		return;
	}
	const python = process.env.PYTHON || (process.platform === 'win32' ? 'python' : 'python3');
	const result = spawnSync(python, ['-I', setup], { encoding: 'utf8' });
	const output = ((result.stdout || '') + (result.stderr || '')).trim();
	for (const line of output.split('\n').filter(Boolean)) {
		console.log(line.startsWith('@@') ? line : `@@SETUP ${line}`);
	}
	if (result.error || result.status !== 0) {
		console.log('@@RESULT ERROR the browser could not be set up: ' + (result.error
			? `could not run ${python} (${result.error.message}); install Python 3, or set PYTHON`
			: 'see the @@SETUP lines above; python3 -I qa/journeys/lib/setup_browser.py shows it again'));
		process.exit(4);
	}
}

setUpRuntimeCopy();

// The host platform setup_browser.py had to download Chromium for (a newer OS than this
// playwright-core knows): Playwright looks for the browser under that platform's name.
try {
	const platform = fs.readFileSync(path.join(LIB_DIR, 'node_modules', '.lr-host-platform'), 'utf8').trim();
	if (platform && !process.env.PLAYWRIGHT_HOST_PLATFORM_OVERRIDE) {
		process.env.PLAYWRIGHT_HOST_PLATFORM_OVERRIDE = platform;
	}
}
catch {
	// none needed
}

let chromium;
try {
	({ chromium } = await import('playwright-core'));
}
catch (error) {
	console.log('@@RESULT ERROR playwright-core is not installed: run the skill\'s scripts/setup_browser.py, or, '
		+ 'without the skill, python3 -I qa/journeys/lib/setup_browser.py (see qa/journeys/lib/README.md)');
	process.exit(4);
}

export const URL = (process.env.LIFERAY_INSTANCE_URL || process.env.LIFERAY_URL || 'http://localhost:8080').replace(/\/$/, '');
export const USER = process.env.LIFERAY_INSTANCE_USER || process.env.LIFERAY_USER || 'test@liferay.com';
export const PASSWORD = process.env.LIFERAY_INSTANCE_PASSWORD || process.env.LIFERAY_PASSWORD || 'test';
export const VIRTUAL_HOST = process.env.LIFERAY_VIRTUAL_HOST || '';
export const ARTIFACTS = process.env.LR_ARTIFACTS || path.resolve('artifacts');

export function params() {
	return JSON.parse(process.env.LR_PARAMS || '{}');
}

const LOGIN_NS = '_com_liferay_login_web_portlet_LoginPortlet_';

const TRACE = process.env.LR_TRACE || '';
const traced = new WeakMap();
let traceSeq = 0;
const STATIC = /(\/combo\?|\/o\/frontend-|\/o\/js[_/]|\.js(\?|$)|\.woff2?(\?|$)|\.ttf(\?|$)|\.map(\?|$))/;

export function traceEvent(event) {
	if (!TRACE) {
		return;
	}
	try {
		fs.appendFileSync(TRACE, JSON.stringify({ ...event, t: Date.now() }) + '\n');
	}
	catch (error) {
		// tracing never breaks a scenario
	}
}

function localUrl(url) {
	try {
		const u = new globalThis.URL(url);
		return u.pathname + u.search;
	}
	catch (error) {
		return url;
	}
}

// Record every final response of a browser context, as the user it signed in as.
export function trace(context, who = 'guest') {
	if (traced.has(context)) {
		traced.get(context).who = who === 'guest' ? traced.get(context).who : who;
		return context;
	}
	const info = { who };
	traced.set(context, info);
	context.on('response', (response) => {
		const request = response.request();
		const status = response.status();
		if (status >= 300 && status < 400) {
			return;
		}
		if (['script', 'font', 'media', 'websocket', 'eventsource', 'manifest'].includes(request.resourceType()) || STATIC.test(request.url())) {
			return;
		}
		let first = request;
		while (first.redirectedFrom()) {
			first = first.redirectedFrom();
		}
		const headers = response.headers();
		const ct = (headers['content-type'] || '').split(';')[0].trim();
		const id = `b${process.pid}-${++traceSeq}`;
		// Written now, so it lands before the checks that follow; the fingerprint of an image
		// body follows as its own event once the body is in (traces.py merges it by id).
		traceEvent({
			k: 'req', ch: 'browser', m: request.method(), url: localUrl(first.url()),
			final: first === request ? null : localUrl(request.url()), status, ct, who: info.who, id,
		});
		if (TRACE && status >= 200 && status < 300 && ct.startsWith('image/')) {
			response.body().then(
				(body) => traceEvent({ k: 'fp', id, fp: crypto.createHash('sha256').update(body).digest('hex').slice(0, 16) }),
				() => {},
			);
		}
	});
	context.on('requestfailed', (request) => {
		if (request.resourceType() === 'script' || STATIC.test(request.url())) {
			return;
		}
		traceEvent({ k: 'req', ch: 'browser', m: request.method(), url: localUrl(request.url()), status: 'FAILED', ct: '', who: info.who });
	});
	return context;
}

export function state(kv) {
	const text = Object.entries(kv).map(([k, v]) => `${k}=${v}`).join(' ');
	console.log(`@@STATE ${text}`);
	traceEvent({ k: 'state', ch: 'browser', kv: Object.fromEntries(Object.entries(kv).map(([k, v]) => [k, String(v)])) });
}

// Screens the portal puts between sign-in and everything else, which only a person may complete
// (the same list as BLOCKING_SCREENS in liferay.py).
const BLOCKING_SCREENS = {
	'/c/portal/update_password': 'change their password',
	'/c/portal/update_terms_of_use': 'accept the terms of use',
	'/c/portal/update_reminder_query': 'set a password reminder question',
	'/c/portal/verify_email_address': 'verify their email address',
};

// Added to the password-change stop (the same text as HYPERSONIC_WARNING in liferay.py).
const HYPERSONIC_WARNING = 'This often happens when the portal runs on its embedded Hypersonic database. Suggest to the user that they consider an actual database instead (MySQL, PostgreSQL, MariaDB, SQL Server or DB2; in Liferay Environment Composer, enable one in gradle.properties, such as lr.docker.environment.service.enabled[mysql]=true); switching is their decision, not yours.';

// Thrown by login() on a blocking screen: run() prints "@@STOP <message>" and exits with code 5.
export class SignInBlocked extends Error {
	constructor(user, screen) {
		super(`The portal at ${URL} requires ${user} to ${BLOCKING_SCREENS[screen]} before anything else: the sign-in was ` +
			`redirected to ${screen}. A person has to do this. Do not change the password, accept anything, edit the ` +
			`database or the portal's properties, or work around it in any other way. Stop here, tell the user, and ask ` +
			`them to sign in at ${URL}/c/portal/login as ${user}, complete that screen, and run the script again.` +
			(screen === '/c/portal/update_password' ? ` ${HYPERSONIC_WARNING}` : ''));
		this.name = 'SignInBlocked';
	}
}

// Sign in through the real login form. Use for any user (pass email/password).
export async function login(page, email = USER, password = PASSWORD) {
	trace(page.context(), email);
	await page.goto(`${URL}/c/portal/login`, { waitUntil: 'domcontentloaded' });
	await page.locator(`#${LOGIN_NS}login`).first().fill(email);
	await page.locator(`#${LOGIN_NS}password`).first().fill(password);
	// The form is "loginForm" in 7.4 / DXP 202x and "fm" in older versions.
	await page.locator(`#${LOGIN_NS}loginForm button[type=submit], #${LOGIN_NS}fm button[type=submit]`).first().click();
	await page.waitForFunction(
		(screens) => (window.themeDisplay && themeDisplay.isSignedIn()) || screens.some((s) => location.pathname.endsWith(s)),
		Object.keys(BLOCKING_SCREENS), { timeout: 30000 });
	const screen = Object.keys(BLOCKING_SCREENS).find((s) => new globalThis.URL(page.url()).pathname.endsWith(s));
	if (screen) {
		throw new SignInBlocked(email, screen);
	}
}

// Every <img> in the page and all its frames (review screens often render in iframes).
export async function images(page) {
	const result = [];
	for (const frame of page.frames()) {
		let list = [];
		try {
			list = await frame.$$eval('img', (imgs) => imgs.map((i) => ({
				src: i.currentSrc || i.src,
				complete: i.complete,
				width: i.naturalWidth,
				visible: !!(i.offsetWidth || i.offsetHeight || i.getClientRects().length),
			})));
		}
		catch (error) {
			continue;
		}
		for (const i of list) {
			result.push({ ...i, frame: frame.url(), ok: i.complete && i.width > 0 });
		}
	}
	return result;
}

// Wait until the network is quiet; Liferay pages keep some long-poll requests, so cap it.
export async function settle(page, ms = 15000) {
	try {
		await page.waitForLoadState('networkidle', { timeout: ms });
	}
	catch (error) {
		// keep going: some pages never go idle
	}
}

export async function shot(page, name) {
	fs.mkdirSync(ARTIFACTS, { recursive: true });
	const file = path.join(ARTIFACTS, `${name.replace(/[^\w.-]+/g, '_')}.png`);
	await page.screenshot({ path: file, fullPage: true });
	console.log(`@@SHOT ${file}`);
	return file;
}

export async function saveHtml(page, name) {
	fs.mkdirSync(ARTIFACTS, { recursive: true });
	const file = path.join(ARTIFACTS, `${name.replace(/[^\w.-]+/g, '_')}.html`);
	fs.writeFileSync(file, await page.content());
	console.log(`@@HTML ${file}`);
	return file;
}

// Run a scenario: launches Chromium, signs in, collects console and network errors,
// prints the verdict, closes the browser. body receives the context object below.
export async function run(key, body, { signIn = true, locale = 'en-US', headless = true } = {}) {
	const runId = `qa-${key}-${Date.now()}`;
	const failures = [];
	const consoleErrors = [];
	const networkErrors = [];
	const cleanups = [];
	let result = null;

	const step = (name) => console.log(`-- ${name}`);
	const note = (text) => console.log(`   ${text}`);
	// For MANUAL_CHECK only: open the end state, screenshot it, and print what to look for.
	// The person looks at the screenshot (or the URL); they never repeat any step.
	const look = async (url, correct, broken) => {
		const target = url.startsWith('http') ? url : URL + url;
		await page.goto(target, { waitUntil: 'domcontentloaded' });
		await settle(page);
		const file = await shot(page, `look-${Date.now()}`);
		console.log(`@@LOOK ${target} :: ${correct} :: ${broken} :: ${file}`);
	};
	const check = (what, expected, actual) => {
		const pass = JSON.stringify(expected) === JSON.stringify(actual);
		console.log(`@@CHECK ${pass ? 'PASS' : 'FAIL'} ${what} expected=${JSON.stringify(expected)} actual=${JSON.stringify(actual)}`);
		traceEvent({ k: 'check', ch: 'browser', ok: pass, what: String(what).slice(0, 200) });
		if (!pass) {
			failures.push(what);
		}
		return pass;
	};
	const verdict = (value, reason) => {
		if (result === null) {
			result = value;
			console.log(`@@RESULT ${value} ${reason}`);
		}
	};

	const browser = await chromium.launch({ headless });
	const context = await browser.newContext({ locale, ignoreHTTPSErrors: true, viewport: { width: 1440, height: 1000 } });
	trace(context);
	const page = await context.newPage();

	page.on('console', (message) => {
		if (message.type() === 'error') {
			consoleErrors.push(message.text());
			console.log(`@@CONSOLE error ${message.text().slice(0, 500)}`);
		}
	});
	page.on('pageerror', (error) => {
		consoleErrors.push(String(error));
		console.log(`@@CONSOLE pageerror ${String(error).slice(0, 500)}`);
	});
	page.on('requestfailed', (request) => {
		const failure = request.failure();
		if (failure && /ERR_ABORTED/.test(failure.errorText)) {
			return;
		}
		networkErrors.push({ status: 'FAILED', url: request.url() });
		console.log(`@@NET FAILED ${request.method()} ${request.url()} ${failure ? failure.errorText : ''}`);
	});
	page.on('response', (response) => {
		if (response.status() >= 400) {
			networkErrors.push({ status: response.status(), url: response.url() });
			console.log(`@@NET ${response.status()} ${response.request().method()} ${response.url()}`);
		}
	});

	console.log(`run=${runId} url=${URL} user=${USER} locale=${locale}`);

	const ctx = {
		URL, browser, check, cleanups, consoleErrors, context, images, login, look, networkErrors, note,
		page, params: params(), runId, saveHtml, settle, shot, state, step, trace, verdict,
		goto: async (p, opts = {}) => {
			const response = await page.goto(p.startsWith('http') ? p : URL + p, { waitUntil: 'domcontentloaded', ...opts });
			await settle(page);
			return response;
		},
	};

	try {
		if (signIn) {
			step('sign in');
			await login(page);
		}
		await body(ctx);
		if (failures.length) {
			verdict('REPRODUCED', `failed checks: ${failures.join(', ')}`);
		}
		else {
			verdict('NOT_REPRODUCED', 'all checks passed');
		}
	}
	catch (error) {
		if (error instanceof SignInBlocked) {
			console.log(`@@STOP ${error.message}`);
			process.exitCode = 5;
		}
		console.log(error && error.stack ? error.stack : String(error));
		try {
			await shot(page, 'error');
		}
		catch (ignored) {
			// page may be gone
		}
		verdict('ERROR', `${error && error.name}: ${error && error.message}`.split('\n')[0]);
	}
	finally {
		// LR_CLEANUP from run.py: keep (default), on-pass, or always. MANUAL_CHECK always keeps.
		const mode = ['always', 'on-pass', 'keep'].includes(process.env.LR_CLEANUP) ? process.env.LR_CLEANUP : 'keep';
		const clean = result !== 'MANUAL_CHECK' && (mode === 'always' || (mode === 'on-pass' && result === 'NOT_REPRODUCED'));
		if (clean) {
			for (const cleanup of cleanups.reverse()) {
				try {
					await cleanup();
				}
				catch (error) {
					console.log(`cleanup failed: ${error}`);
				}
			}
		}
		else {
			console.log(`@@KEPT ${runId} cleanup=${mode} result=${result}`);
		}
		console.log(`@@SUMMARY console_errors=${consoleErrors.length} network_errors=${networkErrors.length}`);
		await browser.close();
	}
}
