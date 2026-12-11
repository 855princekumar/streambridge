"""Standalone mode (2.3.0): StreamBridge with its own sign-in, for use without EdgeShell.

Off by default. With SB_STANDALONE=1 StreamBridge serves a sign-in page and
keeps its own accounts; with EdgeShell nothing changes (EdgeShell signs people
in and adds the token and the role itself).

  python run.py set-user NAME admin|viewer      add or change an account (asks for the password)
  python run.py remove-user NAME

Accounts live in the data folder (users.json, 0600): scrypt password hashes,
never the passwords. A session is a signed cookie (HMAC-SHA256 with a key kept
in the data folder), HttpOnly, SameSite=Strict, Secure on HTTPS, valid for 12
hours. Sign-in is limited to 5 failures per address per 5 minutes, and an
unknown name costs the same time as a wrong password.
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time

from . import config

COOKIE = 'sb_session'
SESSION_S = 12 * 3600
ROLES = ('admin', 'viewer')
MAX_FAILS, WINDOW_S = 5, 300
N, R, P = 2 ** 15, 8, 1                      # scrypt cost: about 32 MB and a few tens of ms per check
_fails = {}
_lock = threading.Lock()


def enabled():
    return os.environ.get('SB_STANDALONE', '').strip() == '1'


def _users_path():
    return os.path.join(config.DATA, 'users.json')


def _key():
    path = os.path.join(config.DATA, 'session-key')
    try:
        with open(path, encoding='utf-8') as f:
            k = f.read().strip()
        if len(k) >= 32:
            return k.encode()
    except OSError:
        pass
    k = secrets.token_urlsafe(48)
    config.write_private(path, k + '\n')
    return k.encode()


def load_users():
    try:
        with open(_users_path(), encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _hash(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    h = hashlib.scrypt(password.encode(), salt=salt, n=N, r=R, p=P, maxmem=128 * 1024 * 1024, dklen=32)
    return 'scrypt$%d$%d$%d$%s$%s' % (N, R, P, base64.b64encode(salt).decode(), base64.b64encode(h).decode())


def _check(password, stored):
    try:
        _, n, r, p, salt, h = stored.split('$')
        got = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p),
                             maxmem=128 * 1024 * 1024, dklen=32)
        return hmac.compare_digest(got, base64.b64decode(h))
    except (ValueError, TypeError):
        return False


_DUMMY = None


def set_user(name, role, password):
    if not name or not name.replace('-', '').replace('_', '').replace('.', '').isalnum() or len(name) > 32:
        raise ValueError('name: up to 32 letters, digits, dots, dashes or underscores')
    if role not in ROLES:
        raise ValueError('role: admin or viewer')
    if len(password) < 12:
        raise ValueError('password: at least 12 characters')
    users = load_users()
    users[name] = {'role': role, 'hash': _hash(password)}
    config.write_private(_users_path(), json.dumps(users, indent=1) + '\n')


def remove_user(name):
    users = load_users()
    if users.pop(name, None) is None:
        raise ValueError('no such user')
    config.write_private(_users_path(), json.dumps(users, indent=1) + '\n')


def throttled(addr):
    now = time.time()
    with _lock:
        recent = [t for t in _fails.get(addr, []) if now - t < WINDOW_S]
        _fails[addr] = recent
        return len(recent) >= MAX_FAILS


def sign_in(addr, name, password):
    """The role when the name and password are right, else None (counted as a failure)."""
    global _DUMMY
    users = load_users()
    u = users.get(name) if isinstance(name, str) else None
    if _DUMMY is None:
        _DUMMY = _hash('not-a-password-' + secrets.token_hex(8))
    ok = _check(password if isinstance(password, str) else '', (u or {}).get('hash') or _DUMMY)
    if ok and u and u.get('role') in ROLES:
        with _lock:
            _fails.pop(addr, None)
        return u['role']
    with _lock:
        _fails.setdefault(addr, []).append(time.time())
    return None


def make_cookie(name, role):
    body = base64.urlsafe_b64encode(json.dumps({'u': name, 'r': role, 'e': int(time.time()) + SESSION_S}).encode()).decode()
    sig = hmac.new(_key(), body.encode(), hashlib.sha256).hexdigest()
    return body + '.' + sig


def read_cookie(value):
    """(name, role) from a valid, unexpired session cookie of a user who still exists, else None."""
    try:
        body, sig = (value or '').rsplit('.', 1)
    except ValueError:
        return None
    if not hmac.compare_digest(sig, hmac.new(_key(), body.encode(), hashlib.sha256).hexdigest()):
        return None
    try:
        d = json.loads(base64.urlsafe_b64decode(body.encode()))
    except (ValueError, TypeError):
        return None
    users = load_users()
    if d.get('e', 0) < time.time() or d.get('u') not in users or users[d['u']].get('role') != d.get('r'):
        return None                                   # expired, or the account was removed or changed
    return d['u'], d['r']
