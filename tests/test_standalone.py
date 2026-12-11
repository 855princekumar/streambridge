"""Standalone mode (2.3.0): StreamBridge's own sign-in, without EdgeShell."""
import json
import os
import stat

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


def sign_in(c, user, pw):
    return c.post('/api/login', headers=X, json={'user': user, 'password': pw})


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
