# Triage Agent

The triage agent is the first-pass reader of the repo's GitHub issue
backlog. It runs on a schedule (`triage-agent-live.yml`, every 4 hours)
and does exactly one of three things with every open, unskipped issue:

1. **Try a documented, recorded fix** -- if a `TRIAGE_RECIPE` block in
   `TRAINING_MATRIX.md` or `icarus/memory/learned.md` matches the issue
   closely enough, run its `ACTION` script and then its `CHECK` script to
   see whether the fix actually resolved the issue.
2. **Hand the work off** -- if no recorded recipe matches, open a new
   `[ANY AGENT][REQUESTED]` issue any agent with capacity can claim.
3. **Skip it** -- protected issues (#6, #99, #245), issues that already
   have an external handoff label, and issues that touch protected
   operational scope (Icarus, Athena, dsh, workflows, credentials, etc.)
   are left alone entirely.

No model or outside service is used; only the repository token. Matching
which issues have a usable recorded fix is pure deterministic string
comparison against the `TRIAGE_RECIPE` blocks below -- never guesswork,
and never an LLM call.

## Writing a recipe

```
TRIAGE_RECIPE_BEGIN
ID: short-unique-id
MATCH_TERMS: comma-separated terms; at least half (rounded up) must appear in the issue title or body
ACTION: triage_agent/fixes/name.py
CHECK: triage_agent/fixes/name_check.py
TRIAGE_RECIPE_END
```

In the training file, start each line at the left margin. A recipe is a match
once at least half of its MATCH_TERMS (rounded up, minimum one) are found as
substrings in the issue text -- not every term. Matching stays deterministic;
no model or outside service judges similarity. Both scripts are
committed on `main`, get `TRIAGE_ISSUE_NUMBER`, `GITHUB_REPOSITORY` and
`GH_TOKEN`, and have 300 seconds. CHECK must read the real effect and exit
non-zero unless the issue is resolved. A changed block or script is tried again;
an unchanged one is not.

## Hard boundary

The triage agent never touches its own source, Icarus's runtime, workflow
files, or credentials -- those are always routed to a human or a
specifically-authorized agent, never resolved automatically here.

## Live GitHub execution

Every run is a live GitHub API call against issues, labels and comments
in this repository; there is no dry-run mode. A failed post-write
readback is always reported as an error, never silently treated as
success.

## Runtime contract

`triage_agent/github_intake.py`'s `main()` requires `GITHUB_REPOSITORY`
(`owner/repo`) and a `GH_TOKEN`/`GITHUB_TOKEN` with issue read/write
scope. It writes `triage-report.json` with per-issue status, counts of
new handoffs and errors, so a run's outcome can be checked without
re-reading every issue.
