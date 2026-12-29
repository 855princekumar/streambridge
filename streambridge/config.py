"""Settings, the data folder and the shared token.

Everything StreamBridge keeps lives in one folder, `$APP_DATA` (an EdgeShell
app's own data folder, writable only by the app's user), or `./data` when run
by hand. Nothing is written anywhere else.
"""
import os
import secrets
import stat

VERSION = '2.4.0'


def _int(name, default, lo, hi):
    try:
        v = int(os.environ.get(name, default))
    except ValueError:
        v = default
    return max(lo, min(hi, v))


DATA = os.path.abspath(os.environ.get('APP_DATA') or os.path.join(os.getcwd(), 'data'))
HOST = os.environ.get('SB_HOST', '0.0.0.0')                 # EdgeShell reaches it over the VPN
PORT = _int('SB_PORT', 8090, 1024, 65535)
WIDTH = _int('SB_WIDTH', 640, 160, 1920)                    # frames are scaled down to this width
FPS = _int('SB_FPS', 10, 1, 25)
QUALITY = _int('SB_QUALITY', 6, 2, 20)                      # MJPEG quantiser: 2 best, 20 smallest
IDLE_S = _int('SB_IDLE_S', 30, 5, 600)                      # stop pulling a camera this long after the last viewer
MAX_CAMERAS = _int('SB_MAX_CAMERAS', 8, 1, 32)
MAX_VIEWERS = _int('SB_MAX_VIEWERS', 6, 1, 50)              # per camera
# The one proxy whose X-Forwarded-Proto and X-Forwarded-For waitress believes (EdgeShell's tunnel or a
# TLS proxy on the node itself reach StreamBridge from 127.0.0.1). Empty: trust no proxy header at all.
TRUSTED_PROXY = os.environ.get('SB_TRUSTED_PROXY', '127.0.0.1').strip()
# Always mark the standalone cookies Secure (set it when a TLS proxy elsewhere forwards to StreamBridge).
COOKIE_SECURE = os.environ.get('SB_COOKIE_SECURE', '').strip() == '1'
TOKEN_FILE = os.path.join(DATA, 'edge-token')
CAMERAS_FILE = os.path.join(DATA, 'cameras.json')


def ensure_data():
    os.makedirs(DATA, mode=0o700, exist_ok=True)
    try:
        os.chmod(DATA, 0o700)
    except OSError:
        pass


def write_private(path, text):
    """Write a file only its owner can read, atomically (never a half-written file)."""
    ensure_data()
    tmp = path + '.tmp'
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, stat.S_IRUSR | stat.S_IWUSR)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def token():
    """The shared secret every request must carry (header X-StreamBridge-Token).

    Made once, on first start, and kept in the data folder. The fleet
    controller reads it from there (as root, over SSH) and adds it to the
    requests it forwards, so only requests that came through the controller,
    after its own sign-in and role check, reach the cameras. SB_TOKEN overrides
    it (for running by hand or in tests)."""
    env = os.environ.get('SB_TOKEN', '').strip()
    if env:
        return env
    try:
        with open(TOKEN_FILE, encoding='utf-8') as f:
            t = f.read().strip()
        if len(t) >= 32:
            return t
    except OSError:
        pass
    t = secrets.token_urlsafe(32)
    write_private(TOKEN_FILE, t + '\n')
    return t
