"""Standalone mode (2.3.0): StreamBridge's own sign-in, without EdgeShell."""
import json
import os
import re
import socket
import stat
import threading
import urllib.request

import pytest
from test_streambridge import CAM, JPEG, TOKEN, sb  # noqa: F401  (fixture)

X = {'X-Requested-With': 'streambridge'}


@pytest.fixture
def alone(sb, monkeypatch):  # noqa: F811
    monkeypatch.setenv('SB_STANDALONE', '1')
    app, c, calls, store, relay, web = sb
    from streambridge import standalone
    standalone._fails.clear()
    standalone.set_user('boss', 'admin', 'a-long-admin-pass')
    standalone.set_user('guard', 'viewer', 'a-long-viewer-pass')
    return c, standalone


def csrf(c):
    """Open the sign-in page like a browser: the client keeps its sb_csrf cookie; return the form's value."""
    page = c.get('/login').get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)


def sign_in(c, user, pw):
    return c.post('/api/login', headers=X, json={'user': user, 'password': pw, 'csrf_token': csrf(c)})


def test_off_by_default(sb):  # noqa: F811
    _, c, *_ = sb
    assert c.get('/login').status_code == 401 and c.post('/api/login', headers=X, json={}).status_code == 401


def test_sign_in_page_and_nothing_without_a_session(alone):
    c, _ = alone
    r = c.get('/')
    assert r.status_code == 302 and r.headers['Location'].endswith('login')
    assert c.get('/login').status_code == 200 and b'Sign in' in c.get('/login').data
    assert c.get('/static/login.js').status_code == 200
    for path in ('/api/cameras', '/api/status', '/stream/x.mjpg', '/snapshot/x.jpg'):
        assert c.get(path).status_code == 401, path
    assert c.post('/api/login', json={'user': 'boss', 'password': 'a-long-admin-pass'}).status_code == 403   # no custom header


def test_admin_and_viewer_sessions(alone):
    c, _ = alone
    r = sign_in(c, 'boss', 'a-long-admin-pass')
    assert r.status_code == 200 and r.get_json()['role'] == 'admin'
    cookie = r.headers['Set-Cookie']
    assert 'HttpOnly' in cookie and 'SameSite=Strict' in cookie and 'a-long' not in cookie
    page = c.get('/').get_data(as_text=True)
    assert 'data-admin="1"' in page and 'id="signOut"' in page and 'boss' in page
    assert c.post('/api/cameras', headers=X, json=CAM).status_code == 201
    assert c.post('/api/cameras', json=CAM).status_code == 403                       # still needs the custom header
    c.post('/api/logout', headers=X)
    assert c.get('/api/cameras').status_code == 401
    assert sign_in(c, 'guard', 'a-long-viewer-pass').get_json()['role'] == 'viewer'
    assert 'data-admin="0"' in c.get('/').get_data(as_text=True)
    listed = c.get('/api/cameras').get_json()
    assert listed['admin'] is False and '192.168.1.40' not in json.dumps(listed)
    r = c.post('/api/cameras', headers=X, json=CAM)
    assert r.status_code == 403 and 'administrator' in r.get_json()['message']


def test_wrong_passwords_are_limited_and_cookies_cannot_be_forged(alone):
    c, standalone = alone
    assert sign_in(c, 'nobody', 'whatever-password').status_code == 401
    for _ in range(4):
        assert sign_in(c, 'boss', 'wrong-password-here').status_code == 401
    assert sign_in(c, 'boss', 'a-long-admin-pass').status_code == 429             # five failures: wait
    standalone._fails.clear()
    good = standalone.make_cookie('guard', 'viewer')
    body, sig = good.rsplit('.', 1)
    import base64
    forged = base64.urlsafe_b64encode(json.dumps({'u': 'guard', 'r': 'admin', 'e': 9999999999}).encode()).decode()
    assert standalone.read_cookie(forged + '.' + sig) is None
    assert standalone.read_cookie(good) == ('guard', 'viewer')
    standalone.remove_user('guard')
    assert standalone.read_cookie(good) is None                                      # a removed account signs out


def test_accounts_are_hashed_and_private(alone):
    _, standalone = alone
    from streambridge import config
    path = os.path.join(config.DATA, 'users.json')
    text = open(path).read()
    assert 'a-long-admin-pass' not in text and 'scrypt$' in text
    if os.name == 'posix':
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    for name, role, pw in (('x y', 'admin', 'a-long-password'), ('ok', 'root', 'a-long-password'), ('ok', 'admin', 'short')):
        with pytest.raises(ValueError):
            standalone.set_user(name, role, pw)


def test_the_command_line_adds_users(alone, monkeypatch, capsys):
    _, standalone = alone
    from streambridge import main
    monkeypatch.setenv('SB_PASSWORD', 'another-long-pass')
    assert main.users(['set-user', 'ops', 'viewer']) == 0
    assert standalone.load_users()['ops']['role'] == 'viewer'
    assert main.users(['remove-user', 'ops']) == 0 and 'ops' not in standalone.load_users()
    assert main.users(['set-user', 'ops', 'god']) == 1


def test_edgeshell_mode_is_unchanged_with_standalone_on(alone):
    c, _ = alone
    h = {'X-StreamBridge-Token': TOKEN, 'X-StreamBridge-Role': 'admin'}
    assert c.get('/', headers=h).status_code == 200 and 'id="signOut"' not in c.get('/', headers=h).get_data(as_text=True)
    assert JPEG


