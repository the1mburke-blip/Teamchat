#!/usr/bin/env python3
"""Execute explicit issue resolution contracts or create actionable agent handoffs."""
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = os.environ["GITHUB_REPOSITORY"]
API_ROOT = f"repos/{REPO}"
REPORT = {"repository": REPO, "started_at": datetime.now(timezone.utc).isoformat(), "processed": []}


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def github_api(args, payload=None):
    command = ["gh", "api", *args]
    if payload is not None:
        command += ["--input", "-"]
    result = subprocess.run(
        command,
        input=json.dumps(payload) if payload is not None else None,
        text=True,
        capture_output=True,
        timeout=90,
    )
    if result.returncode:
        raise RuntimeError(f"GitHub API exit {result.returncode}: {result.stderr[-3000:]}")
    return json.loads(result.stdout) if result.stdout.strip() else {}


def get_all_pages(endpoint):
    result = subprocess.run(
        ["gh", "api", "--paginate", "--slurp", endpoint],
        text=True,
        capture_output=True,
        timeout=180,
    )
    if result.returncode:
        raise RuntimeError(f"GitHub list exit {result.returncode}: {result.stderr[-3000:]}")
    pages = json.loads(result.stdout or "[]")
    return [item for page in pages for item in page] if pages and isinstance(pages[0], list) else pages


def read_contract(issue_body, name):
    fence = re.escape("```")
    match = re.search(r"(?ms)^" + fence + re.escape(name) + r"\s*\n(.*?)\n" + fence, issue_body)
    if not match:
        return None
    argv = json.loads(match.group(1))
    if not isinstance(argv, list) or not argv or not all(isinstance(item, str) and item for item in argv):
        raise ValueError(f"{name} must be a non-empty JSON argv array")
    return argv


def execute(argv):
    # The issue-supplied process receives no GitHub or Actions runtime credentials.
    environment = os.environ.copy()
    for key in ("GH_TOKEN", "GITHUB_TOKEN", "ACTIONS_RUNTIME_TOKEN"):
        environment.pop(key, None)
    started = timestamp()
    try:
        result = subprocess.run(
            argv,
            cwd=os.getcwd(),
            env=environment,
            text=True,
            capture_output=True,
            timeout=300,
        )
        return {
            "started_at": started,
            "finished_at": timestamp(),
            "argv": argv,
            "exit_code": result.returncode,
            "stdout": result.stdout[-10000:],
            "stderr": result.stderr[-10000:],
        }
    except subprocess.TimeoutExpired as error:
        return {
            "started_at": started,
            "finished_at": timestamp(),
            "argv": argv,
            "exit_code": 124,
            "stdout": str(error.stdout or "")[-10000:],
            "stderr": (str(error.stderr or "") + "\nTIMEOUT after 300 seconds")[-10000:],
        }


def handoff(issue, reason, attempts):
    number = int(issue["number"])
    marker = f"<!-- auto-resolver-handoff:issue-{number} -->"
    created = timestamp()
    body = (
        f"{marker}\nSource issue: #{number} ({issue.get('html_url', '')})\n\n"
        f"**Exact blocker**\n{reason}\n\n"
        f"**Timestamped attempts (UTC)**\n```json\n{json.dumps(attempts, indent=2)}\n```\n\n"
        "**Next action:** An available agent must inspect the source issue, obtain missing tools, "
        "permissions or credentials through its authorized route, complete the work, and report "
        "physical evidence on the source issue. Keep the source issue open until independently verified.\n"
        f"Created: {created}"
    )
    task = github_api(
        ["--method", "POST", f"{API_ROOT}/issues"],
        {"title": f"[HANDOFF] Blocker on Issue #{number}", "body": body},
    )
    task_number = int(task["number"])
    task_url = task.get("html_url") or f"https://github.com/{REPO}/issues/{task_number}"
    github_api(
        ["--method", "POST", f"{API_ROOT}/issues/{task_number}/comments"],
        {"body": f"Timestamped handoff record created {created}.\n\n{body}"},
    )
    github_api(
        ["--method", "POST", f"{API_ROOT}/issues/{number}/comments"],
        {"body": f"Execution handoff created: {task_url}\nExact blocker: {reason}"},
    )
    return {"handoff_issue": task_number, "handoff_url": task_url, "reason": reason}


def main():
    all_issues = get_all_pages(f"{API_ROOT}/issues?state=open&per_page=100")
    open_issues = [item for item in all_issues if "pull_request" not in item]

    for issue in open_issues:
        title = str(issue.get("title") or "")
        labels = {str(label.get("name") or "").casefold() for label in issue.get("labels", [])}
        if title.startswith("[HANDOFF]") or "agent-handoff" in labels:
            continue

        number = int(issue["number"])
        existing_marker = f"<!-- auto-resolver-handoff:issue-{number} -->"
        if any(existing_marker in str(item.get("body") or "") for item in open_issues):
            print(json.dumps({"issue": number, "status": "AWAITING_EXISTING_HANDOFF"}), flush=True)
            continue

        record = {
            "issue": number,
            "title": title,
            "started_at": timestamp(),
            "attempts": [],
        }
        try:
            body = str(issue.get("body") or "")
            command = read_contract(body, "AUTO_RESOLVE_COMMAND")
            verification = read_contract(body, "AUTO_RESOLVE_VERIFY")

            if command is None:
                outcome = handoff(
                    issue,
                    "No explicit AUTO_RESOLVE_COMMAND execution contract is present in the issue body.",
                    record["attempts"],
                )
                record.update({"status": "HANDOFF", **outcome})
            elif verification is None:
                outcome = handoff(
                    issue,
                    "AUTO_RESOLVE_VERIFY is missing; execution cannot be accepted as resolved.",
                    record["attempts"],
                )
                record.update({"status": "HANDOFF", **outcome})
            else:
                execution = execute(command)
                record["attempts"].append(execution)
                if execution["exit_code"] != 0:
                    outcome = handoff(
                        issue,
                        f"Resolution command exited {execution['exit_code']}.",
                        record["attempts"],
                    )
                    record.update({"status": "HANDOFF", **outcome})
                else:
                    check = execute(verification)
                    record["attempts"].append(check)
                    if check["exit_code"] != 0:
                        outcome = handoff(
                            issue,
                            f"Verification command exited {check['exit_code']}.",
                            record["attempts"],
                        )
                        record.update({"status": "HANDOFF", **outcome})
                    else:
                        closed = github_api(
                            ["--method", "PATCH", f"{API_ROOT}/issues/{number}"],
                            {"state": "closed", "state_reason": "completed"},
                        )
                        if closed.get("state") != "closed":
                            raise RuntimeError("Issue close readback did not confirm state=closed")
                        record.update({"status": "RESOLVED_VERIFIED", "closed_at": timestamp()})
        except Exception as error:
            record.update({"status": "ERROR", "error": f"{type(error).__name__}: {error}"})

        record["finished_at"] = timestamp()
        REPORT["processed"].append(record)
        print(json.dumps(record), flush=True)

    counts = {}
    for item in REPORT["processed"]:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    REPORT.update({
        "finished_at": timestamp(),
        "counts": counts,
        "status": "COMPLETED" if counts.get("ERROR", 0) == 0 else "COMPLETED_WITH_ERRORS",
    })
    Path("auto-resolver-report.json").write_text(json.dumps(REPORT, indent=2) + "\n")
    print(json.dumps({"status": REPORT["status"], "counts": counts}), flush=True)
    return 1 if counts.get("ERROR", 0) else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(json.dumps({"status": "FATAL", "error": f"{type(error).__name__}: {error}"}), file=sys.stderr)
        sys.exit(1)
