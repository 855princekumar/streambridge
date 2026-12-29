"""The web side: the camera page, a small JSON API, MJPEG streams and snapshots.

Every request but /health must carry the shared token in X-StreamBridge-Token.
The fleet controller adds it after its own sign-in and role check, so a
browser never holds it and nothing reaches the cameras around the controller.
Changes (POST, PUT, DELETE) must also carry X-Requested-With: streambridge, a
header another site cannot make a browser send.

Roles (2.1.0): the controller says who is watching in X-StreamBridge-Role.
Only `admin` adds, tests, changes or removes cameras and sees their address,
user and path; anyone else (no header included) is a viewer: names, status and
video only, with addresses taken out of the error texts too.

Standalone (2.3.0, SB_STANDALONE=1): StreamBridge signs people in itself
(standalone.py) and the session carries the role; the token header still works
for a controller in front.

Links are relative: the page works at / when run by hand and at
/camera/<node>/ behind the controller.
"""
import hmac
import logging
import secrets
import threading
import time

from flask import Flask, Response, abort, g, jsonify, redirect, render_template, request

from . import config, relay, standalone, store

log = logging.getLogger('streambridge.web')
BOUNDARY = 'sbframe'
MAX_VIEW_S = 3600            # a stream ends after an hour; the page reconnects by itself
KEEPALIVE_S = 5              # resend the last frame this often when nothing new came
ROLE_HEADER = 'X-StreamBridge-Role'
CSRF_COOKIE = 'sb_csrf'      # standalone sign-in: a pre-session anti-CSRF value, also in the form
CSRF_S = 600


def secure_cookie():
    """Mark cookies Secure on HTTPS: TLS here, X-Forwarded-Proto: https from the trusted proxy (waitress
    believes it only from SB_TRUSTED_PROXY), or always with SB_COOKIE_SECURE=1."""
    return config.COOKIE_SECURE or request.is_secure


def is_admin():
    """Set by the fleet controller (nginx sets the header itself, so a browser cannot), or, standalone, by
    the signed session."""
    if getattr(g, 'session_role', None):
        return g.session_role == 'admin'
    return request.headers.get(ROLE_HEADER, '').strip().lower() == 'admin'


def for_viewer(cam, status):
    """What a viewer may see of a camera: its name and state, no address, user or path."""
    st = dict(status or {})
    if st.get('error'):
        st['error'] = hide_address(st['error'], cam)
    return {'id': cam['id'], 'name': cam['name'], 'status': st}


def hide_address(text, cam):
    """An error text without the camera's address or stream path."""
    host, port, path = cam.get('host') or '', cam.get('port'), cam.get('path') or ''
    if host:
        text = text.replace(f'{host}:{port}', 'the camera').replace(host, 'the camera')
    if path:
        text = text.replace(f'/{path}', 'that path')
    return text


