# Release audits

Every StreamBridge release needs an audit report here before its tag can pass the release
gate (`.github/workflows/release-gate.yml`, which calls edge-redteam's shared
`release-audit.yml`).

The rule:

- the report for version X.Y.Z is `docs/audits/X.Y.Z.md` (for tag `v2.5.0`: `docs/audits/2.5.0.md`);
- it must contain this exact line, on a line of its own:

  ```
  Open confirmed findings: 0
  ```

- a tag without the report, or with any other count, fails the gate.

What a report should hold: the date, the commit, the edge-redteam version, the counts from
the red team run (held, gap, failed, error, skipped), the ZAP baseline result, and what
happened to each finding listed in [../SECURITY-TESTING.md](../SECURITY-TESTING.md) (fixed,
or accepted by the maintainer with a written reason). A finding that is still open means the
line cannot say 0.

No report exists yet for releases made before this gate (2.4.0 and earlier); none is
written after the fact.
