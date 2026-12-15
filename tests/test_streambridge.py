"""StreamBridge without a camera: a fake decoder stands in for PyAV.

Covers the token and CSRF guard, camera validation, passwords never leaving
the server, on-demand relays (start with the first viewer, stop when nobody
watches), recovery after a camera failure, the viewer cap, and errors in words
with no credentials in them."""
import json
import os
import threading
import time

import pytest

TOKEN = 'test-token-0123456789abcdef0123456789'
JPEG = b'\xff\xd8' + b'x' * 100 + b'\xff\xd9'


@pytest.fixture
def sb(tmp_path, monkeypatch):
    monkeypatch.setenv('APP_DATA', str(tmp_path))
    monkeypatch.setenv('SB_IDLE_S', '5')
    import importlib

    from streambridge import config, relay, store, web
    importlib.reload(config)
    for m in (store, relay, web):
        importlib.reload(m)
    monkeypatch.setattr(relay, 'BACKOFF', (0.05,))
    monkeypatch.setattr(config, 'IDLE_S', 0.3, raising=False)
    calls = {'opened': 0, 'urls': [], 'fail': 0}

    def fake(url, stop):
        calls['opened'] += 1
        calls['urls'].append(url)
        if calls['fail']:
            calls['fail'] -= 1
            raise RuntimeError(f"Server returned 401 Unauthorized (authorization failed): '{url}'")
        while not stop.is_set():
            yield JPEG
            time.sleep(0.02)
    monkeypatch.setattr(relay, 'decoder', lambda: ('fake', fake))
    app = web.create_app(TOKEN)
    return app, app.test_client(), calls, store, relay, web


V = {'X-StreamBridge-Token': TOKEN}                       # a viewer (monitor, operator): no role header
H = dict(V, **{'X-StreamBridge-Role': 'admin'})          # an administrator
W = dict(H, **{'X-Requested-With': 'streambridge'})
CAM = {'name': 'Gate', 'brand': 'tapo', 'host': '192.168.1.40', 'port': 554, 'path': 'stream2',
       'username': 'admin', 'password': 'p@ss#w/rd:1'}


def add(c, **kw):
    r = c.post('/api/cameras', headers=W, json=dict(CAM, **kw))
    assert r.status_code == 201, r.get_json()
    return r.get_json()['camera']['id']


def test_health_is_open_and_everything_else_needs_the_token(sb):
    _, c, *_ = sb
    assert c.get('/health').get_json()['ok']
    for path in ('/', '/api/cameras', '/api/status', '/stream/x.mjpg', '/snapshot/x.jpg', '/static/app.js'):
        assert c.get(path).status_code == 401, path
        assert c.get(path, headers={'X-StreamBridge-Token': 'wrong'}).status_code == 401, path
    assert c.get('/', headers=H).status_code == 200


def test_changes_need_the_custom_header(sb):
    _, c, *_ = sb
    assert c.post('/api/cameras', headers=H, json=CAM).status_code == 403          # a form from another site
    assert c.post('/api/cameras', headers=W, json=CAM).status_code == 201


def test_the_password_never_reaches_the_browser_and_is_kept_private(sb, tmp_path):
    _, c, _, store, *_ = sb
    cid = add(c)
    listed = c.get('/api/cameras', headers=H).get_json()['cameras'][0]
    assert listed['has_password'] and 'password' not in listed and 'p@ss' not in json.dumps(listed)
    assert c.put(f'/api/cameras/{cid}', headers=W, json=dict(CAM, name='Gate 2', password='')).status_code == 200
    assert store.get(cid)['password'] == 'p@ss#w/rd:1'                             # blank keeps the old one
    c.put(f'/api/cameras/{cid}', headers=W, json=dict(CAM, clear_password=True))
    assert store.get(cid)['password'] == ''
    if os.name == 'posix':
        assert oct(os.stat(tmp_path / 'cameras.json').st_mode & 0o777) == '0o600'


