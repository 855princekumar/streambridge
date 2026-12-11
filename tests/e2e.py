"""End to end against a simulated camera (needs Docker).

An RTSP server (MediaMTX) asks for a user and a password full of characters
that break naive URL building (@ # & $), a test pattern is streamed into it in
720p H.264, and StreamBridge runs in Python 3.11 (as on Raspberry Pi OS
Bookworm) with exactly its requirements.txt. Checked: the guard, the camera
test, a live 640 px stream, a snapshot, on-demand stop, recovery after the
camera drops, and that the password is in no log and no process.

    python tests/e2e.py            (from the repository root)
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NET, RTSP, PUB, APP = 'sb-e2e', 'sb-e2e-rtsp', 'sb-e2e-pub', 'sb-e2e-app'
TOKEN = 'e2e-token-0123456789abcdef0123456789'
PASSWORD = 'p@ss#w$rd&x'
PORT = 18091
# The node's Python: 3.11 is Raspberry Pi OS Bookworm, 3.13 is Debian 13 (trixie)
PY_IMAGE = os.environ.get('SB_E2E_IMAGE', 'python:3.11-slim-bookworm')
MEDIAMTX = f"""logLevel: warn
rtsp: yes
rtmp: no
hls: no
webrtc: no
srt: no
protocols: [tcp]
authInternalUsers:
- user: cam
  pass: "{PASSWORD}"
  ips: []
  permissions:
  - action: read
- user: any
  pass:
  ips: []
  permissions:
  - action: publish
paths:
  all_others:
