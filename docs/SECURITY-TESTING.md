# Security testing

StreamBridge is attacked in CI on every pull request and every push to `main` by
[edge-redteam](https://github.com/855princekumar/edge-redteam), the shared security-testing
companion of the ecosystem, pinned by tag (`v0.2.0`). A release tag is gated on an audit
report. Everything runs against throwaway copies of StreamBridge on `127.0.0.1` in the CI
runner, with no camera and no real server.

This page says what is tested, why, what the last local run found, and how to run it
yourself. Passing these tests does not make StreamBridge secure; it shows that these
particular attacks were tried and what they saw.

## What is tested

| Part | Workflow | Against | Why |
| --- | --- | --- | --- |
| edge-redteam `web` pack, standalone mode | `redteam.yml`, job `standalone` | StreamBridge with `SB_STANDALONE=1` and one CI account with a random password; profile [`ci/redteam.json`](../ci/redteam.json) | the only mode a browser reaches directly, with StreamBridge's own sign-in, session cookie and lockout |
| edge-redteam `web` pack, token mode | `redteam.yml`, job `edgeshell` | StreamBridge as it runs behind EdgeShell: a random `SB_TOKEN`, no sign-in; profile [`ci/redteam-edgeshell.json`](../ci/redteam-edgeshell.json) | what someone on the node's network sees without the token EdgeShell adds |
| Shared OWASP ZAP baseline | `redteam.yml`, job `zap` | the standalone sign-in page | a passive scan with the ecosystem's shared rules (`zap/baseline.conf` in edge-redteam) |
| Release audit gate | `release-gate.yml`, on tags `v*` | `docs/audits/X.Y.Z.md` | a release passes only with an audit report that has the line `Open confirmed findings: 0`; see [audits/README.md](audits/README.md) |

The `mqtt`, `ssh` and `host` packs do not fit: StreamBridge speaks no MQTT, opens no SSH and
changes nothing on the host; the node itself is EdgeShell's and host-guard's job.

The profiles adapt the generic pack to StreamBridge (the sign-in page is `/login`, files are
served under `/static`). They cannot change what counts as a pass; every gap and skip carries
a written reason that is printed in each report. Today only skips remain, each with its reason.

## CI flow

```mermaid
flowchart TD
  PR["Pull request or push to main"] --> J1["Job standalone:<br/>pip install, CI account,<br/>SB_STANDALONE=1 on 127.0.0.1:8090"]
  PR --> J2["Job edgeshell:<br/>pip install,<br/>random SB_TOKEN on 127.0.0.1:8090"]
  PR --> J3["Job zap:<br/>same as standalone"]
  J1 --> P1["edge-redteam web pack<br/>profile ci/redteam.json"]
  J2 --> P2["edge-redteam web pack<br/>profile ci/redteam-edgeshell.json"]
  J3 --> Z["OWASP ZAP baseline<br/>shared rules"]
  P1 --> R["report.md in the job summary,<br/>report.json as an artifact"]
  P2 --> R
  P1 -.->|any failed defense| X["Check fails"]
  P2 -.->|any failed defense| X
  Z -.->|any FAIL rule| X
  T["Tag vX.Y.Z"] --> G["release-gate.yml:<br/>docs/audits/X.Y.Z.md has<br/>Open confirmed findings: 0"]
  T --> C["ci.yml on the tag, alongside:<br/>tests, e2e, .esapp package"]
  G -->|passes| S["Release may ship"]
  G -.->|missing or not 0| B["Do not ship this tag"]
```

StreamBridge has no publish workflow: the tag runs `ci.yml`, which builds the `.esapp`
package, and `release-gate.yml` alongside it. Treat a red release gate as "do not ship this
tag".

## Results of the last local run

Run on 2026-12-29 at 08:05 UTC with edge-redteam 0.2.0 (local clone, branch `feat/0.2.0` at
commit 5669943), StreamBridge from this branch (2.4.0 plus the fixes below) with Python 3.14
and waitress 3.0.2 on Windows, no camera.

| Mode | Held (stopped) | Gap (known) | Failed | Error | Skipped |
| --- | --- | --- | --- | --- | --- |
| Standalone (`ci/redteam.json`) | 6 | 0 | 0 | 0 | 1 |
| Token mode (`ci/redteam-edgeshell.json`) | 4 | 0 | 0 | 0 | 3 |

No attack is lowered to a gap any more. The history, all with edge-redteam 0.2.0 builds, all
real runs:

| Run | Standalone held / gap / failed / error / skipped | Token mode |
| --- | --- | --- |
| 28 Dec, plain pack, no profile | 3 / 0 / 2 / 2 / 0 | 3 / 0 / 2 / 2 / 0 |
| 28 Dec, with profiles, before the fixes | 4 / 2 / 0 / 0 / 1 | 3 / 1 / 0 / 0 / 3 |
| 29 Dec, after the fixes | 6 / 0 / 0 / 0 / 1 | 4 / 0 / 0 / 0 / 3 |

### Standalone mode

| ID | Expected | Result | Evidence | Reason |
| --- | --- | --- | --- | --- |
| WEB-HEADERS | stopped | stopped | `/login`: HTTP 200, all checked security headers present | was a gap before the fix, finding 1 |
| WEB-AUTH-LOCKOUT | stopped | stopped | each try loads `/login`, then `POST /api/login` as JSON with its `csrf_token`, its cookie and `X-Requested-With: streambridge`: 401, 401, 401, 401, 401, then 429 | profile sets the path, JSON body, field names and header, and where the CSRF token comes from |
| WEB-COOKIE-FLAGS | stopped | skipped | not run by the pack | the session cookie appears only after a successful sign-in, which the probe does not do; `tests/test_standalone.py` checks it against the real waitress server (finding 2) |
| WEB-CSRF | stopped | stopped | `/login`: the form is protected by an anti-CSRF token | was a gap before the fix, finding 3 |
| WEB-OPEN-REDIRECT | stopped | stopped | `/?next=http://198.51.100.13/`: HTTP 302 to `login`, not off-site | |
| WEB-PATH-TRAVERSAL | stopped | stopped | `/static/../../../../etc/passwd`: HTTP 404, no file contents | |
| WEB-VERBOSE-ERRORS | stopped | stopped | `/static/edge-redteam-does-not-exist-%ff`: HTTP 404, fixed JSON message | |

### Token mode (as behind EdgeShell)

| ID | Expected | Result | Evidence | Reason |
| --- | --- | --- | --- | --- |
| WEB-HEADERS | stopped | stopped | `/`: HTTP 401, all checked security headers present | was a gap before the fix, finding 1 |
| WEB-AUTH-LOCKOUT | stopped | skipped | not run | no sign-in in this mode: EdgeShell signs people in; without the token everything is 401 |
| WEB-COOKIE-FLAGS | stopped | skipped | not run | no cookie in this mode: access is the token header EdgeShell adds |
| WEB-CSRF | stopped | skipped | not run | no page or form without the token; changes also need `X-Requested-With` |
| WEB-OPEN-REDIRECT | stopped | stopped | HTTP 401, no off-site redirect | |
| WEB-PATH-TRAVERSAL | stopped | stopped | `/static/../../../../etc/passwd`: HTTP 401, no file contents | |
| WEB-VERBOSE-ERRORS | stopped | stopped | HTTP 401, no stack trace | |

### OWASP ZAP baseline

Run on 2026-12-29 from 08:06 to 08:08 UTC with `ghcr.io/zaproxy/zaproxy:stable` (Docker
Desktop, target `http://host.docker.internal:18130/`, the standalone copy with the fixes),
the shared rules from edge-redteam 0.2.0, no extra rules:

| Run | FAIL | WARN | INFO | IGNORE | PASS |
| --- | --- | --- | --- | --- | --- |
| 28 Dec, before the fixes | 0 | 5 | 0 | 1 | 62 |
| 29 Dec, after the fixes | 0 | 6 | 0 | 1 | 61 |

ZAP saw 9 URLs (the redirect to the sign-in page, `/login`, `/static/*`). The one new warning
after the fixes is 10112, an informational note that ZAP now sees a session-management
response (the new `sb_csrf` cookie). The warnings:

| Rule | What ZAP saw | Note |
| --- | --- | --- |
| 10024 Sensitive information in URL | `/login?password=ZAP&username=ZAP` | ZAP submitted the sign-in form itself, without its script. A browser would not: the page's CSP has `form-action 'none'`, and the script posts JSON to `/api/login` |
| 10063 Permissions-Policy header not set | `/`, `/login`, `/static/login.js` | header hygiene, a warning in the shared rules |
| 90004 Cross-Origin-Embedder-Policy missing | `/`, `/login` and others | header hygiene |
| 10109 Modern web application | `/`, `/login` | informational |
| 10111 Authentication request identified | `/login` | informational |
| 10112 Session management response identified | `/`, `/login` | informational: the `sb_csrf` cookie |

The anti-clickjacking rule (10020) passed both times (the CSP's `frame-ancestors 'none'`, and
now `X-Frame-Options: DENY` too).

## Findings and their fixes

Three findings, all found on 28 Dec 2026 by the red team and fixed in the same change. None is
open.

1. **No X-Frame-Options header** (both modes, every response). Found by WEB-HEADERS.
   - Before: only the CSP's `frame-ancestors 'none'` refused framing (current browsers honour
     it; old ones and the pack's check did not see it).
   - After: every response also carries `X-Frame-Options: DENY`; the CSP is unchanged.
     WEB-HEADERS now holds in both modes.
2. **Session cookie without `Secure` behind a TLS proxy** (standalone). Found by hand while
   checking WEB-COOKIE-FLAGS.
   - Before: the code set `Secure` on `X-Forwarded-Proto: https`, but waitress 3.0.2 removes
     that header when no `trusted_proxy` is set, and none was. A sign-in with
     `X-Forwarded-Proto: https` got `sb_session=...; HttpOnly; Path=/; SameSite=Strict`, no
     `Secure`. The unit tests used Flask's test client, so they never saw it. The sign-in limit
     also counted the proxy's address, so behind a proxy five wrong passwords from anyone paused
     sign-in for everyone.
   - After: waitress believes `X-Forwarded-Proto` and `X-Forwarded-For` only from
     `SB_TRUSTED_PROXY` (default `127.0.0.1`, a proxy or tunnel on the node itself; empty trusts
     none) and strips them from everyone else. `SB_COOKIE_SECURE=1` forces `Secure` (for a TLS
     proxy on another machine). The limit now counts the real client behind the trusted proxy.
     New tests run the real waitress server: `Secure` with `X-Forwarded-Proto: https` from the
     trusted proxy, not from an untrusted one or with no trusted proxy, always with
     `SB_COOKIE_SECURE=1`, and two clients behind one proxy are limited separately. Checked by
     hand on the running copy too: `/login` with `X-Forwarded-Proto: https` from 127.0.0.1
     sets `sb_csrf=...; Secure; HttpOnly; Path=/; SameSite=Strict`.
3. **Sign-in form without an anti-CSRF token** (standalone). Found by WEB-CSRF.
   - Before: the defence was only the required `X-Requested-With: streambridge` header on
     every POST (403 without it), a recognized CSRF defence (the OWASP CSRF Prevention Cheat
     Sheet lists custom request headers) that the pack's probe does not recognize.
   - After: the header is still required, and the sign-in page now also sets a short-lived
     pre-session cookie `sb_csrf` (10 minutes, HttpOnly, SameSite=Strict, Secure on HTTPS) and
     puts the same random value in a hidden `csrf_token` field. `POST /api/login` must carry it
     in its JSON body, matching the cookie (constant-time compare), else 403 before any
     password check (a refused try does not count as a wrong password). The cookie is cleared
     after a successful sign-in. Tests cover match, mismatch, missing, empty, wrong type and a
     missing cookie. WEB-CSRF now holds.

## Limits of these tests

- The lockout run uses wrong passwords for a name that does not exist (`operator`); the
  limit is per client address, so it applies the same to real names (also covered by
  `tests/test_standalone.py`).
- No probe signs in, so pages behind a session or the token (the camera page, the API,
  streams) are not attacked here; the unit and end-to-end tests cover their guard.

## Run it locally

```bash
python -m venv /tmp/rt && . /tmp/rt/bin/activate
pip install "git+https://github.com/855princekumar/edge-redteam@v0.2.0" -r requirements.txt

# standalone mode on a throwaway data folder
APP_DATA=/tmp/sb-rt SB_PASSWORD="$(openssl rand -hex 16)" python run.py set-user ci-admin admin
APP_DATA=/tmp/sb-rt SB_STANDALONE=1 SB_HOST=127.0.0.1 SB_PORT=8090 python run.py &
edge-redteam run web --target http://127.0.0.1:8090 --profile ci/redteam.json --name streambridge --out report/

# token mode, as behind EdgeShell
APP_DATA=/tmp/sb-rt2 SB_TOKEN="$(openssl rand -hex 32)" SB_HOST=127.0.0.1 SB_PORT=8091 python run.py &
edge-redteam run web --target http://127.0.0.1:8091 --profile ci/redteam-edgeshell.json --out report-token/

# ZAP baseline (Docker; on Docker Desktop use host.docker.internal instead of 127.0.0.1)
docker run --rm --network host ghcr.io/zaproxy/zaproxy:stable zap-baseline.py -t http://127.0.0.1:8090/ -I
```

Stop the two StreamBridge copies afterwards and delete `/tmp/sb-rt*`.
