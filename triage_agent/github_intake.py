"""Training-led GitHub issue triage runner.

Loop: find open issues -> consult training/*.md and learned.md -> record a
blocked handoff request when the requested work cannot be executed and
independently verified by this runner. This runner is triage-only: it does not
execute task fixes and never closes issues.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

REPO = os.environ.get("GITHUB_REPOSITORY", "").strip()
HANDOFF_AGENT = "SOL"
HANDOFF_LABEL = "agent-sol"
HANDOFF_MARKER = "<!-- triage-handoff:v1 issue={number} -->"
PROTECTED_ISSUES = {6: "canonical team room", 245: "protected Icarus-related issue"}
TRAINING_DIR = Path("training")
LEARNED_FILE = Path("icarus/memory/learned.md")


def gh(method: str, endpoint: str, payload: dict | None = None):
    if method not in {"GET", "POST"}:
        raise RuntimeError("Triage runner is not permitted to mutate issue state")
    if method == "POST":
        allowed_post = (
            endpoint == f"repos/{REPO}/labels"
            or re.fullmatch(
                rf"repos/{re.escape(REPO)}/issues/\d+/(labels|comments)", endpoint
            ) is not None
        )
        if not allowed_post:
            raise RuntimeError("Triage runner may only create triage labels and handoff comments")
    cmd = ["gh", "api", "--method", method, endpoint]
    kwargs = {"check": True, "capture_output": True, "text": True, "timeout": 60}
    if payload is not None:
        cmd += ["--input", "-"]
        kwargs["input"] = json.dumps(payload)
    out = subprocess.run(cmd, **kwargs).stdout
    return json.loads(out) if out.strip() else {}


def gh_paginated(endpoint: str):
    cmd = ["gh", "api", "--paginate", "--slurp", endpoint]
    raw = subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=120).stdout
    pages = json.loads(raw)
    if not isinstance(pages, list):
        raise RuntimeError("Unexpected paginated GitHub API response")
    if pages and isinstance(pages[0], list):
        return [row for page in pages for row in page]
    return pages


def read_knowledge() -> list[tuple[str, str]]:
    docs = []
    if not TRAINING_DIR.is_dir():
        raise RuntimeError("training/ directory is missing")
    for path in sorted(TRAINING_DIR.glob("*.md")):
        docs.append((str(path), path.read_text(encoding="utf-8")))
    if not LEARNED_FILE.is_file():
        raise RuntimeError("icarus/memory/learned.md is missing")
    docs.append((str(LEARNED_FILE), LEARNED_FILE.read_text(encoding="utf-8")))
    return docs


def recipes_from(docs):
    recipes = []
    for source, content in docs:
        for block in re.findall(
            r"<!-- TRIAGE_RECIPE_BEGIN -->(.*?)<!-- TRIAGE_RECIPE_END -->",
            content, flags=re.DOTALL,
        ):
            fields = {}
            for line in block.splitlines():
                match = re.match(r"^\s*(ISSUE_MATCH|ACTION|RESOLUTION):\s*(.*?)\s*$", line)
                if match:
                    fields[match.group(1)] = match.group(2)
            if fields.get("ISSUE_MATCH") and fields.get("ACTION") and fields.get("RESOLUTION"):
                recipes.append({"source": source, **fields})
    return recipes


def matching_recipes(issue, recipes):
    title = (issue.get("title") or "").casefold()
    matches = []
    for recipe in recipes:
        selector = recipe["ISSUE_MATCH"]
        if selector.startswith("number:") and selector[7:].strip() == str(issue["number"]):
            matches.append(recipe)
        elif selector.startswith("title_contains:"):
            phrase = selector[len("title_contains:"):].strip().casefold()
            if phrase and phrase in title:
                matches.append(recipe)
    return matches


def ensure_label():
    labels = gh_paginated(f"repos/{REPO}/labels?per_page=100")
    if HANDOFF_LABEL not in {x.get("name", "").casefold() for x in labels}:
        gh("POST", f"repos/{REPO}/labels", {
            "name": HANDOFF_LABEL, "color": "ededed",
            "description": "Issue handed off by the training-led triage runner to SOL",
        })


def comments(number):
    return gh_paginated(f"repos/{REPO}/issues/{number}/comments?per_page=100")


def handoff(issue, reason):
    number = issue["number"]
    marker = HANDOFF_MARKER.format(number=number)
    prior = comments(number)
    current_labels = {x.get("name", "").casefold() for x in issue.get("labels", [])}
    if HANDOFF_LABEL not in current_labels:
        gh("POST", f"repos/{REPO}/issues/{number}/labels", {"labels": [HANDOFF_LABEL]})
    if not any(marker in (c.get("body") or "") for c in prior):
        gh("POST", f"repos/{REPO}/issues/{number}/comments", {
            "body": f"{marker}\n**BLOCKED — handoff request to {HANDOFF_AGENT}.**\n"
                    f"Reason: {reason}\n"
                    "This runner did not execute the task. A recipe or comment is not execution evidence. "
                    "This triage runner cannot resolve tasks or close issues. "
                    "Do not treat this notice as evidence of task execution or completion."
        })
    fresh = gh("GET", f"repos/{REPO}/issues/{number}")
    fresh_comments = comments(number)
    label_ok = HANDOFF_LABEL in {x.get("name", "").casefold() for x in fresh.get("labels", [])}
    comment_ok = any(marker in (c.get("body") or "") for c in fresh_comments)
    issue_open = fresh.get("state") == "open"
    request_verified = label_ok and comment_ok
    return {
        "issue": number,
        "status": "BLOCKED" if request_verified and issue_open else "PARTIAL",
        "handoff_requested_to": HANDOFF_AGENT,
        "label_verified": label_ok,
        "handoff_request_verified": comment_ok,
        "issue_open_verified": issue_open,
        "reason": reason,
    }


def main():
    if not REPO or "/" not in REPO:
        raise RuntimeError("GITHUB_REPOSITORY is missing")
    docs = read_knowledge()
    recipes = recipes_from(docs)
    issues = gh_paginated(f"repos/{REPO}/issues?state=open&per_page=100")
    issues = [i for i in issues if "pull_request" not in i]
    ensure_label()
    report = []
    for issue in issues:
        if issue["number"] in PROTECTED_ISSUES:
            report.append({"issue": issue["number"], "status": "SKIPPED", "reason": f"protected scope: {PROTECTED_ISSUES[issue['number']]}"})
            continue
        matches = matching_recipes(issue, recipes)
        if len(matches) == 1:
            recipe = matches[0]
            report.append(handoff(
                issue,
                f"A recipe matched in {recipe['source']} with ACTION={recipe['ACTION']}, "
                "but this runner has no task executor and does not validate task-execution receipts. "
                "Recipe text alone cannot establish that the requested work was performed.",
            ))
        elif len(matches) > 1:
            report.append(handoff(issue, "Multiple documented recipes matched; refusing ambiguous action"))
        else:
            report.append(handoff(issue, "No exact documented resolution recipe matched"))
    result = {
        "repository": REPO, "open_issues_found": len(issues),
        "resolved_and_verified": sum(x["status"] == "RESOLVED" and x.get("verified") for x in report),
        "blocked_handoff_requests_verified": sum(
            x["status"] == "BLOCKED"
            and x.get("handoff_request_verified")
            and x.get("issue_open_verified")
            for x in report
        ),
        "records": report,
    }
    text = json.dumps(result, indent=2, sort_keys=True)
    Path("triage-report.json").write_text(text + "\n", encoding="utf-8")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as out:
            out.write("# Training-led triage run\n\n")
            out.write(f"- Issues found: **{len(issues)}**\n")
            out.write(f"- Resolved and verified: **{result['resolved_and_verified']}**\n")
            out.write(
                f"- Blocked handoff requests verified: **{result['blocked_handoff_requests_verified']}**\n\n"
            )
            out.write("| Issue | Result | Detail |\n|---|---|---|\n")
            for row in report:
                detail = row.get("knowledge_source") or row.get("reason", "")
                out.write(f"| #{row['issue']} | {row['status']} | {detail} |\n")
    print(text)


if __name__ == "__main__":
    main()
