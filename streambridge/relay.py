"""One relay per camera: RTSP in, JPEG frames out, on demand.

A relay pulls its camera only while someone watches (or a snapshot is asked
for) and stops IDLE_S seconds after the last viewer left: an unwatched camera
costs the node nothing. One decoder per camera, shared by every viewer; frames
are scaled down to WIDTH and throttled to FPS before they are encoded, so a
Pi 3 or a Zero 2 copes with a camera's second (lighter) stream.

Decoding is in-process with PyAV (FFmpeg inside the Python package), so the
camera's password never appears on a command line. A system `ffmpeg` is used
only when PyAV is not installed. Every read has a timeout: a camera that stops
sending without closing the connection cannot hang the relay.
"""
import logging
import re
import shutil
import subprocess
import threading
import time
from fractions import Fraction

from . import config, store

log = logging.getLogger('streambridge.relay')
BACKOFF = (2, 4, 8, 15, 30)
OPEN_TIMEOUT_S = 10
READ_TIMEOUT_S = 10
_CRED_RE = re.compile(r'(rtsp://)[^/@\s]*@', re.I)


def scrub(text):
    """An error message with any credentials taken out of RTSP addresses."""
    return _CRED_RE.sub(r'\1***@', str(text))[:300]


def explain(err, cam):
    """What a decoder error means, in words."""
    t = str(err).lower()
    where = f'{cam["host"]}:{cam["port"]}'
    if '401' in t or 'unauthorized' in t or 'authorization' in t:
        return 'the camera refused the user name or password (Tapo: the camera account set in the app, not the TP-Link account)'
    if '404' in t or 'not found' in t:
        return f'the camera has no stream at /{cam["path"]}'
    if 'refused' in t:
        return f'nothing answers on {where}: is RTSP turned on in the camera?'
    if 'timed out' in t or 'timeout' in t or 'etimedout' in t or 'immediate exit requested' in t:
        return f'no answer from {where} (address, network or power)'
    if 'no route' in t or 'unreachable' in t or 'name or service' in t or 'resolve' in t:
        return f'{where} cannot be reached from this node'
    if 'no video' in t:
        return 'the stream has no video'
    # anything else: a fixed text for the page; only the error's type goes to the log
    log.warning('camera at %s: %s', where, type(err).__name__)
    return 'the camera did not give a picture (see the node log for the error type)'


