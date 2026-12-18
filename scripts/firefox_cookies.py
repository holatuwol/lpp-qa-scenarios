"""Read a site's cookies from Firefox, so sync scripts can reuse the browser's login session.

Firefox keeps persistent cookies unencrypted in each profile's cookies.sqlite, and session cookies (no expiry, such as
patcher.liferay.com's mod_auth_openidc_session and JSESSIONID) only in its session store
(sessionstore-backups/recovery.jsonlz4 while it runs, sessionstore.jsonlz4 after it closes), which is LZ4-compressed.
Both are copied or read without ever writing to the profile, so this works while Firefox is open.

Profiles are looked up in Windows Firefox (regular and Microsoft Store installs) as seen from WSL, then Linux Firefox.
Set FIREFOX_PROFILE to a profile folder to use only that one.
"""

from glob import glob
import json
import logging
from os import getenv
from os.path import expanduser, getmtime, isdir, join
from shutil import copy, rmtree
import sqlite3
from tempfile import mkdtemp

PROFILE_GLOBS = [
	'/mnt/c/Users/*/AppData/Roaming/Mozilla/Firefox/Profiles/*',
	'/mnt/c/Users/*/AppData/Local/Packages/Mozilla.Firefox_*/LocalCache/Roaming/Mozilla/Firefox/Profiles/*',
	expanduser('~/.mozilla/firefox/*'),
	expanduser('~/snap/firefox/common/.mozilla/firefox/*'),
]

SESSION_STORE_FILES = ['sessionstore-backups/recovery.jsonlz4', 'sessionstore.jsonlz4', 'sessionstore-backups/recovery.baklz4']

def get_firefox_profiles():
	profile = getenv('FIREFOX_PROFILE')

	if profile:
		return [profile]

	return [path for pattern in PROFILE_GLOBS for path in glob(pattern) if isdir(path)]

def lz4_block_decompress(src):
	dst = bytearray()
	i = 0

	while i < len(src):
		token = src[i]
		i += 1

		literal_length = token >> 4

		if literal_length == 15:
			while True:
				b = src[i]
				i += 1
				literal_length += b
				if b != 255:
					break

		dst += src[i:i + literal_length]
		i += literal_length

		if i >= len(src):
			break

		offset = src[i] | (src[i + 1] << 8)
		i += 2

		match_length = token & 15

		if match_length == 15:
			while True:
				b = src[i]
				i += 1
				match_length += b
				if b != 255:
					break

		match_length += 4
		start = len(dst) - offset

		for k in range(match_length):
			dst.append(dst[start + k])

	return bytes(dst)

def read_mozlz4(path):
	with open(path, 'rb') as f:
		data = f.read()

	# 8-byte 'mozLz40\0' magic, then the 4-byte decompressed size, then one LZ4 block
	if not data.startswith(b'mozLz40\0'):
		raise ValueError(f'{path} is not a mozlz4 file')

	return json.loads(lz4_block_decompress(data[12:]))

def cookie_matches_host(cookie_host, host):
	cookie_host = cookie_host.lstrip('.')
	return host == cookie_host or host.endswith('.' + cookie_host)

def read_sqlite_cookies(profile, host):
	if not glob(join(profile, 'cookies.sqlite')):
		return {}, 0

	tmp = mkdtemp()

	try:
		for name in ['cookies.sqlite', 'cookies.sqlite-wal']:
			for path in glob(join(profile, name)):
				copy(path, tmp)

		with sqlite3.connect(join(tmp, 'cookies.sqlite')) as con:
			rows = con.execute('SELECT host, name, value FROM moz_cookies WHERE originAttributes = \'\'').fetchall()
	finally:
		rmtree(tmp, ignore_errors=True)

	cookies = {name: value for cookie_host, name, value in rows if cookie_matches_host(cookie_host, host)}

	return cookies, getmtime(join(profile, 'cookies.sqlite'))

def read_session_store_cookies(profile, host):
	for name in SESSION_STORE_FILES:
		path = join(profile, name)

		if not glob(path):
			continue

		try:
			session = read_mozlz4(path)
		except Exception as e:
			logging.warning(f'could not read {path}: {e}')
			continue

		cookies = {
			cookie['name']: cookie.get('value', '') for cookie in session.get('cookies', [])
				if cookie_matches_host(cookie.get('host', ''), host) and not cookie.get('originAttributes', {}).get('userContextId')
		}

		return cookies, getmtime(path)

	return {}, 0

def get_firefox_cookies(host, names):
	"""Returns {name: value} for the named cookies Firefox has for host, all taken from the profile that has every one
	of them and was written to most recently. Returns None when no profile has them all."""

	candidates = []

	for profile in get_firefox_profiles():
		cookies = {}
		mtime = 0

		# session store first, so that cookies.sqlite (persistent cookies) wins when a name is in both
		for source in [read_session_store_cookies, read_sqlite_cookies]:
			source_cookies, source_mtime = source(profile, host)
			cookies.update(source_cookies)
			mtime = max(mtime, source_mtime)

		if all(name in cookies for name in names):
			candidates.append((mtime, profile, {name: cookies[name] for name in names}))

	if len(candidates) == 0:
		return None

	mtime, profile, cookies = max(candidates, key=lambda x: x[0])
	logging.info(f'using {host} cookies from Firefox profile {profile}')

	return cookies
