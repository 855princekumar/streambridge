<p align="center"><img src="docs/banner.svg" alt="StreamBridge: RTSP cameras at a site, in the browser, from anywhere" width="100%"></p>

<p align="center">
  <a href="https://github.com/855princekumar/streambridge/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/855princekumar/streambridge/actions/workflows/ci.yml/badge.svg?branch=main"></a>
  <a href="https://github.com/855princekumar/streambridge/actions/workflows/redteam.yml"><img alt="Red team" src="https://github.com/855princekumar/streambridge/actions/workflows/redteam.yml/badge.svg"></a>
  <img alt="Python" src="https://img.shields.io/badge/python-3.9%20to%203.13-3776AB?logo=python&logoColor=white">
  <img alt="Raspberry Pi" src="https://img.shields.io/badge/edge-Raspberry%20Pi-A22846?logo=raspberrypi&logoColor=white">
  <img alt="PyAV" src="https://img.shields.io/badge/decoder-PyAV%20(FFmpeg)-007808?logo=ffmpeg&logoColor=white">
  <img alt="Modes" src="https://img.shields.io/badge/runs-with%20EdgeShell%20%7C%20standalone-0ea5e9">
  <img alt="Security" src="https://img.shields.io/badge/security-no%20root%2C%20no%20open%20port-6d28d9">
  <img alt="MIT" src="https://img.shields.io/badge/license-MIT-16a34a">
</p>

Watch the RTSP cameras on an edge node's network from anywhere, in the browser,
without a VPN on the viewer's side and without opening a port at the site.