def _even(n):
    return max(2, int(n) // 2 * 2)


def pyav_frames(url, stop):
    """JPEG frames from an RTSP address, decoded and re-encoded with PyAV."""
    import av
    container = av.open(url, options={'rtsp_transport': 'tcp', 'timeout': str(READ_TIMEOUT_S * 1_000_000)},
                        timeout=(OPEN_TIMEOUT_S, READ_TIMEOUT_S))
    try:
        if not container.streams.video:
            raise RuntimeError('no video in the stream')
        vs = container.streams.video[0]
        vs.thread_type = 'AUTO'
        enc, last, min_dt = None, 0.0, 1.0 / config.FPS
        for frame in container.decode(vs):
            if stop.is_set():
                return
            now = time.monotonic()
            if now - last < min_dt:
                continue
            last = now
            if enc is None:
                w = _even(min(config.WIDTH, frame.width))
                h = _even(frame.height * w / frame.width)
                enc = av.CodecContext.create('mjpeg', 'w')
                enc.width, enc.height, enc.pix_fmt = w, h, 'yuvj420p'
                enc.time_base = Fraction(1, config.FPS)
                enc.options = {'qmin': str(config.QUALITY), 'qmax': str(config.QUALITY)}
            img = frame.reformat(width=enc.width, height=enc.height, format='yuvj420p')
            for pkt in enc.encode(img):
                yield bytes(pkt)
    finally:
        container.close()


def ffmpeg_frames(url, stop):
    """The same from a system ffmpeg (only when PyAV is missing). The address
    with its password is on ffmpeg's command line, readable by the node's
    root and by this app's own user: install PyAV to avoid it."""
    exe = shutil.which('ffmpeg')
    if not exe:
        raise RuntimeError('no decoder: PyAV is not installed and there is no ffmpeg on this node')
    vf = f'fps={config.FPS},scale=\'min({config.WIDTH},iw)\':-2'
    proc = subprocess.Popen([exe, '-nostdin', '-loglevel', 'error', '-rtsp_transport', 'tcp',
                             '-timeout', str(READ_TIMEOUT_S * 1_000_000), '-i', url, '-an', '-vf', vf,
                             '-q:v', str(config.QUALITY), '-f', 'image2pipe', '-vcodec', 'mjpeg', 'pipe:1'],
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    err = []
    threading.Thread(target=lambda: err.append(proc.stderr.read().decode('utf-8', 'replace')), daemon=True).start()
    buf = b''
    try:
        while not stop.is_set():
            chunk = proc.stdout.read1(65536) if hasattr(proc.stdout, 'read1') else proc.stdout.read(65536)
            if not chunk:
                proc.wait(timeout=5)
                raise RuntimeError(scrub(''.join(err).strip() or f'ffmpeg stopped ({proc.returncode})'))
            buf += chunk
            while True:
                a = buf.find(b'\xff\xd8')
                b = buf.find(b'\xff\xd9', a + 2) if a >= 0 else -1
                if a < 0 or b < 0:
                    if len(buf) > 8 * 1024 * 1024:          # no frame in 8 MB: not a JPEG stream
                        buf = b''
                    break
                yield buf[a:b + 2]
                buf = buf[b + 2:]
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=5)


def decoder():
    try:
        import av  # noqa: F401
        return 'pyav', pyav_frames
    except ImportError:
        return 'ffmpeg', ffmpeg_frames


class Relay:
    def __init__(self, cam_id):
        self.cam_id = cam_id
        self.cond = threading.Condition()
        self.frame, self.seq = None, 0
        self.viewers = 0
        self.idle_since = time.monotonic()
        self.state, self.error = 'idle', None
        self.frames, self.live_since, self.kind = 0, None, decoder()[0]
        self._stop = threading.Event()
        self._thread = None
        self._running = False           # changed only under self.cond: no viewer is ever left without a relay

    # ------------------------------------------------------------ viewers
    def acquire(self):
        with self.cond:
            if self.viewers >= config.MAX_VIEWERS:
                return False
            self.viewers += 1
            self._ensure_running()
            return True

    def release(self):
        with self.cond:
            self.viewers = max(0, self.viewers - 1)
            if not self.viewers:
                self.idle_since = time.monotonic()

    def wait_frame(self, after_seq, timeout):
        """(seq, jpeg) of a frame newer than after_seq, or (after_seq, None) on timeout."""
        with self.cond:
            self.cond.wait_for(lambda: self.seq > after_seq or self._stop.is_set(), timeout)
            return (self.seq, self.frame) if self.seq > after_seq else (after_seq, None)

    def status(self):
        with self.cond:
            return {'state': self.state, 'error': self.error, 'viewers': self.viewers, 'frames': self.frames,
                    'decoder': self.kind, 'live_for_s': int(time.monotonic() - self.live_since) if self.live_since else 0}

    def stop(self):
        self._stop.set()
        with self.cond:
            self.cond.notify_all()
        if self._thread:
            self._thread.join(timeout=15)

    # ------------------------------------------------------------ the loop
    def _ensure_running(self):          # called with self.cond held
        if self._running:
            return
        self._running = True
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name=f'relay-{self.cam_id}', daemon=True)
        self._thread.start()

    def _idle(self):
        with self.cond:
            return not self.viewers and time.monotonic() - self.idle_since >= config.IDLE_S

    def _set(self, state, error=None):
        with self.cond:
            self.state, self.error = state, error
            if state != 'live':
                self.live_since = None
            self.cond.notify_all()

    def _run(self):
        while True:
            self._loop()
            with self.cond:
                if self.viewers and not self._stop.is_set() and self.state != 'removed':
                    continue            # a viewer came while it was stopping: keep going
                self._running = False
                if self.state != 'removed':
                    self.state = 'idle'
                self.live_since = None
                self.cond.notify_all()
                return

    def _loop(self):
        attempt = 0
        kind, frames = decoder()
        self.kind = kind
        while not self._stop.is_set() and not self._idle():
            cam = store.get(self.cam_id)
            if cam is None:
                self._set('removed')
                return
            self._set('connecting')
            log.info('camera %s: connecting to %s (%s)', self.cam_id, store.where(cam['host'], cam['port'], cam['path']), kind)
            got = False
            try:
                for jpeg in frames(store.rtsp_url(cam), self._stop):
                    with self.cond:
                        if not got:
                            self.state, self.error, self.live_since = 'live', None, time.monotonic()
                        self.frame, self.seq, self.frames = jpeg, self.seq + 1, self.frames + 1
                        self.cond.notify_all()
                    if not got:
                        got, attempt = True, 0
                        log.info('camera %s: live', self.cam_id)
                    if self._idle() or self._stop.is_set():
                        break
                if self._stop.is_set() or self._idle():
                    break
                raise RuntimeError('the camera ended the stream')
            except Exception as e:                    # noqa: BLE001 - any decoder failure: retry later
                msg = explain(e, cam)
                log.warning('camera %s: %s', self.cam_id, msg)
                self._set('offline', msg)
            delay = BACKOFF[min(attempt, len(BACKOFF) - 1)]
            attempt += 1
            if self._stop.wait(delay):
                break
        log.info('camera %s: stopped', self.cam_id)


class Relays:
    """Every camera's relay, made when first watched."""

    def __init__(self):
        self._lock = threading.Lock()
        self._by_id = {}

    def get(self, cam_id):
        with self._lock:
            r = self._by_id.get(cam_id)
            if r is None:
                r = self._by_id[cam_id] = Relay(cam_id)
            return r

    def drop(self, cam_id):
        with self._lock:
            r = self._by_id.pop(cam_id, None)
        if r:
            r.stop()

    def status(self):
        with self._lock:
            return {k: r.status() for k, r in self._by_id.items()}

    def stop_all(self):
        with self._lock:
            rs, self._by_id = list(self._by_id.values()), {}
        for r in rs:
            r.stop()