def test_the_address_is_encoded_so_a_password_cannot_redirect_it(sb):
    *_, store, _relay, _web = sb
    url = store.rtsp_url(dict(CAM, password='a@evil.example/x#y'))
    assert url == 'rtsp://admin:a%40evil.example%2Fx%23y@192.168.1.40:554/stream2'
    assert store.rtsp_url(CAM, False) == 'rtsp://192.168.1.40:554/stream2'
    assert store.rtsp_url(dict(CAM, host='fd7a:115c::1')).startswith('rtsp://admin:p%40ss%23w%2Frd%3A1@[fd7a:115c::1]:554/')


@pytest.mark.parametrize('field,value', [('host', '127.0.0.1'), ('host', '0.0.0.0'), ('host', 'localhost'),
                                         ('host', '224.0.0.1'), ('host', 'bad host'), ('port', 70000),
                                         ('path', '../etc'), ('name', ''), ('username', 'a\nb'), ('password', 'x' * 200)])
def test_bad_settings_are_refused(sb, field, value):
    _, c, _, store, *_ = sb
    r = c.post('/api/cameras', headers=W, json=dict(CAM, **{field: value}))
    assert r.status_code == 400 and r.get_json()['message'] in store.MESSAGES.values()        # a fixed text


def test_a_camera_is_pulled_only_while_watched(sb):
    _, c, calls, _, relay, _ = sb
    cid = add(c)
    assert calls['opened'] == 0                                                   # adding pulls nothing
    r = c.get(f'/stream/{cid}.mjpg', headers=H)
    it = iter(r.response)
    chunk = next(it)
    assert chunk.startswith(b'--sbframe') and JPEG in chunk and calls['opened'] == 1
    r.close()                                                                     # the viewer leaves
    rl = sb[0].extensions['relays'].get(cid)
    for _ in range(100):
        if rl.status()['state'] == 'idle':
            break
        time.sleep(0.05)
    assert rl.status()['state'] == 'idle' and rl.status()['viewers'] == 0         # stopped: nobody watches


def test_a_failing_camera_recovers_and_says_why_without_its_password(sb):
    app, c, calls, _, relay, _ = sb
    calls['fail'] = 2
    cid = add(c)
    rl = app.extensions['relays'].get(cid)
    assert rl.acquire()
    seen = set()
    for _ in range(200):
        st = rl.status()
        seen.add(st['state'])
        if st['error']:
            assert 'p@ss' not in st['error'] and 'refused the user name or password' in st['error']
        if st['state'] == 'live':
            break
        time.sleep(0.02)
    rl.release()
    assert 'live' in seen and calls['opened'] == 3                               # two failures, then live


def test_snapshot_and_the_viewer_cap(sb, monkeypatch):
    app, c, *_ = sb
    from streambridge import config
    cid = add(c)
    r = c.get(f'/snapshot/{cid}.jpg', headers=H)
    assert r.status_code == 200 and r.data == JPEG and r.mimetype == 'image/jpeg'
    monkeypatch.setattr(config, 'MAX_VIEWERS', 1)
    rl = app.extensions['relays'].get(cid)
    assert rl.acquire()
    assert c.get(f'/stream/{cid}.mjpg', headers=H).status_code == 503
    rl.release()


def test_removing_a_camera_stops_its_relay(sb):
    app, c, *_ = sb
    cid = add(c)
    rl = app.extensions['relays'].get(cid)
    assert rl.acquire()
    assert c.delete(f'/api/cameras/{cid}', headers=W).status_code == 200
    assert c.get(f'/stream/{cid}.mjpg', headers=H).status_code == 404
    assert c.delete(f'/api/cameras/{cid}', headers=W).status_code == 404


def test_errors_are_explained_and_scrubbed(sb):
    *_, relay, _ = sb
    cam = dict(CAM)
    assert 'refused the user name' in relay.explain(Exception('401 Unauthorized'), cam)
    assert 'no stream at /stream2' in relay.explain(Exception('404 Not Found'), cam)
    assert 'is RTSP turned on' in relay.explain(Exception('Connection refused'), cam)
    assert 'no answer from 192.168.1.40:554' in relay.explain(Exception('Connection timed out'), cam)
    assert relay.scrub("open 'rtsp://admin:secret@10.0.0.2:554/x' failed") == "open 'rtsp://***@10.0.0.2:554/x' failed"
    odd = relay.explain(Exception("weird failure at 'rtsp://admin:secret@10.0.0.2:554/x'"), cam)
    assert 'secret' not in odd and 'rtsp://' not in odd and 'did not give a picture' in odd    # never the raw error