"""
FAILS = []


def sh(*args, check=True):
    return subprocess.run(list(args), capture_output=True, text=True, check=check)


def call(path, method='GET', body=None, token=TOKEN, csrf=True, timeout=40):
    req = urllib.request.Request(f'http://127.0.0.1:{PORT}{path}', method=method)
    if token:
        req.add_header('X-StreamBridge-Token', token)
        req.add_header('X-StreamBridge-Role', 'admin')     # 2.1.0: only administrators change cameras
    if csrf and method != 'GET':
        req.add_header('X-Requested-With', 'streambridge')
    data = None
    if body is not None:
        req.add_header('Content-Type', 'application/json')
        data = json.dumps(body).encode()
    try:
        with urllib.request.urlopen(req, data, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def check(label, ok, detail=''):
    print(('PASS ' if ok else 'FAIL ') + label + (f': {detail}' if detail and not ok else ''))
    if not ok:
        FAILS.append(label)


def status():
    _, b = call('/api/status')
    return list(json.loads(b)['cameras'].values())


def main():
    print(f'node Python: {PY_IMAGE}')
    tmp = tempfile.mkdtemp()
    cfg = os.path.join(tmp, 'mediamtx.yml')
    with open(cfg, 'w', encoding='utf-8') as f:
        f.write(MEDIAMTX)
    for c in (APP, PUB, RTSP):
        sh('docker', 'rm', '-f', c, check=False)
    sh('docker', 'network', 'create', NET, check=False)
    try:
        sh('docker', 'run', '-d', '--name', RTSP, '--network', NET, '-v', f'{cfg}:/mediamtx.yml:ro', 'bluenviron/mediamtx:1.9.3')
        time.sleep(3)
        sh('docker', 'run', '-d', '--name', PUB, '--network', NET, '--restart', 'unless-stopped', 'jrottenberg/ffmpeg:6.1-alpine',
           '-re', '-f', 'lavfi', '-i', 'testsrc2=size=1280x720:rate=20', '-c:v', 'libx264', '-preset', 'ultrafast',
           '-tune', 'zerolatency', '-g', '40', '-f', 'rtsp', '-rtsp_transport', 'tcp', f'rtsp://{RTSP}:8554/stream2')
        sh('docker', 'run', '-d', '--name', APP, '--network', NET, '-p', f'127.0.0.1:{PORT}:8090',
           '-e', f'SB_TOKEN={TOKEN}', '-e', 'APP_DATA=/data', '-e', 'SB_IDLE_S=8', '-v', f'{ROOT}:/src:ro',
           PY_IMAGE, 'sh', '-c',
           'pip install -q --no-cache-dir -r /src/requirements.txt && cd /src && python run.py')
        for _ in range(100):
            try:
                if call('/health', token=None)[0] == 200:
                    break
            except OSError:
                pass
            time.sleep(3)
        up = call('/health', token=None)[0] == 200
        check('StreamBridge starts and answers /health', up, sh('docker', 'logs', APP, check=False).stderr[-500:])

        check('no token: 401', call('/api/cameras', token=None)[0] == 401)
        check('a change without the custom header: 403', call('/api/cameras', 'POST', {}, csrf=False)[0] == 403)
        cam = {'name': 'Gate', 'brand': 'tapo', 'host': RTSP, 'port': 8554, 'path': 'stream2', 'username': 'cam'}
        st, b = call('/api/cameras/test', 'POST', dict(cam, password='wrong'))
        check('a wrong password is explained', b'refused the user name or password' in b, b)
        st, b = call('/api/cameras/test', 'POST', dict(cam, password=PASSWORD))
        check('the right password (with @ # & $) gives a picture', st == 200 and json.loads(b)['success'], b)
        st, b = call('/api/cameras', 'POST', dict(cam, password=PASSWORD))
        cid = json.loads(b)['camera']['id']
        check('the camera is saved', st == 201)
        _, b = call('/api/cameras')
        seen = b.replace(b' ', b'')
        check('the browser never gets the password', PASSWORD.encode() not in b and b'"has_password":true' in seen)

        req = urllib.request.Request(f'http://127.0.0.1:{PORT}/stream/{cid}.mjpg', headers={'X-StreamBridge-Token': TOKEN})
        data, t0 = b'', time.time()
        with urllib.request.urlopen(req, timeout=30) as r:
            while time.time() - t0 < 10:
                data += r.read1(65536)
        n = data.count(b'--sbframe')
        i = data.find(b'\xff\xc0')
        dims = (int.from_bytes(data[i + 7:i + 9], 'big'), int.from_bytes(data[i + 5:i + 7], 'big')) if i > 0 else None
        check('a live MJPEG stream (frames arrive)', n >= 30, f'{n} frames')
        check('frames are scaled to 640 px wide', dims == (640, 360), dims)
        st, b = call(f'/snapshot/{cid}.jpg')
        check('a snapshot is a JPEG', st == 200 and b[:2] == b'\xff\xd8', st)

        time.sleep(15)
        check('nobody watching: the camera is no longer pulled', [c['state'] for c in status()] == ['idle'], status())

        req = urllib.request.Request(f'http://127.0.0.1:{PORT}/stream/{cid}.mjpg', headers={'X-StreamBridge-Token': TOKEN})
        r = urllib.request.urlopen(req, timeout=120)
        r.read1(1024)
        sh('docker', 'stop', PUB)
        time.sleep(15)
        down = status()
        check('the camera drops: shown offline with a reason', down and down[0]['state'] == 'offline' and down[0]['error'], down)
        sh('docker', 'start', PUB)
        for _ in range(30):
            if status()[0]['state'] == 'live':
                break
            time.sleep(2)
        check('the camera comes back: live again by itself', status()[0]['state'] == 'live', status())
        r.close()

        logs = sh('docker', 'logs', APP, check=False)
        procs = sh('docker', 'exec', APP, 'sh', '-c', 'cat /proc/*/cmdline 2>/dev/null | tr "\\0" " "', check=False).stdout
        check('the password is in no log', PASSWORD not in logs.stdout + logs.stderr)
        check('the password is on no command line', PASSWORD not in procs)
        mode = sh('docker', 'exec', APP, 'stat', '-c', '%a', '/data/cameras.json', check=False).stdout.strip()
        check('cameras.json is readable by its owner only', mode == '600', mode)
    finally:
        for c in (APP, PUB, RTSP):
            sh('docker', 'rm', '-f', c, check=False)
        sh('docker', 'network', 'rm', NET, check=False)
    print(f'\n{len(FAILS)} failed' if FAILS else '\nall passed')
    return 1 if FAILS else 0


if __name__ == '__main__':
    sys.exit(main())