StreamBridge runs on the node (a Raspberry Pi or any Linux box). It pulls a
camera's RTSP stream **only while someone watches**, scales it down and serves it
as MJPEG, which every browser shows without a plugin. A fleet controller in
front of it (it was built for [EdgeShell](https://github.com/855princekumar))
signs people in, decides who may watch, and forwards the page and the video
over the VPN it already has to the node.

```mermaid
flowchart LR
  C1[IP camera] -- RTSP --> SB
  C2[IP camera] -- RTSP --> SB
  SB[StreamBridge on the node<br/>pulls only while watched<br/>one decoder per camera]
  SB -- MJPEG --> E{EdgeShell<br/>sign-in, roles, log}
  SB -- MJPEG --> S{Standalone<br/>its own sign-in}
  E --> B1[Browser, anywhere]
  S --> B2[Browser on the site network or VPN]
```

Two ways to run it: behind [EdgeShell](https://github.com/855princekumar/edgeshell) (the fleet controller signs
people in and adds a key StreamBridge checks), or **standalone** with its own accounts (2.3.0).

## What it does

- **Several cameras per node** (8 by default), added on its page: name, address on
  the node's network, user, password, stream path. Presets for TP-Link Tapo,
  Hikvision, Dahua and Reolink pick the camera's lighter second stream.
- **On demand**: a camera is pulled only while someone watches it (or a
  snapshot is asked for) and stops 30 s after the last viewer leaves. One
  decoder per camera, shared by every viewer.
- **Light on the node**: frames are scaled to 640 px wide at 10 per second
  (about 15 KB a frame, 1.2 Mbit/s per viewer). A Pi 3 or a Zero 2 copes with a
  camera's second stream.
- **Recovers by itself**: every read has a timeout; a camera that drops is shown
  offline with the reason, and the stream comes back on its own when the camera
  does.
- **Says what is wrong** in words: wrong user or password (Tapo: the camera
  account, not the TP-Link account), no stream at that path, RTSP turned off,
  no answer from that address.
- **Test** button: try the settings and get one picture before saving.
- Snapshot, full screen, play all and stop all, and a hidden browser tab stops
  its streams.

## Security

- Every request but `/health` must carry the shared token (header
  `X-StreamBridge-Token`), made on first start and kept in the app's data
  folder. The fleet controller adds it after its own sign-in and role check;
  browsers never hold it. Without the controller, nobody gets in: there is no
  default login to forget to change.
- Changes need the header `X-Requested-With: streambridge`, which another site
  cannot make a browser send (no cross-site requests).
- Camera passwords stay in `cameras.json` (mode 600, folder 700). The browser
  only learns whether one is set; logs show addresses without credentials;
  decoding is in-process with PyAV, so the password is on no command line.
- User and password are percent-encoded into the RTSP address, so characters
  like `@ # / :` in them cannot change where it points. Loopback, multicast and
  link-local addresses are refused.
- A strict Content-Security-Policy: no inline script or style, no framing (also `X-Frame-Options: DENY`).
- StreamBridge needs no root, changes nothing on the system and touches no
  network setting. See [SECURITY.md](SECURITY.md).

**Security testing**: every pull request runs edge-redteam's web pack (standalone and token
mode) and the shared OWASP ZAP baseline against throwaway copies on 127.0.0.1; a release tag
needs an audit report with zero open findings. Results, and the three findings of the first run (all fixed):
[docs/SECURITY-TESTING.md](docs/SECURITY-TESTING.md).

## Install

### With EdgeShell (recommended)

EdgeShell (1.21.1 and later) ships StreamBridge inside, so there is nothing to
download or upload. An administrator:

1. chooses the device categories it may run on (Node Fleet, **Fleet Setup**,
   **Cameras (StreamBridge)**, *Where it may run*); until then it goes nowhere;
2. installs it on the nodes ticked in that card's **Install...** checklist, or
   with the greyed **Camera** button on a node's card, which offers the install
   when it is not there yet.

It is never installed by itself. Each node runs it as its own sandboxed
service `es-streambridge` with its own user and Python environment; rollback
and removal are one click on EdgeShell's **Apps** page. A newer build than the
one inside EdgeShell can still be uploaded there as
`streambridge-VERSION.esapp` (from the release, or `python tools/pack.py`).

**Who can do what** (2.1.0): everyone signed in to EdgeShell (administrators,
operators and monitors) opens **Camera** and watches. Only administrators add,
test, change or remove cameras, and only they see a camera's address, user and
stream path; the others see names, status and video. EdgeShell tells
StreamBridge the role in a header nginx sets itself, and refuses changes from
anyone else before they reach the node.

**Node control** (2.2.0): administrators also get a **Node control** link on
the camera page. It opens EdgeShell's own Control page for that node: overview
and power, services and their logs, and the hotspot app (cameras on the node's
own Wi-Fi radio). StreamBridge itself gains no privilege: it only links there,
without a Referer, and EdgeShell does every action over its SSH as a fixed,
logged action. The hotspot is a separate app, never part of StreamBridge.

### Standalone, with its own sign-in (2.3.0)

```bash
python3 -m venv venv && . venv/bin/activate && pip install -r requirements.txt
python run.py set-user boss admin          # asks for a password (12+ characters)
python run.py set-user guard viewer
SB_STANDALONE=1 APP_DATA=./data python run.py
```

Open `http://<node>:8090/` and sign in. Administrators add, test, change and remove cameras; viewers watch.
Accounts are stored as scrypt hashes (`data/users.json`, readable by StreamBridge only); a session is a signed,
HttpOnly, SameSite=Strict cookie for 12 hours; sign-in needs the page's anti-CSRF token and stops after 5 wrong
tries from one client for 5 minutes. Put it behind a TLS proxy or reach it over a VPN: do not open it to the
internet bare.

The cookies are marked Secure only when StreamBridge knows the browser used HTTPS: when a TLS proxy at
`SB_TRUSTED_PROXY` (default `127.0.0.1`, a proxy on the node itself) sends `X-Forwarded-Proto: https`, or
always with `SB_COOKIE_SECURE=1` (set it when the TLS proxy runs on another machine). Proxy headers from any
other address are ignored, and behind the trusted proxy the sign-in limit counts the real client
(`X-Forwarded-For`).

### By hand, behind your own proxy

```bash
python3 -m venv venv && . venv/bin/activate
pip install -r requirements.txt
SB_TOKEN=$(openssl rand -hex 32) APP_DATA=./data python run.py
```

Then put a reverse proxy in front that signs users in and adds the token header.

Tested on Raspberry Pi OS Bookworm (Python 3.11) and Debian 13 trixie (Python
3.13), 64-bit and 32-bit: PyAV's stable-ABI wheels cover Python 3.11 and newer
on both.

## Settings (environment)

| Name | Default | |
| --- | --- | --- |
| `SB_PORT` | 8090 | listening port |
| `SB_HOST` | 0.0.0.0 | listening address (bind to the VPN address to narrow it) |
| `SB_WIDTH` | 640 | frame width in pixels (160 to 1920) |
| `SB_FPS` | 10 | frames per second (1 to 25) |
| `SB_QUALITY` | 6 | JPEG quantiser, 2 (best) to 20 (smallest) |
| `SB_IDLE_S` | 30 | stop pulling a camera this long after the last viewer |
| `SB_MAX_CAMERAS` | 8 | cameras per node |
| `SB_MAX_VIEWERS` | 6 | viewers per camera |
| `SB_TOKEN` | made on first start | the shared token, if you set it yourself |
| `SB_TRUSTED_PROXY` | 127.0.0.1 | the one proxy whose `X-Forwarded-Proto` and `X-Forwarded-For` are believed; empty: none |
| `SB_COOKIE_SECURE` | off | `1`: always mark the standalone cookies Secure |
| `APP_DATA` | `./data` | where cameras and the token are kept |

## Cameras

| Make | Stream path (light / main) | Notes |
| --- | --- | --- |
| TP-Link Tapo | `stream2` / `stream1` | Turn on the camera account in the Tapo app (Camera settings, Advanced settings, Camera account) |
| Hikvision | `Streaming/Channels/102` / `101` | |
| Dahua, Amcrest | `cam/realmonitor?channel=1&subtype=1` / `subtype=0` | |
| Reolink | `h264Preview_01_sub` / `h264Preview_01_main` | |

Cameras join the site's Wi-Fi or LAN as usual; the node only needs to reach
them. Most cameras work on 2.4 GHz only. Making the node itself a Wi-Fi hotspot
for cameras is a separate, deliberate choice: read [docs/HOTSPOT.md](docs/HOTSPOT.md).

## Development

```bash
pip install -r requirements-dev.txt waitress
ruff check . && python -m pytest -q tests      # unit tests, no camera needed
python tests/e2e.py                            # end to end with Docker: a simulated camera
python tools/pack.py                           # dist/streambridge-VERSION.esapp
```

The end-to-end test runs MediaMTX with a password full of awkward characters,
streams a 720p H.264 test pattern into it, runs StreamBridge in Python 3.11 (as
on Raspberry Pi OS Bookworm) and checks the guard, the camera test, a live
640 px stream, a snapshot, the stop when nobody watches, recovery after the
camera drops, and that the password is in no log and on no command line. CI
runs all of it on every push.

## History

- **Unreleased**: fixes from the first red team run (28 Dec 2026): `X-Frame-Options: DENY` on every
  response; sign-in carries an anti-CSRF token; the session cookie is Secure behind a trusted TLS proxy
  (`SB_TRUSTED_PROXY`, `SB_COOKIE_SECURE`). See [docs/SECURITY-TESTING.md](docs/SECURITY-TESTING.md).
- **2.4.1**: the three red team fixes: every response carries `X-Frame-Options: DENY`; the session cookie keeps `Secure` behind a trusted TLS proxy (waitress believes `X-Forwarded-Proto` only from the proxy); the sign-in form carries an anti-CSRF token. [docs/SECURITY-TESTING.md](docs/SECURITY-TESTING.md)
- **2.4.0**: EdgeShell's look (colours, type, cards, buttons); opened by EdgeShell in a window of its own (`?popup=1`): a Close button, and Esc closes the window
- **2.3.0**: standalone mode (`SB_STANDALONE=1`): its own sign-in, admin and viewer accounts
  (`python run.py set-user`), signed sessions; with EdgeShell nothing changes.
- **2.2.0**: a **Node control** link for administrators (to EdgeShell's
  Control page for the node: services, hotspot, power). Nothing else changes;
  viewers see no link.
- **2.1.0**: viewers and administrators. Without `X-StreamBridge-Role: admin`
  the page is view only (no Add, Edit or Test, no addresses, users or paths,
  addresses taken out of error texts) and every change is refused.
- **2.0.0**: the rewrite below.

StreamBridge 2 is a rewrite of the 1.x installer scripts. The relay idea
stayed; what went: the hotspot that took over the Pi's Wi-Fi by default, the
web terminal, OS user and password management, and every other system control
(a fleet controller does those, with roles and an audit log).

## License

MIT
