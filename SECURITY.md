# Security

## Reporting

Report a vulnerability privately through GitHub's **Security, Report a
vulnerability** on this repository. Please do not open a public issue for it.

## The design

StreamBridge holds camera passwords and shows what cameras see, so it is built
to expose as little as possible:

| Concern | What StreamBridge does |
| --- | --- |
| Who can watch | Every request but `/health` needs the shared token, which a fleet controller adds after its own sign-in and role check. Standalone mode (`SB_STANDALONE=1`) adds its own sign-in instead: scrypt hashes, a signed session cookie, an anti-CSRF token on the sign-in form, 5 wrong tries per client per 5 minutes. No default password in either mode. |
| Who can change cameras | Only requests the controller marks `X-StreamBridge-Role: admin`. Anyone else is a viewer: names, status and video only, no address, user or path (also not in error texts), and every change is refused. A missing header means viewer. |
| Cross-site requests | Changes need `X-Requested-With: streambridge`; browsers cannot send it from another site without a CORS approval StreamBridge never gives. |
| Camera passwords | Kept in `$APP_DATA/cameras.json` (mode 600, folder 700). Never sent to the browser, never logged, never on a command line (PyAV decodes in-process). |
| Where requests go | Only RTSP to the address given for a camera; loopback, multicast and link-local addresses are refused; user and password are percent-encoded so they cannot change the target. |
| The page | Content-Security-Policy with no inline script or style, no framing, no form posts; `X-Frame-Options: DENY`; `nosniff`; API answers not cached. |
| Proxy headers | `X-Forwarded-Proto` and `X-Forwarded-For` are believed only from `SB_TRUSTED_PROXY` (default `127.0.0.1`) and stripped from anyone else; cookies are Secure on HTTPS through that proxy, or always with `SB_COOKIE_SECURE=1`. |
| The node | Runs as an unprivileged user (as an EdgeShell app: its own user, read-only code, writable data folder only, `NoNewPrivileges`). It changes no system or network setting. |
| Load | Cameras are pulled only while watched; viewers per camera and cameras per node are capped; a stream ends after an hour (the page reconnects). |

## Security testing

edge-redteam and the OWASP ZAP baseline run against throwaway copies in CI, and each release
needs an audit report in `docs/audits/`. What is tested, the latest results and the three
findings of the first run (all fixed): [docs/SECURITY-TESTING.md](docs/SECURITY-TESTING.md).

## Known limits

- MJPEG over HTTP is not encrypted by StreamBridge: run it behind the
  controller's HTTPS and over a VPN, never exposed to the internet directly.
- Without PyAV, the fallback to a system `ffmpeg` puts the RTSP address with
  its password on ffmpeg's command line, readable by root and by StreamBridge's
  own user. Install PyAV (it is in `requirements.txt`).
- Anyone holding the token can watch every camera of that node: keep it in the
  data folder and in the controller only.