def create_app(token=None, relays=None):
    app = Flask(__name__)
    app.config['MAX_CONTENT_LENGTH'] = 16 * 1024
    token = token or config.token()
    relays = relays or relay.Relays()
    app.extensions['relays'] = relays

    @app.before_request
    def _guard():
        if request.path == '/health':
            return None
        given = request.headers.get('X-StreamBridge-Token', '')
        if given and hmac.compare_digest(given.encode(), token.encode()):
            pass                                          # through the controller (EdgeShell)
        elif standalone.enabled():
            if request.path in ('/login', '/api/login') or request.path.startswith('/static/'):
                if request.method not in ('GET', 'HEAD') and request.headers.get('X-Requested-With') != 'streambridge':
                    abort(403)
                return None
            who = standalone.read_cookie(request.cookies.get(standalone.COOKIE))
            if not who:
                if request.method == 'GET' and not request.path.startswith(('/api/', '/stream/', '/snapshot/')):
                    return redirect('login')
                abort(401)
            g.session_user, g.session_role = who
        else:
            abort(401)
        if request.method not in ('GET', 'HEAD'):
            if request.headers.get('X-Requested-With') != 'streambridge':
                abort(403)
            if not is_admin():
                return jsonify({'success': False, 'message': 'Only an administrator adds or changes cameras.'}), 403
        return None

    @app.after_request
    def _headers(resp):
        resp.headers['X-Content-Type-Options'] = 'nosniff'
        resp.headers['Referrer-Policy'] = 'same-origin'
        resp.headers['X-Frame-Options'] = 'DENY'
        resp.headers['Content-Security-Policy'] = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self'; "
                                                   "script-src 'self'; connect-src 'self'; frame-ancestors 'none'; "
                                                   "base-uri 'none'; form-action 'none'")
        if request.path.startswith('/api/') or request.path.endswith('.jpg'):
            resp.headers['Cache-Control'] = 'no-store'
        return resp

    @app.errorhandler(401)
    def _e401(_):
        return jsonify({'success': False, 'message': 'Sign in first.' if standalone.enabled()
                        else 'Open the cameras through EdgeShell.'}), 401

    @app.errorhandler(403)
    def _e403(_):
        return jsonify({'success': False, 'message': 'Refused.'}), 403

    @app.errorhandler(404)
    def _e404(_):
        return jsonify({'success': False, 'message': 'No such camera.'}), 404

    @app.errorhandler(413)
    def _e413(_):
        return jsonify({'success': False, 'message': 'Too large.'}), 413

    # ------------------------------------------------------------ pages
    @app.get('/health')
    def health():
        return jsonify({'ok': True, 'version': config.VERSION})

    @app.get('/login')
    def login_page():
        if not standalone.enabled():
            abort(404)
        csrf = secrets.token_urlsafe(32)
        resp = Response(render_template('login.html', version=config.VERSION, csrf=csrf))
        resp.set_cookie(CSRF_COOKIE, csrf, max_age=CSRF_S, httponly=True, samesite='Strict', path='/',
                        secure=secure_cookie())
        return resp

    @app.post('/api/login')
    def login():
        if not standalone.enabled():
            abort(404)
        data = request.get_json(silent=True) or {}
        given, kept = data.get('csrf_token'), request.cookies.get(CSRF_COOKIE, '')
        if not (isinstance(given, str) and given and kept
                and hmac.compare_digest(given.encode(), kept.encode())):
            return jsonify({'success': False, 'message': 'Refused. Reload the page and sign in again.'}), 403
        addr = request.remote_addr or '?'
        if standalone.throttled(addr):
            return jsonify({'success': False, 'message': 'Too many tries. Wait five minutes.'}), 429
        role = standalone.sign_in(addr, data.get('user'), data.get('password'))
        if not role:
            log.info('sign-in refused from %s', addr)
            return jsonify({'success': False, 'message': 'Wrong name or password.'}), 401
        log.info('signed in: %s (%s) from %s', data.get('user'), role, addr)
        resp = jsonify({'success': True, 'role': role})
        resp.set_cookie(standalone.COOKIE, standalone.make_cookie(data['user'], role), max_age=standalone.SESSION_S,
                        httponly=True, samesite='Strict', path='/',
                        secure=secure_cookie())
        resp.delete_cookie(CSRF_COOKIE, path='/')
        return resp

    @app.post('/api/logout')
    def logout():
        resp = jsonify({'success': True})
        resp.delete_cookie(standalone.COOKIE, path='/')
        return resp

    @app.get('/')
    def index():
        return render_template('index.html', version=config.VERSION, presets=store.PRESETS, admin=is_admin(),
                               standalone_user=getattr(g, 'session_user', None),
                               decoder=relay.decoder()[0], width=config.WIDTH, fps=config.FPS, idle=config.IDLE_S)

    # ------------------------------------------------------------ cameras
    @app.get('/api/cameras')
    def cameras():
        st = relays.status()
        if not is_admin():
            return jsonify({'success': True, 'admin': False, 'max': config.MAX_CAMERAS,
                            'cameras': [for_viewer(c, st.get(c['id'], {'state': 'idle'})) for c in store.all_cameras()]})
        return jsonify({'success': True, 'admin': True,
                        'cameras': [dict(store.public(c), status=st.get(c['id'], {'state': 'idle'}))
                                    for c in store.all_cameras()],
                        'max': config.MAX_CAMERAS, 'presets': store.PRESETS})

    def _body():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            abort(Response('{"success": false, "message": "Send JSON."}', 400, mimetype='application/json'))
        return data

    @app.post('/api/cameras')
    def add():
        try:
            c = store.add(_body())
        except store.Invalid as e:
            return jsonify({'success': False, 'message': store.message(e)}), 400
        log.info('camera %s added: %s', c['id'], store.where(c['host'], c['port'], c['path']))
        return jsonify({'success': True, 'camera': store.public(c)}), 201

    @app.put('/api/cameras/<cam_id>')
    def update(cam_id):
        try:
            c = store.update(cam_id, _body())
        except store.Invalid as e:
            return jsonify({'success': False, 'message': store.message(e)}), 400
        if c is None:
            abort(404)
        relays.drop(cam_id)                       # the next viewer connects with the new settings
        log.info('camera %s changed: %s', cam_id, store.where(c['host'], c['port'], c['path']))
        return jsonify({'success': True, 'camera': store.public(c)})

    @app.delete('/api/cameras/<cam_id>')
    def remove(cam_id):
        if not store.remove(cam_id):
            abort(404)
        relays.drop(cam_id)
        log.info('camera %s removed', cam_id)
        return jsonify({'success': True})

    @app.post('/api/cameras/test')
    def test():
        """Try settings without saving: the first frame within 20 s, or why not."""
        data = _body()
        old = store.get(str(data.get('id') or '')) if data.get('id') else None
        try:
            cam = store.clean(data, old)
        except store.Invalid as e:
            return jsonify({'success': False, 'message': store.message(e)}), 400
        ok, message = probe(cam)
        return jsonify({'success': ok, 'message': message})

    @app.get('/api/status')
    def status():
        st = relays.status()
        if not is_admin():
            cams = {c['id']: c for c in store.all_cameras()}
            st = {k: for_viewer(cams[k], v)['status'] for k, v in st.items() if k in cams}
        return jsonify({'success': True, 'version': config.VERSION, 'decoder': relay.decoder()[0], 'cameras': st})

    # ------------------------------------------------------------ video
    def _relay_for(cam_id):
        if store.get(cam_id) is None:
            abort(404)
        return relays.get(cam_id)

    @app.get('/stream/<cam_id>.mjpg')
    def stream(cam_id):
        r = _relay_for(cam_id)
        if not r.acquire():
            return jsonify({'success': False, 'message': f'{config.MAX_VIEWERS} people are watching this camera already.'}), 503

        def frames():
            seq, sent, started, last = 0, None, time.monotonic(), time.monotonic()
            try:
                while time.monotonic() - started < MAX_VIEW_S:
                    seq, jpeg = r.wait_frame(seq, KEEPALIVE_S)
                    if jpeg is None:
                        if sent is None or time.monotonic() - last < KEEPALIVE_S:
                            continue
                        jpeg = sent                      # keep the connection alive
                    sent, last = jpeg, time.monotonic()
                    yield (b'--' + BOUNDARY.encode() + b'\r\nContent-Type: image/jpeg\r\nContent-Length: '
                           + str(len(jpeg)).encode() + b'\r\n\r\n' + jpeg + b'\r\n')
            finally:
                r.release()
        resp = Response(frames(), mimetype=f'multipart/x-mixed-replace; boundary={BOUNDARY}')
        resp.headers['Cache-Control'] = 'no-store'
        resp.headers['X-Accel-Buffering'] = 'no'         # nginx: pass frames on at once
        return resp

    @app.get('/snapshot/<cam_id>.jpg')
    def snapshot(cam_id):
        r = _relay_for(cam_id)
        if not r.acquire():
            return jsonify({'success': False, 'message': 'Too many viewers.'}), 503
        try:
            _, jpeg = r.wait_frame(0 if r.frame is None else r.seq - 1, 20)
        finally:
            r.release()
        if jpeg is None:
            err = r.status().get('error')
            if err and not is_admin():
                err = hide_address(err, store.get(cam_id) or {})
            return jsonify({'success': False, 'message': err or 'No picture from the camera in 20 s.'}), 504
        resp = Response(jpeg, mimetype='image/jpeg')
        resp.headers['Content-Disposition'] = f'inline; filename=camera-{cam_id}-{time.strftime("%Y%m%d-%H%M%S")}.jpg'
        return resp

    return app


def probe(cam, timeout=20):
    """(ok, message): whether the camera gives a frame with these settings."""
    kind, frames = relay.decoder()
    stop, out = threading.Event(), {}

    def run():
        try:
            for jpeg in frames(store.rtsp_url(cam), stop):
                out['jpeg'] = jpeg
                break
        except Exception as e:                     # noqa: BLE001 - reported in words
            out['error'] = relay.explain(e, cam)
        finally:
            stop.set()
    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(timeout)
    stop.set()
    if 'jpeg' in out:
        return True, f'Picture received ({len(out["jpeg"]) // 1024} KB frame, decoder {kind}).'
    return False, out.get('error') or f'No picture within {timeout} s.'