def test_the_page_has_no_inline_script_and_a_strict_policy(sb):
    _, c, *_ = sb
    r = c.get('/', headers=H)
    page = r.get_data(as_text=True)
    assert '<script>' not in page and 'onclick=' not in page and 'style=' not in page
    csp = r.headers['Content-Security-Policy']
    assert "script-src 'self'" in csp and "frame-ancestors 'none'" in csp
    assert 'href="static/app.css"' in page and 'src="static/app.js"' in page        # relative: works under a prefix
    # 2.4.0: a Close button for EdgeShell's camera window, hidden until the script sees ?popup=1
    assert 'id="closeWin" hidden' in page
    js = c.get('/static/app.js', headers=H).get_data(as_text=True)
    assert "get('popup') === '1'" in js and 'document.fullscreenElement' in js and 'window.close()' in js


def test_the_manifest_is_a_valid_edgeshell_app():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    m = json.load(open(os.path.join(root, 'manifest.json'), encoding='utf-8'))
    from streambridge import config
    assert m['name'] == 'streambridge' and m['version'] == config.VERSION
    assert m['health']['http'].endswith(f":{m['env']['SB_PORT']}/health") and m['run'] == 'python run.py'
    assert 'groups' not in m                                                       # no hardware access needed


def test_concurrent_viewers_share_one_decoder(sb):
    app, c, calls, *_ = sb
    cid = add(c)
    rl = app.extensions['relays'].get(cid)
    ts = [threading.Thread(target=lambda: (rl.acquire(), rl.wait_frame(0, 2), rl.release())) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert calls['opened'] == 1


def test_viewers_watch_but_never_see_or_change_the_settings(sb):
    _, c, calls, *_ = sb
    cid = add(c)
    listed = c.get('/api/cameras', headers=V).get_json()
    assert listed['admin'] is False and set(listed['cameras'][0]) == {'id', 'name', 'status'}
    assert '192.168.1.40' not in json.dumps(listed) and 'stream2' not in json.dumps(listed)
    assert c.get('/api/cameras', headers=H).get_json()['cameras'][0]['host'] == '192.168.1.40'
    viewer_w = dict(V, **{'X-Requested-With': 'streambridge'})
    for method, path in (('post', '/api/cameras'), ('put', f'/api/cameras/{cid}'), ('delete', f'/api/cameras/{cid}'),
                         ('post', '/api/cameras/test')):
        r = getattr(c, method)(path, headers=viewer_w, json=CAM)
        assert r.status_code == 403 and 'administrator' in r.get_json()['message'], (method, path)
    for role in ('viewer', 'Admin ', 'ADMIN'):            # only the exact role counts, any case and spacing
        ok = role.strip().lower() == 'admin'
        r = c.post('/api/cameras/test', headers=dict(viewer_w, **{'X-StreamBridge-Role': role}), json={})
        assert (r.status_code != 403) == ok, role
    page = c.get('/', headers=V).get_data(as_text=True)
    assert 'data-admin="0"' in page and 'id="addBtn"' not in page and 'id="form"' not in page
    assert 'id="ctlLink"' not in page                      # 2.2.0: Node control is for administrators only
    page = c.get('/', headers=H).get_data(as_text=True)
    assert 'data-admin="1"' in page and 'id="addBtn"' in page and 'id="form"' in page
    assert 'id="ctlLink" hidden rel="noreferrer" referrerpolicy="no-referrer"' in page
    r = c.get(f'/stream/{cid}.mjpg', headers=V)            # but the video plays
    assert JPEG in next(iter(r.response)) and calls['opened'] == 1
    r.close()


def test_a_viewer_sees_why_a_camera_is_offline_without_its_address(sb):
    *_, web = sb
    cam = {'host': '192.168.8.162', 'port': 554, 'path': 'stream2'}
    said = web.hide_address('no answer from 192.168.8.162:554 (address, network or power)', cam)
    assert said == 'no answer from the camera (address, network or power)'
    assert web.hide_address('the camera has no stream at /stream2', cam) == 'the camera has no stream at that path'