def test_sign_in_needs_the_csrf_token_of_its_page(alone):
    c, _ = alone
    page = c.get('/login')
    assert page.headers['X-Frame-Options'] == 'DENY'
    cookie = page.headers['Set-Cookie']
    assert cookie.startswith('sb_csrf=') and 'HttpOnly' in cookie and 'SameSite=Strict' in cookie
    good = re.search(r'name="csrf_token" value="([^"]+)"', page.get_data(as_text=True)).group(1)
    body = {'user': 'boss', 'password': 'a-long-admin-pass'}
    assert c.post('/api/login', headers=X, json=body).status_code == 403                          # missing
    assert c.post('/api/login', headers=X, json=dict(body, csrf_token='')).status_code == 403     # empty
    assert c.post('/api/login', headers=X, json=dict(body, csrf_token=good + 'x')).status_code == 403  # mismatch
    assert c.post('/api/login', headers=X, json=dict(body, csrf_token=123)).status_code == 403    # not a string
    ok = c.post('/api/login', headers=X, json=dict(body, csrf_token=good))                        # match
    assert ok.status_code == 200 and ok.get_json()['role'] == 'admin'
    assert any(h.startswith('sb_csrf=;') for h in ok.headers.getlist('Set-Cookie'))               # used up
    c.delete_cookie('sb_csrf')
    assert c.post('/api/login', headers=X, json=dict(body, csrf_token=good)).status_code == 403   # no cookie


def test_refused_csrf_tries_do_not_count_as_wrong_passwords(alone):
    c, _ = alone
    c.get('/login')
    for _ in range(8):
        assert c.post('/api/login', headers=X, json={'user': 'boss', 'password': 'x'}).status_code == 403
    assert sign_in(c, 'boss', 'a-long-admin-pass').status_code == 200


def _serve(app, trusted_proxy):
    """The real waitress server, as main.py starts it, on a free 127.0.0.1 port."""
    from waitress import create_server

    from streambridge.main import proxy_options
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    server = create_server(app, host='127.0.0.1', port=port, threads=4, **proxy_options(trusted_proxy))
    threading.Thread(target=server.run, daemon=True).start()
    return server, f'http://127.0.0.1:{port}'


def _real_sign_in(base, extra_headers):
    opener = urllib.request.build_opener()
    page = opener.open(urllib.request.Request(base + '/login', headers=extra_headers))
    jar = page.headers.get_all('Set-Cookie')
    token = re.search(r'name="csrf_token" value="([^"]+)"', page.read().decode()).group(1)
    req = urllib.request.Request(base + '/api/login', method='POST', data=json.dumps(
        {'user': 'boss', 'password': 'a-long-admin-pass', 'csrf_token': token}).encode(), headers=dict(
        extra_headers, **X, **{'Content-Type': 'application/json', 'Cookie': jar[0].split(';')[0]}))
    resp = opener.open(req)
    return jar[0], [h for h in resp.headers.get_all('Set-Cookie') if h.startswith('sb_session=')][0]


@pytest.mark.parametrize('trusted, secure', [('127.0.0.1', True), ('198.51.100.7', False), ('', False)])
def test_secure_cookie_from_the_trusted_proxy_only_with_real_waitress(alone, sb, trusted, secure):  # noqa: F811
    app = sb[0]
    server, base = _serve(app, trusted)
    try:
        pre, session = _real_sign_in(base, {'X-Forwarded-Proto': 'https'})
    finally:
        server.close()
    for cookie in (pre, session):
        assert ('; Secure' in cookie) is secure, cookie
        assert 'HttpOnly' in cookie and 'SameSite=Strict' in cookie


def test_cookie_secure_can_be_forced(alone, sb, monkeypatch):  # noqa: F811
    from streambridge import config
    monkeypatch.setattr(config, 'COOKIE_SECURE', True)
    server, base = _serve(sb[0], '')
    try:
        pre, session = _real_sign_in(base, {})
    finally:
        server.close()
    assert '; Secure' in pre and '; Secure' in session


def test_the_limit_counts_the_client_behind_the_trusted_proxy(alone, sb):  # noqa: F811
    server, base = _serve(sb[0], '127.0.0.1')
    statuses = {}
    try:
        for client in ('203.0.113.1', '203.0.113.2'):
            for _ in range(6 if client.endswith('.1') else 1):
                page = urllib.request.urlopen(urllib.request.Request(base + '/login'))
                token = re.search(r'value="([^"]+)"', page.read().decode()).group(1)
                req = urllib.request.Request(base + '/api/login', method='POST', data=json.dumps(
                    {'user': 'boss', 'password': 'wrong-password', 'csrf_token': token}).encode(), headers=dict(
                    X, **{'Content-Type': 'application/json', 'X-Forwarded-For': client,
                          'Cookie': page.headers['Set-Cookie'].split(';')[0]}))
                try:
                    urllib.request.urlopen(req)
                except urllib.error.HTTPError as e:
                    statuses.setdefault(client, []).append(e.code)
    finally:
        server.close()
    assert statuses['203.0.113.1'] == [401] * 5 + [429]       # this client is paused
    assert statuses['203.0.113.2'] == [401]                   # another client behind the same proxy is not
