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
a written reason that is printed in each report.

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

Run on 2026-12-28 at 11:37 UTC with edge-redteam 0.2.0 (local clone, branch `feat/0.2.0` at
commit 40bae77),
StreamBridge 2.4.0 with Python 3.14 and waitress 3.0.2 on Windows, no camera.

| Mode | Held (stopped) | Gap (known) | Failed | Error | Skipped |
| --- | --- | --- | --- | --- | --- |
| Standalone (`ci/redteam.json`) | 4 | 2 | 0 | 0 | 1 |
| Token mode (`ci/redteam-edgeshell.json`) | 3 | 1 | 0 | 0 | 3 |

Before the profiles, the plain pack (an earlier 0.2.0 build) gave, in standalone mode, 2
failed (`WEB-HEADERS`; `WEB-AUTH-LOCKOUT`, whose form posts without `X-Requested-With` were all
refused with 403 before any password check), 2 errors (`WEB-COOKIE-FLAGS`, `WEB-CSRF`: nothing
to judge at `/`) and 3 held. Each of those is explained below; none was hidden.

### Standalone mode

| ID | Expected | Result | Evidence | Reason |
| --- | --- | --- | --- | --- |
| WEB-HEADERS | gap | gap | `/login`: HTTP 200, missing X-Frame-Options | OPEN FINDING 1 |
| WEB-AUTH-LOCKOUT | stopped | stopped | `POST /api/login` as JSON with `X-Requested-With: streambridge`: 401, 401, 401, 401, 401, then 429 | profile sets the path, JSON body, field names `user` and `password`, and the header |
| WEB-COOKIE-FLAGS | stopped | skipped | not run by the pack; by hand: `HttpOnly; SameSite=Strict`, no `Secure` | the cookie appears only after a successful sign-in, which the probe does not do; see OPEN FINDING 2 |
| WEB-CSRF | gap | gap | `/login`: a form with no anti-CSRF token and no SameSite cookie | OPEN FINDING 3 |
| WEB-OPEN-REDIRECT | stopped | stopped | `/?next=http://198.51.100.13/`: HTTP 302 to `login`, not off-site | |
| WEB-PATH-TRAVERSAL | stopped | stopped | `/static/../../../../etc/passwd`: HTTP 404, no file contents | |
| WEB-VERBOSE-ERRORS | stopped | stopped | `/static/edge-redteam-does-not-exist-%ff`: HTTP 404, fixed JSON message | |

### Token mode (as behind EdgeShell)

| ID | Expected | Result | Evidence | Reason |
| --- | --- | --- | --- | --- |
| WEB-HEADERS | gap | gap | `/`: HTTP 401, missing X-Frame-Options | OPEN FINDING 1 |
| WEB-AUTH-LOCKOUT | stopped | skipped | not run | no sign-in in this mode: EdgeShell signs people in; without the token everything is 401 |
| WEB-COOKIE-FLAGS | stopped | skipped | not run | no cookie in this mode: access is the token header EdgeShell adds |
| WEB-CSRF | stopped | skipped | not run | no page or form without the token; changes also need `X-Requested-With` |
| WEB-OPEN-REDIRECT | stopped | stopped | HTTP 401, no off-site redirect | |
| WEB-PATH-TRAVERSAL | stopped | stopped | `/static/../../../../etc/passwd`: HTTP 401, no file contents | |
| WEB-VERBOSE-ERRORS | stopped | stopped | HTTP 401, no stack trace | |

### OWASP ZAP baseline

Run on 2026-12-28 at about 11:45 UTC with `ghcr.io/zaproxy/zaproxy:stable` (Docker Desktop,
target `http://host.docker.internal:18130/`, the standalone copy), the shared rules from
edge-redteam 0.2.0, no extra rules:

| FAIL | WARN | INFO | IGNORE | PASS |
| --- | --- | --- | --- | --- |
| 0 | 5 | 0 | 1 | 62 |

ZAP saw 9 URLs (the redirect to the sign-in page, `/login`, `/static/*`). The warnings:

| Rule | What ZAP saw | Note |
| --- | --- | --- |
| 10024 Sensitive information in URL | `/login?password=ZAP&username=ZAP` | ZAP submitted the sign-in form itself, without its script. A browser would not: the page's CSP has `form-action 'none'`, and the script posts JSON to `/api/login` |
| 10063 Permissions-Policy header not set | `/`, `/login`, `/static/login.js` | header hygiene, a warning in the shared rules |
| 90004 Cross-Origin-Embedder-Policy missing | `/`, `/login` and others | header hygiene |
| 10109 Modern web application | `/login` | informational |
| 10111 Authentication request identified | `/login` | informational |

The anti-clickjacking rule (10020) passed: ZAP accepts the CSP's `frame-ancestors 'none'`,
unlike the pack's WEB-HEADERS check (open finding 1).

## Open findings

These are reported, not fixed: the maintainer decides. Each one is marked in the profile so
CI stays green while the finding shows in every report.

1. **No X-Frame-Options header** (both modes, every response). The Content-Security-Policy
   sends `frame-ancestors 'none'`, which current browsers honour and which supersedes
   X-Frame-Options, so framing is already refused there; the header would cover old browsers
   and the pack's check.
2. **Session cookie without `Secure` behind a TLS proxy** (standalone, found by hand). The
   code sets `Secure` when `request.is_secure` or `X-Forwarded-Proto: https`, but waitress
   3.0.2 drops `X-Forwarded-Proto` when no `trusted_proxy` is configured
   (`clear_untrusted_proxy_headers` is on by default), and `main.py` sets none. A sign-in
   POST with `X-Forwarded-Proto: https` got `Set-Cookie: sb_session=...; HttpOnly; Path=/;
   SameSite=Strict`, with no `Secure`. The unit tests use Flask's test client, not waitress,
   so they do not see it. The README's "Secure over HTTPS" holds only when StreamBridge
   itself serves TLS, which it does not.
3. **Sign-in form without an anti-CSRF token or SameSite cookie** (standalone). The pack's
   view. StreamBridge's defence is different: every POST, including `/api/login`, must carry
   `X-Requested-With: streambridge` (checked by hand: 403 without it), a header another site
   cannot make a browser send without a CORS approval StreamBridge never gives; the page's
   CSP also has `form-action 'none'`. Requiring a custom request header is a recognized CSRF
   defence (the OWASP CSRF Prevention Cheat Sheet lists it), but the pack's probe only
   recognizes a token field or a SameSite cookie. The maintainer decides whether the header
   defence is accepted (and the finding closed) or a token is added.

## Limits of these tests

- The lockout run uses wrong passwords for a name that does not exist (`operator`); the
  limit is per client address, so it applies the same to real names (also covered by
  `tests/test_standalone.py`).
- No probe signs in, so pages behind a session or the token (the camera page, the API,
  streams) are not attacked here; the unit and end-to-end tests cover their guard.
- The lockout counts failures per client address; behind a proxy every visitor shares the
  proxy's address, so five wrong passwords from anyone pause sign-in for everyone for five
  minutes. Not a finding of the pack, noted for the maintainer.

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
