"""The cameras of this node, kept in `$APP_DATA/cameras.json` (mode 600).

A camera's password never leaves this module except inside the RTSP address
handed to the decoder: the web API sees only whether one is set, and logs see
the address without credentials.
"""
import ipaddress
import json
import re
import secrets
import threading
from urllib.parse import quote

from . import config

_LOCK = threading.Lock()
NAME_RE = re.compile(r'^[\w .()#-]{1,48}$', re.UNICODE)
_LABEL = r'[A-Za-z0-9]([A-Za-z0-9-]{0,62}[A-Za-z0-9])?'
HOST_RE = re.compile(r'^(?=.{1,253}$)' + _LABEL + r'(\.' + _LABEL + r')*$')
PATH_RE = re.compile(r'^/?[A-Za-z0-9._~!$&\'()*+,;=:@/%-]{0,200}$')
# Common stream paths, so the form can offer them (the camera's lighter
# second stream first: a Pi decodes it easily)
PRESETS = {
    'tapo': {'label': 'TP-Link Tapo', 'path': 'stream2', 'main': 'stream1'},
    'hikvision': {'label': 'Hikvision', 'path': 'Streaming/Channels/102', 'main': 'Streaming/Channels/101'},
    'dahua': {'label': 'Dahua / Amcrest', 'path': 'cam/realmonitor?channel=1&subtype=1',
              'main': 'cam/realmonitor?channel=1&subtype=0'},
    'reolink': {'label': 'Reolink', 'path': 'h264Preview_01_sub', 'main': 'h264Preview_01_main'},
    'other': {'label': 'Other (enter the path)', 'path': '', 'main': ''},
}


# What the form is told, by reason. Fixed texts: nothing from an exception
# ever reaches the browser.
MESSAGES = {
    'json': 'Send the camera as a JSON object.',
    'name': 'Name: 1 to 48 letters, digits, spaces and . ( ) # - _',
    'local': "Address: use the camera's address on the local network.",
    'host': 'Address: an IP address (like 192.168.1.40) or a host name.',
    'port': 'Port: a number from 1 to 65535.',
    'path': 'Stream path: letters, digits and / . _ - ? & = only.',
    'user': 'User: up to 64 characters.',
    'password': 'Password: up to 128 characters.',
    'full': 'This node has as many cameras as it may (SB_MAX_CAMERAS).',
}


class Invalid(ValueError):
    """A camera setting the form must fix; `reason` is a key of MESSAGES."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason if reason in MESSAGES else 'json'


def message(err):
    """The fixed text for an Invalid."""
    return MESSAGES[getattr(err, 'reason', 'json')]


def _load():
    try:
        with open(config.CAMERAS_FILE, encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _save(cams):
    config.write_private(config.CAMERAS_FILE, json.dumps(cams, indent=2, sort_keys=True))


def public(c):
    """A camera as the browser may see it: never the password."""
    return {'id': c['id'], 'name': c['name'], 'host': c['host'], 'port': c['port'], 'path': c['path'],
            'username': c.get('username', ''), 'has_password': bool(c.get('password')), 'brand': c.get('brand', 'other')}


def all_cameras():
    with _LOCK:
        return _load()


def get(cam_id):
    return next((c for c in all_cameras() if c['id'] == cam_id), None)


def clean(data, old=None):
    """Validate a camera from the form. A blank password keeps the old one;
    `clear_password` removes it."""
    if not isinstance(data, dict):
        raise Invalid('json')
    name = str(data.get('name', '')).strip()
    if not NAME_RE.match(name):
        raise Invalid('name')
    host = str(data.get('host', '')).strip()
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        if ip.is_multicast or ip.is_unspecified or ip.is_loopback or ip.is_link_local:
            raise Invalid('local')
    elif not HOST_RE.match(host) or host.lower() in ('localhost', 'localhost.localdomain'):
        raise Invalid('host')
    try:
        port = int(data.get('port') or 554)
    except (TypeError, ValueError):
        raise Invalid('port') from None
    if not 0 < port < 65536:
        raise Invalid('port')
    path = str(data.get('path', '')).strip()
    if not PATH_RE.match(path) or '..' in path.split('/'):
        raise Invalid('path')
    username = str(data.get('username', '')).strip()
    if len(username) > 64 or any(ch in username for ch in '\r\n\x00'):
        raise Invalid('user')
    password = data.get('password')
    if password is None or password == '':
        password = (old or {}).get('password', '')
    password = '' if data.get('clear_password') else str(password)
    if len(password) > 128 or any(ch in password for ch in '\r\n\x00'):
        raise Invalid('password')
    brand = data.get('brand') if data.get('brand') in PRESETS else 'other'
    return {'name': name, 'host': host, 'port': port, 'path': path.lstrip('/'), 'username': username,
            'password': password, 'brand': brand}


def add(data):
    c = clean(data)
    with _LOCK:
        cams = _load()
        if len(cams) >= config.MAX_CAMERAS:
            raise Invalid('full')
        c['id'] = secrets.token_hex(4)
        cams.append(c)
        _save(cams)
    return c


def update(cam_id, data):
    with _LOCK:
        cams = _load()
        for i, old in enumerate(cams):
            if old['id'] == cam_id:
                c = clean(data, old)
                c['id'] = cam_id
                cams[i] = c
                _save(cams)
                return c
    return None


def remove(cam_id):
    with _LOCK:
        cams = _load()
        keep = [c for c in cams if c['id'] != cam_id]
        if len(keep) == len(cams):
            return False
        _save(keep)
        return True


def where(host, port, path):
    """A camera's address for logs and pages: built from host, port and path only,
    so a password cannot end up in it."""
    h = f'[{host}]' if ':' in str(host) else str(host)
    return f'rtsp://{h}:{int(port)}/{path}'


def rtsp_url(c, with_credentials=True):
    """The camera's RTSP address. User and password are percent-encoded, so an
    @, : or / in them cannot change where it points. Without credentials for logs."""
    auth = ''
    if with_credentials and (c.get('username') or c.get('password')):
        auth = quote(c.get('username', ''), safe='') + ':' + quote(c.get('password', ''), safe='') + '@'
    host = c['host']
    if ':' in host:                                    # an IPv6 address
        host = f'[{host}]'
    return f'rtsp://{auth}{host}:{c["port"]}/{c["path"]}'
