#!/usr/bin/env python3
"""Read authorized Teamchat task directives and publish delegation receipts.

Execution directives declare one repository-relative `Source File:` field.
Scheduled backlog issues use `[SOURCE_FILE]`. The echo canary has no file.
"""

import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path, PurePosixPath

from icarus.core import pilot_state


TASK_HEADER = "[TASK_INCOMING]"
DISPATCH_HEADER = "[ICARUS DISPATCH]"
CLAIM_HEADER = "[ICARUS CLAIM]"
ADJUDICATION_HEADER = "[ICARUS ADJUDICATION: PASS]"
WORK_RECEIPT = "[WORK] EXECUTION RECEIPT"
EXECUTION_HEADER = "[ICARUS EXECUTION RECEIPT]"
VERIFICATION_HEADER = "[ICARUS INDEPENDENT VERIFICATION]"
TERMINAL_HEADER = "[ICARUS TERMINAL EVIDENCE]"
TERMINAL_CLOSED_HEADER = "[ICARUS TERMINAL CLOSED]"
CODEX_WAKE_HEADER = "[ICARUS CODEX WAKE RELAY REQUEST]"
CODEX_WAKE_WAIT_SECONDS = 180
WAKE_ISSUE = 8
TEAMCHAT_WAKE_HEADER = "[TEAMCHAT_WAKE]"
ECHO_DIRECTIVE = "Echo test for task intake and worker delegation verification."
MONITOR_ONLY_MARKER = re.compile(
    r"^\s*(\[ICARUS SUPERVISORY DIRECTIVE\]|ICARUS_RUN)(?=\s|$)",
    re.IGNORECASE | re.MULTILINE,
)
TRUSTED_ASSOCIATIONS = {"OWNER", "MEMBER", "COLLABORATOR"}
CHAIRS = {"[WORK]", "[CODEX]", "[SOL]", "[LUNA]", "[GRACE]", "[CLAUDE]", "[ANY]"}
LEGACY_CHAIRS = {"[WORK]", "[SOL]"}
READY = {"REQUESTED", "READY", "TODO", "BACKLOG", "OPEN"}
UNAVAILABLE = {
    "BLOCKED", "IN PROGRESS", "CLAIMED", "EXECUTING", "VERIFYING", "WAITING",
    "WAITING FOR RECEIPT", "ADJUDICATED", "DONE", "CLOSED", "PASS", "FAIL",
    "PARTIAL", "SUPERSEDED", "WONTFIX", "ON HOLD", "DRAFT",
    "NEEDS OWNER", "CANCELLED",
}
PRIORITY = {"CRITICAL": 0, "URGENT": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}
PAGE_SIZE = 100
STATUS_PATH = "icarus_status.json"
LEDGER_PATH = "RUN_LOG.jsonl"
REPO_ROOT = Path(__file__).resolve().parents[2]
CHAIR_FALLBACK_ORDER = ("[CODEX]", "[SOL]", "[LUNA]", "[GRACE]")
# Chairs picked up by their own scheduled Teamchat check rather than a live availability
# report. They are tried only after every enrolled seat (ANY, or code-task fallback), so live
# seats keep priority and non-code holds/pilot behaviour are unchanged.
SCHEDULED_PICKUP_CHAIRS = ("[CLAUDE]",)
# Owner setting 2026-11-25: backlog tasks handed out per duty run (raise later if needed).
MAX_BACKLOG_DISPATCHES_PER_RUN = 3


def benched_seats_from_text(value):
    return {
        match.group(1).upper()
        for match in re.finditer(r"\b([A-Za-z][A-Za-z0-9_-]*)\s+is\s+benched\b",
                                 str(value or ""), re.IGNORECASE)
    }


def load_benched_seats():
    path = REPO_ROOT / "icarus" / "memory" / "current-state.md"
    if not path.is_file():
        raise RuntimeError("icarus/memory/current-state.md missing; refusing chair selection")
    return benched_seats_from_text(path.read_text(encoding="utf-8"))


def is_code_task(value):
    return bool(re.search(
        r"\b(implement|code|fix|refactor|bug|runtime|workflow|python|javascript|typescript|compile|build|source file)\b",
        str(value or ""), re.IGNORECASE,
    ))


def available_dispatch_chair(preferred, states, reporters, benched_seats=None, *, code_task=False):
    """Keep the requested eligible chair; never route to a benched seat."""
    preferred_seat = preferred.strip("[]")
    benched = {str(seat).strip("[]").upper() for seat in (benched_seats or set())}
    if preferred_seat.upper() == "ANY":
        for chair in CHAIR_FALLBACK_ORDER:
            seat = chair.strip("[]")
            if seat in reporters and seat.upper() not in benched and states.get(seat) == "available":
                return chair
        return next((chair for chair in SCHEDULED_PICKUP_CHAIRS
                     if chair.strip("[]").upper() not in benched), None)
    if preferred_seat.upper() not in benched and (
            preferred in SCHEDULED_PICKUP_CHAIRS or states.get(preferred_seat) == "available"):
        return preferred
    fallback_order = ("[CODEX]",) if code_task else CHAIR_FALLBACK_ORDER
    for chair in fallback_order:
        seat = chair.strip("[]")
        if (chair != preferred and seat in reporters and seat.upper() not in benched
                and states.get(seat) == "available"):
            return chair
    # A missing or expired availability report is not a refusal: the assignment stays with its
    # named seat, which picks it up on its own timer. Only a bench or an explicit fresh
    # "unavailable" report moves it.
    if preferred_seat.upper() not in benched and states.get(preferred_seat, "unknown") == "unknown":
        return preferred
    if not code_task:
        return None
    return next((chair for chair in SCHEDULED_PICKUP_CHAIRS
                 if chair != preferred and chair.strip("[]").upper() not in benched), None)


def direct_dispatch_chair(preferred, benched_seats=None):
    """Resolve a task's named seat without heartbeat or enrollment gates."""
    benched = {str(seat).strip("[]").upper() for seat in (benched_seats or set())}
    seat = preferred.strip("[]").upper()
    if seat == "ANY":
        order = (*SCHEDULED_PICKUP_CHAIRS, *CHAIR_FALLBACK_ORDER)
        return next((chair for chair in order if chair.strip("[]").upper() not in benched), None)
    return None if seat in benched else preferred


def call_github_api(url, token, method="GET", payload=None):
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "ICARUS-Supervisory-Runner",
    }
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")

    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            if not 200 <= response.status < 300:
                raise RuntimeError(f"HTTP {response.status}")
            data = {} if response.status == 204 else json.load(response)
            return data, response.headers.get("Link", "")
    except (OSError, ValueError, RuntimeError) as error:
        raise RuntimeError(f"{method} {url}: {error}") from error


def fetch_pages(url, token):
    items = []
    page = 1
    separator = "&" if "?" in url else "?"
    while True:
        batch, links = call_github_api(f"{url}{separator}per_page={PAGE_SIZE}&page={page}", token)
        if not isinstance(batch, list):
            raise ValueError(f"GitHub returned an invalid list for {url}")
        items.extend(batch)
        if not any(link.strip().endswith('rel="next"') for link in links.split(",")):
            return items
        page += 1


def parse_field(line):
    label, separator, value = line.partition(":")
    if not separator:
        return "", ""
    return " ".join(label.casefold().replace("_", " ").split()), value.strip()


def comment_packets(comments, header, *, bot_only=False):
    for comment in comments:
        body = comment.get("body") or ""
        first, _, fields = body.partition("\n")
        is_bot = (comment.get("user") or {}).get("login") == "github-actions[bot]"
        trusted = comment.get("author_association") in TRUSTED_ASSOCIATIONS
        if first.strip() == header and (is_bot or (trusted and not bot_only)):
            pairs = [parse_field(line) for line in fields.splitlines()
                     if ":" in line and (header != DISPATCH_HEADER or line == line.lstrip())]
            packet = dict(pairs)
            if len(pairs) == len(packet) and packet.get("task id"):
                yield comment, packet


def post_comment(url, token, body):
    receipt, _ = call_github_api(url, token, "POST", {"body": body})
    comment_id = receipt.get("id")
    if type(comment_id) is not int or comment_id <= 0:
        raise ValueError("GitHub did not return a valid issue comment ID")
    return comment_id


def issue_field(issue, name):
    body = issue.get("body") or ""
    # Generic triage wrappers embed the source issue verbatim. Only their own
    # preamble controls routing; nested source fields must not make it ambiguous.
    if body.startswith("<!-- triage-agent-task:v2 "):
        body = body.split("\nSOURCE REQUEST:", 1)[0]
    values = re.findall(rf"^\[{name}\][ \t]+([^\n]+)", body, re.I | re.M)
    # Multiple conflicting fields are ambiguous and must not grant authority.
    return values[0].strip() if len(values) == 1 else ("AMBIGUOUS" if values else "")


def normalized(value):
    return " ".join(re.sub(r"[-_]", " ", value.upper()).split())


def owner_originated_bot_task(issue, owner_comments):
    """Trust a bot-created task only when it points to a real owner command on #99."""
    if (issue.get("user") or {}).get("login") != "github-actions[bot]":
        return False
    body = issue.get("body") or ""
    match = re.search(
        r"^\[PROPOSED_BY\] ICARUS on owner ping from issue #99, comment ([1-9][0-9]*)$",
        body, re.MULTILINE,
    )
    if not match:
        return False
    source = owner_comments.get(int(match.group(1)))
    if (not source or source.get("author_association") != "OWNER"
            or (source.get("user") or {}).get("id") != 324897963):
        return False
    command = (source.get("body") or "").lstrip()
    return (command.startswith("ICARUS_RUN ") or command == "ICARUS_RUN"
            or command.startswith("[ICARUS SUPERVISORY DIRECTIVE] ")
            or command == "[ICARUS SUPERVISORY DIRECTIVE]")


def triage_agent_task(issue):
    """Recognise only the canonical bot-created generic triage handoff format."""
    body = issue.get("body") or ""
    first_line = body.splitlines()[0] if body.splitlines() else ""
    marker = re.fullmatch(r"<!-- triage-agent-task:v2 source=([1-9][0-9]{0,9}) -->", first_line)
    if ((issue.get("user") or {}).get("login") != "github-actions[bot]" or not marker):
        return False
    source_number = marker.group(1)
    labels = {normalized(label.get("name", "")) for label in issue.get("labels", [])}
    source_link = re.search(
        rf"^SOURCE ISSUE: https://github\.com/[^/\s]+/[^/\s]+/issues/{source_number}$",
        body, re.MULTILINE,
    )
    return (
        {"AGENT ANY", "TRIAGE AGENT TASK"} <= labels
        and issue_field(issue, "TASK_ID") == f"TEAMCHAT-TRIAGE-{source_number}"
        and issue_field(issue, "TO") == "[ANY AVAILABLE EXECUTOR]"
        and normalized(issue_field(issue, "STATUS")) == "REQUESTED"
        and normalized(issue_field(issue, "ACTIVE_OWNER")) == "NONE"
        and source_link is not None
    )


def backlog_candidate(issue, authorized_bot_task=False):
    triage_task = triage_agent_task(issue)
    trusted_author = issue.get("author_association") in TRUSTED_ASSOCIATIONS
    if (issue.get("state") != "open" or issue.get("assignees")
            or issue.get("assignee") or not (trusted_author or authorized_bot_task or triage_task)):
        return None
    labels = {normalized(label["name"]) for label in issue.get("labels", [])}
    states = set() if triage_task else {
        re.sub(r"^STATUS\s*:\s*", "", label) for label in labels
    }
    title = " ".join((issue.get("title") or "").split())
    # A triage wrapper's source title is quoted in its own title. Its source
    # status must not override the wrapper's explicit REQUESTED state.
    title_tags = title.split("Resolve Teamchat issue", 1)[0] if triage_task else title
    tags = {normalized(tag) for tag in re.findall(r"\[([^\]]+)\]", title_tags)}
    state = normalized(re.split(r"\s+[—–-]\s+", issue_field(issue, "STATUS"), maxsplit=1)[0])
    active_owner = re.split(r"\s+[—–-]\s+", issue_field(issue, "ACTIVE_OWNER"), maxsplit=1)[0]
    chair = issue_field(issue, "TO") or "[WORK]"
    if chair == "[ANY AVAILABLE EXECUTOR]":
        chair = "[ANY]"
    if (not title or (states | tags | {state}) & UNAVAILABLE
            or not ((states | tags | {state}) & READY)
            or (state and state not in READY)
            or active_owner.strip("[]").upper() not in {"", "NONE"}
            or chair not in CHAIRS):
        return None
    cost = issue_field(issue, "COST")
    if cost and not re.match(r"^(?:€|EUR\s*)0(?:[.,]00)?(?=\s|[.;,](?!\d)|$)", cost, re.I):
        return None
    priorities = []
    for value in labels | tags | {normalized(issue_field(issue, "PRIORITY"))}:
        value = re.sub(r"^PRIORITY\s*:\s*", "", value)
        if re.fullmatch(r"P[0-4]", value):
            priorities.append(int(value[1]))
        elif value in PRIORITY:
            priorities.append(PRIORITY[value])
    return min(priorities, default=4), issue["number"], chair, title


def adjudicate_canaries(repo, mailbox, comments, dispatches, outbox_url, token, record):
    adjudicated = {packet["task id"] for _, packet in
                   comment_packets(comments, ADJUDICATION_HEADER, bot_only=True)}
    intakes = {
        packet["task id"]: (comment, packet)
        for comment, packet in comment_packets(comments, TASK_HEADER)
        if comment.get("author_association") == "OWNER"
        and packet.get("directive") == ECHO_DIRECTIVE
        and packet.get("target chair") == "[WORK]"
    }
    receipts = list(comment_packets(comments, WORK_RECEIPT))
    claims = {comment["id"]: (comment, packet)
              for comment, packet in comment_packets(comments, "[WORK] CLAIMED")}
    link = f"https://github.com/{repo}/issues/{mailbox}#issuecomment-"
    waiting = []
    for dispatch, packet in dispatches:
        task_id = packet["task id"]
        if (not task_id.startswith("CANARY-INTAKE-") or task_id in adjudicated
                or packet.get("target chair") != "[WORK]"
                or packet.get("directive") != ECHO_DIRECTIVE or task_id not in intakes):
            continue
        intake, _ = intakes[task_id]
        owner = (intake.get("user") or {}).get("login")
        for receipt, result in receipts:
            claim_link = result.get("work claim", "")
            claim_id = claim_link.removeprefix(link)
            if not claim_link.startswith(link) or not claim_id.isdecimal() or int(claim_id) not in claims:
                continue
            claim, claim_fields = claims[int(claim_id)]
            if (result["task id"] != task_id or result.get("worker result") != "ECHO_COMPLETE"
                    or result.get("executor") != "ChatGPT" or result.get("echo") != ECHO_DIRECTIVE
                    or result.get("owner intake") != link + str(intake["id"])
                    or result.get("icarus dispatch") != link + str(dispatch["id"])
                    or claim_fields["task id"] != task_id
                    or claim_fields.get("dispatch") != link + str(dispatch["id"])
                    or not owner or any(
                        c.get("author_association") != "OWNER" or (c.get("user") or {}).get("login") != owner
                        for c in (claim, receipt))
                    or not intake["id"] < dispatch["id"] < claim["id"] < receipt["id"]):
                continue
            comment_id = post_comment(outbox_url, token, (
                f"{ADJUDICATION_HEADER}\nTask ID: {task_id}\n"
                f"Owner intake: {link}{intake['id']}\nIcarus dispatch: {link}{dispatch['id']}\n"
                f"Work claim: {claim_link}\nWork receipt: {link}{receipt['id']}\n"
                f"Pulse run ID: {os.environ.get('GITHUB_RUN_ID', 'local')}\n"
                "Evidence: authorized source, dispatch, claim and exact echo agree."
            ))
            record["adjudication_receipts"].append({
                "task_id": task_id, "work_receipt_comment_id": receipt["id"],
                "adjudication_comment_id": comment_id,
            })
            adjudicated.add(task_id)
            break
        else:
            waiting.append({"task_id": task_id, "dispatch_comment_id": dispatch["id"]})
    return waiting


def load_agent_signers(raw):
    """Load enrolled raw Ed25519 public keys from trusted runner configuration."""
    config = json.loads(raw)
    if not isinstance(config, dict) or config.keys() != {"executors", "verifier"}:
        raise ValueError("Invalid ICARUS_DUTY_AGENT_SIGNERS fields")
    executors = config["executors"]
    if (not isinstance(executors, dict) or not executors or not executors.keys() <= CHAIRS
            or "[SOL]" in executors):
        raise ValueError("Invalid ICARUS_DUTY_AGENT_SIGNERS executors")
    # The enrolled verifier key is Sol's identity key. It can verify Codex work
    # or execute Sol-owned work, with Codex then acting as independent verifier.
    role_keys = {**executors, "[SOL]": config["verifier"]}
    if any(not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{64}", key)
           for key in role_keys.values()):
        raise ValueError("Invalid ICARUS_DUTY_AGENT_SIGNERS public key")
    signers = {role: bytes.fromhex(key) for role, key in role_keys.items()}
    if len(set(signers.values())) != len(signers):
        raise ValueError("ICARUS_DUTY_AGENT_SIGNERS requires distinct public keys")
    return signers


def agent_receipt_message(outbox_url, header, packet):
    """Canonical UTF-8 payload for an execution or independent verification signature."""
    return json.dumps({
        "domain": "icarus-duty-agent-receipt-v1",
        "outbox": outbox_url,
        "header": header,
        "fields": {key: value for key, value in packet.items() if key != "agent signature"},
    }, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("utf-8")


def verifies_agent_receipt(outbox_url, header, packet, public_key):
    signature = packet.get("agent signature", "")
    if public_key is None or not re.fullmatch(r"[0-9a-f]{128}", signature):
        return False
    with tempfile.TemporaryDirectory(prefix="icarus-agent-receipt-") as directory:
        files = Path(directory)
        # RFC 8410 SubjectPublicKeyInfo for a raw Ed25519 public key.
        (files / "key.der").write_bytes(bytes.fromhex("302a300506032b6570032100") + public_key)
        (files / "receipt").write_bytes(agent_receipt_message(outbox_url, header, packet))
        (files / "signature").write_bytes(bytes.fromhex(signature))
        result = subprocess.run(
            ["openssl", "pkeyutl", "-verify", "-rawin", "-pubin", "-keyform", "DER",
             "-inkey", "key.der", "-in", "receipt", "-sigfile", "signature"],
            cwd=files, capture_output=True, timeout=5, check=False,
        )
        return result.returncode == 0


def verified_backlog_results(comments, verifier_id, agent_signers, outbox_url):
    workers = {comment["id"]: (comment, packet)
               for comment, packet in comment_packets(comments, EXECUTION_HEADER)}
    for comment, proof in comment_packets(comments, VERIFICATION_HEADER):
        verifier = comment.get("user") or {}
        if not unedited(comment):
            continue
        if not agent_signers and (
                str(verifier.get("id")) != verifier_id or verifier.get("type") != "Bot"
                or verifier.get("login") == "github-actions[bot]"):
            continue
        worker_id = proof.get("execution comment id", "")
        if not worker_id.isascii() or not worker_id.isdecimal() or len(worker_id) > 20:
            continue
        worker, execution = workers.get(int(worker_id), ({}, {}))
        worker_user = worker.get("user") or {}
        if (type(worker_user.get("id")) is not int or worker_user["id"] <= 0
                or (not agent_signers and str(worker_user["id"]) == verifier_id)
                or not unedited(worker)
                or worker["id"] >= comment["id"]
                or execution.get("task id") != proof["task id"]
                or execution.get("dispatch comment id") != proof.get("dispatch comment id")
                or execution.get("git commit sha") != proof.get("git commit sha")
                or not re.fullmatch(r"[0-9a-f]{40}", proof.get("git commit sha", ""))
                or proof.get("scope verified") != "true"
                or proof.get("incremental spend eur") != "0"):
            continue
        exit_code = proof.get("exit code", "")
        expected = proof.get("expected sha256", "")
        observed = proof.get("observed sha256", "")
        if (not re.fullmatch(r"-?[0-9]{1,10}", exit_code)
                or not re.fullmatch(r"[0-9a-f]{64}", expected)
                or (observed != "missing" and not re.fullmatch(r"[0-9a-f]{64}", observed))):
            continue
        fingerprints = {}
        if agent_signers:
            target_chair = execution.get("target chair")
            verifier_chair = "[CODEX]" if target_chair == "[SOL]" else "[SOL]"
            executor_key = agent_signers.get(target_chair)
            verifier_key = agent_signers.get(verifier_chair)
            if (not executor_key or not verifier_key
                    or not verifies_agent_receipt(outbox_url, EXECUTION_HEADER, execution, executor_key)
                    or not verifies_agent_receipt(outbox_url, VERIFICATION_HEADER, proof, verifier_key)):
                continue
            fingerprints = {
                "executor_sha": hashlib.sha256(executor_key).hexdigest(),
                "verifier_sha": hashlib.sha256(verifier_key).hexdigest(),
            }
            if fingerprints["executor_sha"] == fingerprints["verifier_sha"]:
                continue
        yield comment, proof, execution, int(exit_code), expected, observed, fingerprints


def unedited(comment):
    created = comment.get("created_at")
    return bool(created and created == comment.get("updated_at"))


def post_and_read_comment(issues_url, outbox_url, token, body):
    comment_id = post_comment(outbox_url, token, body)
    comment, _ = call_github_api(f"{issues_url}/comments/{comment_id}", token)
    if (comment.get("id") != comment_id or comment.get("body") != body
            or comment.get("issue_url") != outbox_url.removesuffix("/comments")
            or (comment.get("user") or {}).get("login") != "github-actions[bot]"):
        raise RuntimeError(f"Terminal comment {comment_id} failed readback")
    return comment_id


def update_and_read_comment(issues_url, comment, token, body, expected_issue_url):
    """Invalidate a live GitHub comment and verify the persisted replacement body."""
    comment_id = comment.get("id")
    if type(comment_id) is not int or comment_id <= 0:
        raise ValueError("Cannot invalidate a comment without its numeric ID")
    url = f"{issues_url}/comments/{comment_id}"
    call_github_api(url, token, "PATCH", {"body": body})
    updated, _ = call_github_api(url, token)
    if (updated.get("id") != comment_id or updated.get("body") != body
            or updated.get("issue_url") != expected_issue_url
            or (updated.get("user") or {}).get("login") != "github-actions[bot]"):
        raise RuntimeError(f"Comment {comment_id} invalidation failed readback")
    comment.clear()
    comment.update(updated)
    return comment_id


def invalidate_assignment_lock(issues_url, issue_number, comments, wake_comments,
                               task_id, dispatch, packet, token):
    """Revoke the old claim and wake before recording the durable release marker."""
    previous_chair = packet.get("target chair", "")
    source = re.fullmatch(r"#([1-9][0-9]*) \(comment ([1-9][0-9]*)\)",
                          packet.get("source issue", ""))
    if not source or int(source[1]) != issue_number:
        raise RuntimeError(f"{task_id}: dispatch has no verifiable source claim reference")
    claim_id = int(source[2])
    claim = next((row for row in comments if row.get("id") == claim_id), None)
    if claim is None:
        raise RuntimeError(f"{task_id}: previous chair claim {claim_id} is missing")
    claim_body = claim.get("body") or ""
    if not claim_body.startswith(pilot_state.CLAIM_INVALIDATED):
        claim_packets = list(comment_packets([claim], CLAIM_HEADER, bot_only=True))
        if (len(claim_packets) != 1 or claim_packets[0][1].get("task id") != task_id
                or claim_packets[0][1].get("target chair") != previous_chair):
            raise RuntimeError(f"{task_id}: previous chair claim failed identity check")
        invalidated = (
            f"{pilot_state.CLAIM_INVALIDATED}\nTask ID: {task_id}\n"
            f"Dispatch Comment ID: {dispatch['id']}\nPrevious Chair: {previous_chair}\n"
            "Reason: RECEIPT_TTL_EXPIRED\nOriginal Claim:\n" + claim_body
        )
        update_and_read_comment(issues_url, claim, token, invalidated,
                                f"{issues_url}/{issue_number}")
    elif (f"Task ID: {task_id}" not in claim_body
          or f"Dispatch Comment ID: {dispatch['id']}" not in claim_body):
        raise RuntimeError(f"{task_id}: existing claim invalidation belongs to another dispatch")

    task_marker = f"TASK_ID: {task_id}"
    target_marker = re.compile(rf"^TARGET: {re.escape(previous_chair.strip('[]'))}$", re.MULTILINE)
    for wake in wake_comments:
        wake_body = wake.get("body") or ""
        if (wake_body.startswith(TEAMCHAT_WAKE_HEADER) and task_marker in wake_body
                and target_marker.search(wake_body)):
            revoked = (
                f"{pilot_state.TEAMCHAT_WAKE_REVOKED}\nTask ID: {task_id}\n"
                f"Previous Chair: {previous_chair}\nReason: RECEIPT_TTL_EXPIRED\n"
                "Original Wake:\n" + wake_body
            )
            update_and_read_comment(issues_url, wake, token, revoked,
                                    f"{issues_url}/{WAKE_ISSUE}")


def adjudicate_backlog(issues_url, mailbox, comments, dispatches, token, record, outbox_issue=None):
    """Consume separate automated execution and verification receipts.

    A worker reports the source commit and dispatch ID under EXECUTION_HEADER.
    The verifier independently reports that pair, the execution comment ID,
    exit code, artifact SHA-256 values, scope and cost under VERIFICATION_HEADER.
    With enrolled signing keys, both roles sign and the GitHub account transports
    their receipts. Legacy deployments can still use an independent verifier bot.
    """
    raw_signers = os.getenv("ICARUS_DUTY_AGENT_SIGNERS", "")
    agent_signers = load_agent_signers(raw_signers) if raw_signers else None
    verifier_id = os.getenv("ICARUS_DUTY_VERIFIER_USER_ID", "")
    if not agent_signers and not verifier_id:
        return
    if not agent_signers and not re.fullmatch(r"[1-9][0-9]{0,19}", verifier_id):
        raise ValueError("Invalid ICARUS_DUTY_VERIFIER_USER_ID")

    active = {}
    released = pilot_state.released_dispatches(comments)
    for dispatch, packet in sorted(dispatches, key=lambda entry: entry[0]["id"]):
        task_id = packet["task id"]
        match = re.fullmatch(r"BACKLOG-([1-9][0-9]{0,9})", task_id)
        if ((task_id, str(dispatch["id"])) not in released
                and match and int(match[1]) != mailbox and packet.get("target chair") in CHAIRS
                and packet.get("directive") and packet.get("source file")
                and re.fullmatch(r"[0-9a-f]{40}", packet.get("source blob", ""))
                and re.fullmatch(rf"#{match[1]} \(comment [1-9][0-9]{{0,19}}\)",
                                 packet.get("source issue", ""))):
            active[task_id] = dispatch, packet, int(match[1])

    resolved = {
        (packet["task id"], packet.get("dispatch comment id"))
        for _, packet in comment_packets(comments, TERMINAL_CLOSED_HEADER, bot_only=True)
    }
    prepared = {
        (packet["task id"], packet.get("dispatch comment id")): comment
        for comment, packet in comment_packets(comments, TERMINAL_HEADER, bot_only=True)
    }
    outbox_issue = mailbox if outbox_issue is None else outbox_issue
    outbox_url = f"{issues_url}/{outbox_issue}/comments"
    for verification, proof, execution, exit_code, expected, observed, fingerprints in verified_backlog_results(
            comments, verifier_id, agent_signers, outbox_url):
        task_id = proof["task id"]
        if task_id not in active:
            continue
        dispatch, packet, issue = active[task_id]
        dispatch_id = dispatch["id"]
        key = task_id, str(dispatch_id)
        if (key in resolved or proof.get("dispatch comment id") != key[1]
                or int(proof["execution comment id"]) <= dispatch_id
                or execution.get("target chair") != packet["target chair"]):
            continue

        source_url = f"{issues_url}/{issue}"
        current, _ = call_github_api(source_url, token)
        if current.get("number") != issue or "pull_request" in current:
            raise RuntimeError(f"Terminal issue #{issue} failed readback")
        claim_id = int(packet["source issue"].split("comment ")[1][:-1])
        claim, _ = call_github_api(f"{issues_url}/comments/{claim_id}", token)
        claim_body = next(comment_packets([claim], CLAIM_HEADER, bot_only=True), (None, {}))[1]
        if (claim_id >= dispatch_id or claim.get("id") != claim_id or claim.get("issue_url") != source_url
                or (claim.get("body") or "").startswith(pilot_state.CLAIM_INVALIDATED)
                or claim_body.get("task id") != task_id
                or claim_body.get("target chair") != packet["target chair"]):
            continue

        passed = exit_code == 0 and expected == observed
        verdict = "PASS" if passed else "FAIL"
        if current.get("state") != "open" and not (
                passed and key in prepared and current.get("state") == "closed"
                and current.get("state_reason") == "completed"):
            continue
        state = record["task_states"].setdefault(task_id, {})
        detail = {
            "task_id": task_id, "issue_number": issue, "dispatch_comment_id": dispatch_id,
            "verification_comment_id": verification["id"], "git_commit_sha": proof["git commit sha"],
            "exit_code": exit_code, "expected_sha256": expected, "observed_sha256": observed,
            "verdict": verdict,
            **fingerprints,
        }
        marker = (
            f"{TERMINAL_HEADER}\nTask ID: {task_id}\nDispatch Comment ID: {dispatch_id}\n"
            f"Verification Comment ID: {verification['id']}\nVerdict: {verdict}\n"
            f"Git Commit SHA: {proof['git commit sha']}\nExit Code: {exit_code}\n"
            f"Expected SHA256: {expected}\nObserved SHA256: {observed}"
        )
        if fingerprints:
            marker += (f"\nExecutor SHA: {fingerprints['executor_sha']}"
                       f"\nVerifier SHA: {fingerprints['verifier_sha']}")
        if key in prepared:
            prior = prepared[key]
            if prior.get("body") != marker:
                continue
            detail["adjudication_comment_id"] = prior["id"]
        else:
            detail["adjudication_comment_id"] = post_and_read_comment(
                issues_url, outbox_url, token, marker,
            )

        detail["status"] = "ADJUDICATED"
        record["terminal_receipts"].append(detail)
        if passed:
            if current["state"] == "open":
                call_github_api(source_url, token, "PATCH", {"state": "closed", "state_reason": "completed"})
            closed, _ = call_github_api(source_url, token)
            if (closed.get("number") != issue or closed.get("state") != "closed"
                    or closed.get("state_reason") != "completed"):
                raise RuntimeError(f"Terminal closure for issue #{issue} failed readback")
            detail["closure_comment_id"] = post_and_read_comment(
                issues_url, outbox_url, token,
                f"{TERMINAL_CLOSED_HEADER}\nTask ID: {task_id}\nDispatch Comment ID: {dispatch_id}\n"
                f"Adjudication Comment ID: {detail['adjudication_comment_id']}\nSource Issue: #{issue}",
            )
            state["status"] = "CLOSED"
        elif "reissue of" in packet:
            state.update(status="BLOCKED", terminal_blocker="REPAIR_LEASH_EXHAUSTED")
        elif not reissue_source_matches(packet, current):
            state.update(status="BLOCKED", terminal_blocker="DISPATCH_SOURCE_CHANGED")
        else:
            failure = f"process exited {exit_code}" if exit_code else "artifact digest mismatch"
            # Keep the original scope, source and chair. Only the failed
            # acceptance condition is tightened and the remaining leash is zero.
            first, separator, remainder = dispatch["body"].partition("\nBudget: ")
            reissue = (
                f"{first}\n    Repair constraint: Prior {failure}. Require exit code 0 and "
                f"independently verify expected artifact digest {expected}."
                f"{separator}{remainder.replace('Repair Leash: 1 attempt', 'Repair Leash: 0 attempts', 1)}"
                f"\nReissue Of: {dispatch_id}\nAdjudication Comment ID: {detail['adjudication_comment_id']}"
            )
            reissue_id = post_and_read_comment(issues_url, outbox_url, token, reissue)
            detail["reissue_comment_id"] = reissue_id
            state.update(status="WAITING_FOR_RECEIPT", dispatch_comment_id=reissue_id)
            record["dispatch_receipts"].append({
                "task_id": task_id, "issue_number": issue, "source_comment_id": claim_id,
                "delegated_to": packet["target chair"], "dispatch_comment_id": reissue_id,
            })
        resolved.add(key)
        detail["status"] = state["status"]
        if "terminal_blocker" in state:
            detail["blocker"] = state["terminal_blocker"]


ISSUE_ANCHOR = re.compile(r"ISSUE#([1-9][0-9]{0,9})")


def issue_anchor(issue):
    """Pin a backlog issue with no declared source file to its exact issue body."""
    body = (issue.get("body") or "").encode("utf-8")
    return f"ISSUE#{issue['number']}", hashlib.sha1(b"blob %d\0" % len(body) + body).hexdigest()


def reissue_source_matches(packet, current=None):
    task_id = packet["task id"]
    anchor = ISSUE_ANCHOR.fullmatch(packet["source file"])
    if anchor:
        return (current is not None and current.get("number") == int(anchor[1])
                and issue_anchor(current) == (packet["source file"], packet["source blob"]))
    task = task_id, packet["target chair"], packet["directive"], [packet["source file"]]
    states = {}
    return (preflight_source(task, {"task_states": states})
            and states[task_id]["source_blob"] == packet["source blob"])


def parse_task(fields):
    id_line, _, remainder = fields.lstrip().partition("\n")
    chair_line, _, scope_field = remainder.lstrip().partition("\n")
    id_label, task_id = parse_field(id_line)
    chair_label, chair = parse_field(chair_line)
    scope_line, _, remaining = scope_field.partition("\n")
    scope_label, scope = parse_field(scope_line)
    scope_lines = [scope]
    source_files = []
    for line in remaining.splitlines():
        label, value = parse_field(line)
        if label == "source file":
            source_files.append(value)
        else:
            scope_lines.append(line)
    scope = "\n".join(scope_lines).strip()
    if (
        id_label == "task id"
        and len(task_id.split()) == 1
        and chair_label == "target chair"
        and chair in CHAIRS
        and scope_label in {"scope", "scope instruction", "directive"}
        and scope
    ):
        return task_id, chair, scope, source_files
    return None


def preflight_source(task, record):
    task_id, chair, scope, source_files = task
    state = {"target_chair": chair}
    record["task_states"][task_id] = state
    if (not source_files and task_id.startswith("CANARY-INTAKE-")
            and chair == "[WORK]" and scope == ECHO_DIRECTIVE):
        state.update(status="PREFLIGHT_VERIFIED", source_preflight="ECHO_CANARY")
        return True

    error = "SOURCE_FILE_REQUIRED"
    if len(source_files) == 1 and source_files[0]:
        source = source_files[0]
        state["source_file"] = source
        if "\\" in source or "\0" in source or any(
                part in {"", ".", ".."} for part in source.split("/")):
            error = "INVALID_SOURCE_PATH"
        else:
            # Inspect the exact path in the trusted checkout. The mode check
            # excludes directories, symlinks and submodules.
            try:
                result = subprocess.run(
                    ["git", "--literal-pathspecs", "ls-tree", "-z", "--full-tree",
                     "HEAD", "--", source],
                    cwd=REPO_ROOT, capture_output=True, timeout=5, check=True,
                )
            except (OSError, subprocess.SubprocessError, ValueError):
                error = "SOURCE_CHECK_UNAVAILABLE"
            else:
                metadata, _, name = result.stdout.partition(b"\t")
                fields = metadata.split()
                if (len(fields) == 3 and fields[0] in {b"100644", b"100755"}
                        and fields[1] == b"blob" and name == os.fsencode(source) + b"\0"):
                    state.update(status="PREFLIGHT_VERIFIED", source_preflight="VERIFIED",
                                 source_blob=fields[2].decode("ascii"))
                    return True
                error = "SOURCE_FILE_NOT_TRACKED"
    elif len(source_files) > 1:
        error = "AMBIGUOUS_SOURCE_FILE"
    state.update(status="PREFLIGHT_BLOCKED", source_preflight=error)
    return False


def inspect_directives(issue, comments, record):
    number = issue["number"]
    sources = [(None, issue), *((comment["id"], comment) for comment in comments)]
    pending = []
    for comment_id, source in sources:
        title = source.get("title") or ""
        body = source.get("body") or ""
        header, _, fields = body.partition("\n")
        if comment_id is not None and header.strip() == DISPATCH_HEADER:
            continue
        markers = {tag.upper() for tag in MONITOR_ONLY_MARKER.findall(f"{title}\n{body}")}
        if header.strip() == TASK_HEADER:
            markers.add(TASK_HEADER)
        elif title.strip() == TASK_HEADER:
            markers.add(TASK_HEADER)
            fields = body
        if source.get("author_association") not in TRUSTED_ASSOCIATIONS:
            record["authorization_rejections"] += len(markers)
            continue
        origin = {"issue_number": number, "source_comment_id": comment_id}
        if TASK_HEADER in markers:
            markers.remove(TASK_HEADER)
            task = parse_task(fields)
            if task:
                record["eligible_directives_detected"] += 1
                pending.append((origin, task))
        for marker in sorted(markers):
            record["eligible_directives_detected"] += 1
            record["monitor_only_events"].append({**origin, "marker": marker})
    return pending


def dispatch_task(outbox_url, token, origin, task, mailbox, record, mailbox_full=False, reassigned_from=None):
    task_id, chair, scope, _ = task
    state = record["task_states"][task_id]
    issue_number = origin["issue_number"]
    if issue_number == mailbox and mailbox_full:
        raise RuntimeError(
            f"Canonical room #{mailbox} has reached GitHub's 2,500-comment cap; "
            "new actionable tasks must use their own issue thread."
        )
    scope = scope.replace("\n", "\n    ")
    body = (
        f"{DISPATCH_HEADER}\nTask ID: {task_id}\nTarget Chair: {chair}\n"
        f"Directive: {scope}\nBudget: €0.00 | Repair Leash: 1 attempt"
    )
    if "source_blob" in state:
        body += f"\nSource File: {state['source_file']}\nSource Blob: {state['source_blob']}"
    if reassigned_from:
        body += (f"\nReissue Of: {reassigned_from['dispatch_comment_id']}"
                 f"\nPrevious Chair: {reassigned_from['chair']}"
                 "\nPrevious Chair Status: NON_RESPONSIVE\nAssignment Lock: RELEASED")
    if issue_number != mailbox:
        body += f"\nSource Issue: #{issue_number}"
        if origin["source_comment_id"] is not None:
            body += f" (comment {origin['source_comment_id']})"
    parsed = urllib.parse.urlsplit(outbox_url)
    repo_path = parsed.path.split("/repos/", 1)[1].split("/issues/", 1)[0]
    api_root = parsed._replace(path=parsed.path.rsplit("/issues/", 1)[0]).geturl()
    dispatch_url = f"{api_root}/issues/{issue_number}/comments" if issue_number != mailbox else outbox_url
    if issue_number != mailbox:
        body += f"\nReceipt Outbox: https://github.com/{repo_path}/issues/{issue_number}"
    comment_id = post_and_read_comment(f"{api_root}/issues", dispatch_url, token, body)
    state.update(status="WAITING_FOR_RECEIPT", dispatch_comment_id=comment_id)
    dispatch_receipt = {
        **origin, "task_id": task_id, "delegated_to": chair, "dispatch_comment_id": comment_id,
    }
    if dispatch_url != outbox_url:
        state["outbox_issue_number"] = issue_number
        dispatch_receipt["outbox_issue_number"] = issue_number
    record["dispatch_receipts"].append(dispatch_receipt)


def run_pilot_if_approved(task_id, number, seat, policy, policy_digest, issues_url, wake_url, token, record):
    spec = policy["approved_pilots"].get(task_id)
    if not spec or policy["verifier_user_id"] is None:
        return
    approvals = fetch_pages(f"{issues_url}/141/comments", token)
    now = datetime.datetime.now(datetime.timezone.utc)
    states, _ = pilot_state.availability(fetch_pages(wake_url, token), policy["seat_reporters"], now)
    if (any(value != "unavailable" for value in states.values())
            or not pilot_state.owner_approved(approvals, task_id, policy_digest, now)):
        return
    reservation = pilot_state.reserve_attempt(task_id, wake_url, token, fetch_pages, post_comment)
    if reservation is None:
        return
    record["pilot_attempt"] = {"task_id": task_id, "issue_number": number,
                               "reservation_comment_id": reservation,
                               "verifier_user_id": policy["verifier_user_id"],
                               "source_commit": os.environ["GITHUB_SHA"]}
    approvals = fetch_pages(f"{issues_url}/141/comments", token)
    current_reports = fetch_pages(wake_url, token)
    now = datetime.datetime.now(datetime.timezone.utc)
    states, expiries = pilot_state.availability(current_reports, policy["seat_reporters"], now)
    if (any(value != "unavailable" for value in states.values())
            or not pilot_state.owner_approved(approvals, task_id, policy_digest, now)):
        record["pilot_attempt"]["blocked_before_execution"] = "Availability or owner approval changed after reservation"
        return
    record["pilot_attempt"].update(pilot_state.execute_readback(task_id, seat, states, min(expiries.values()), spec))
    record["loop_state"] = "WAITING_FOR_INDEPENDENT_VERIFIER"


def refresh_codex_availability(repo, wake_url, token, actor, run_id, record):
    if (wake := record.get("codex_wake")) is not None:
        return wake["availability"]
    requested_at = datetime.datetime.now(datetime.timezone.utc)
    wake_id = post_and_read_comment(f"https://api.github.com/repos/{repo}/issues", wake_url, token, f"{CODEX_WAKE_HEADER}\nPulse Run ID: {run_id}")
    wake = {"request_comment_id": wake_id, "availability": "unknown"}
    record["codex_wake"] = wake
    relay_url = f"https://api.github.com/repos/{repo}/actions/workflows/icarus-codex-wake.yml/dispatches"
    try:
        call_github_api(relay_url, token, "POST", {
            "ref": "main",
            "inputs": {"pulse_run_id": run_id, "request_comment_id": str(wake_id)},
        })
    except RuntimeError as error:
        wake["dispatch_error"] = str(error)
        return wake["availability"]
    since = requested_at.strftime("%Y-%m-%dT%H:%M:%SZ")
    query = urllib.parse.urlencode({"since": since})
    deadline = time.monotonic() + CODEX_WAKE_WAIT_SECONDS
    while time.monotonic() < deadline:
        replies = [
            row for row in fetch_pages(f"{wake_url}?{query}", token)
            if row["id"] > wake_id and pilot_state.actor_id(row) == actor
            and pilot_state.fields(row, pilot_state.SEAT_REPORT).get("Seat") == "CODEX"
        ]
        states, _ = pilot_state.availability(
            replies, {"CODEX": actor}, datetime.datetime.now(datetime.timezone.utc),
        )
        if states["CODEX"] != "unknown":
            wake.update(availability=states["CODEX"], response_comment_id=max(row["id"] for row in replies))
            break
        time.sleep(max(0, min(10, deadline - time.monotonic())))
    return wake["availability"]


def ensure_task_wake(repo, issue_number, packet, wake_url, wake_comments, issues_url, token):
    task_id = packet["task id"]
    marker = f"TASK_ID: {task_id}"
    target = str(packet.get("target chair", "")).strip("[]")
    for comment in wake_comments:
        body = comment.get("body") or ""
        if (body.startswith(TEAMCHAT_WAKE_HEADER) and marker in body
                and re.search(rf"^TARGET: {re.escape(target)}$", body, re.MULTILINE)):
            return comment["id"]
    title = " ".join(str(packet.get("directive", task_id)).split())[:120]
    url = f"https://github.com/{repo}/issues/{issue_number}"
    body = (
        f"{TEAMCHAT_WAKE_HEADER} NEW_TASK #{issue_number}\nTARGET: {target}\n"
        f"TITLE: {task_id} — {title}\nURL: {url}\n{marker}\nRECEIPT_OUTBOX: #{issue_number}"
    )
    comment_id = post_and_read_comment(issues_url, wake_url, token, body)
    wake_comments.append({"id": comment_id, "body": body})
    return comment_id


def migrate_legacy_backlog_dispatches(repo, issues_url, mailbox, legacy_dispatches,
                                      outbox_comments, issue_comments_by_number, token, record):
    """Move stale, unreceipted mailbox dispatches to their source issue threads."""
    legacy_receipt_ids = {}
    for header in (EXECUTION_HEADER, VERIFICATION_HEADER, TERMINAL_HEADER):
        for receipt, packet in comment_packets(outbox_comments, header):
            legacy_receipt_ids.setdefault(packet["task id"], []).append(receipt["id"])
    completed_task_ids = {
        packet["task id"]
        for header in (ADJUDICATION_HEADER, TERMINAL_CLOSED_HEADER)
        for _, packet in comment_packets(outbox_comments, header, bot_only=True)
    }
    migrated = set()
    for dispatch, packet in sorted(legacy_dispatches, key=lambda entry: entry[0]["id"]):
        task_id = packet["task id"]
        match = re.fullmatch(r"BACKLOG-([1-9][0-9]{0,9})", task_id)
        if not match or task_id in completed_task_ids:
            continue
        issue_number = int(match[1])
        if issue_number in {mailbox, WAKE_ISSUE} or issue_number not in issue_comments_by_number:
            continue
        source = re.fullmatch(rf"#{issue_number} \(comment ([1-9][0-9]{{0,19}})\)",
                               packet.get("source issue", ""))
        if not source:
            continue
        comments = issue_comments_by_number[issue_number]
        local_dispatches = list(comment_packets(comments, DISPATCH_HEADER, bot_only=True))
        if any(existing["task id"] == task_id for _, existing in local_dispatches):
            continue
        if any(existing["task id"] == task_id for header in (EXECUTION_HEADER, VERIFICATION_HEADER)
               for _, existing in comment_packets(comments, header)):
            continue
        claim_id = int(source[1])
        claim = next((row for row, fields in comment_packets(comments, CLAIM_HEADER, bot_only=True)
                      if row["id"] == claim_id and fields.get("task id") == task_id
                      and fields.get("target chair") == packet.get("target chair")), None)
        if claim is None:
            continue
        source_file = packet.get("source file", "")
        source_blob = packet.get("source blob", "")
        if bool(source_file) != bool(source_blob):
            source_status = "DISPATCH_SOURCE_INCOMPLETE"
            source_matches = False
        elif source_file:
            anchor = ISSUE_ANCHOR.fullmatch(source_file)
            if anchor:
                current_source, _ = call_github_api(f"{issues_url}/{issue_number}", token)
                source_matches = issue_anchor(current_source) == (source_file, source_blob)
                source_status = "VERIFIED" if source_matches else "DISPATCH_SOURCE_CHANGED"
            else:
                source_record = {"task_states": {}}
                source_task = (task_id, packet.get("target chair"), packet.get("directive"), [source_file])
                source_matches = (preflight_source(source_task, source_record)
                                  and source_record["task_states"][task_id].get("source_blob") == source_blob)
                source_status = ("VERIFIED" if source_matches else
                                 source_record["task_states"].get(task_id, {}).get("source_preflight", "DISPATCH_SOURCE_CHANGED"))
        else:
            current_source, _ = call_github_api(f"{issues_url}/{issue_number}", token)
            source_file, source_blob = issue_anchor(current_source)
            source_status = "ISSUE_BODY_PINNED"
            source_matches = True
        if not source_matches:
            record["legacy_dispatch_migrations_blocked"].append({
                "task_id": task_id, "source_issue_number": issue_number,
                "legacy_dispatch_comment_id": dispatch["id"], "blocker": source_status,
            })
            record["task_states"].setdefault(task_id, {}).update(
                status="BLOCKED", terminal_blocker=source_status, source_preflight=source_status,
            )
            continue
        local_url = f"{issues_url}/{issue_number}/comments"
        body = (dispatch.get("body") or "").rstrip() + (
            f"\nReceipt Outbox: https://github.com/{repo}/issues/{issue_number}"
            f"\nSupersedes: #{mailbox} comment {dispatch['id']}"
        )
        if not packet.get("source file") and not packet.get("source blob"):
            body += f"\nSource File: {source_file}\nSource Blob: {source_blob}"
        if task_id in legacy_receipt_ids:
            receipt_ids = ", ".join(str(value) for value in sorted(legacy_receipt_ids[task_id]))
            body += (
                f"\nLegacy Receipts on #{mailbox}: {receipt_ids}"
                "\nReceipt Rebind Required: true"
                "\nReissue required signed receipts against this task-local dispatch; "
                "do not repeat work already completed and evidenced by the legacy receipts."
            )
        local_id = post_and_read_comment(issues_url, local_url, token, body)
        migrated.add(task_id)
        record["legacy_dispatch_migrations"].append({
            "task_id": task_id, "source_issue_number": issue_number,
            "legacy_dispatch_comment_id": dispatch["id"], "local_dispatch_comment_id": local_id,
            "outbox_issue_number": issue_number,
        })
        record["dispatch_receipts"].append({
            "task_id": task_id, "issue_number": issue_number, "source_comment_id": claim_id,
            "delegated_to": packet["target chair"], "dispatch_comment_id": local_id,
            "outbox_issue_number": issue_number, "supersedes_dispatch_comment_id": dispatch["id"],
        })
        record["task_states"].setdefault(task_id, {}).update(
            status="WAITING_FOR_RECEIPT", dispatch_comment_id=local_id,
            target_chair=packet.get("target chair"), outbox_issue_number=issue_number,
            legacy_dispatch_comment_id=dispatch["id"], source_file=source_file,
            source_blob=source_blob, source_preflight=source_status,
        )
    return migrated



RECEIPT_TTL_HOURS = 6


def receipt_ttl():
    """Read the per-task WAITING_FOR_RECEIPT expiry threshold."""
    raw = os.getenv("ICARUS_DUTY_RECEIPT_TTL_HOURS", str(RECEIPT_TTL_HOURS))
    try:
        hours = float(raw)
    except (TypeError, ValueError) as error:
        raise ValueError("ICARUS_DUTY_RECEIPT_TTL_HOURS must be a positive number") from error
    if not 0 < hours <= 720:
        raise ValueError("ICARUS_DUTY_RECEIPT_TTL_HOURS must be > 0 and <= 720")
    return datetime.timedelta(hours=hours)


def reissue_timed_out_tasks(repo, issues_url, outbox_url, mailbox, issue_number,
                              comments, dispatches, token, record, wake_url,
                              wake_comments, reporters, benched_seats, now=None):
    """Expire an unreceipted chair assignment and issue a fresh task packet to another chair."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    ttl = receipt_ttl()
    latest = {}
    for dispatch, packet in sorted(dispatches, key=lambda item: item[0]["id"]):
        task_id = packet.get("task id", "")
        if (task_id and not task_id.startswith("CANARY-INTAKE-")
                and packet.get("target chair") in CHAIRS
                and packet.get("source file") and packet.get("source blob")):
            latest[task_id] = (dispatch, packet)

    released = pilot_state.released_dispatches(comments)
    for task_id, (dispatch, packet) in latest.items():
        state = record["task_states"].get(task_id, {})
        dispatch_released = (task_id, str(dispatch["id"])) in released
        if (state.get("status") not in {"WAITING_FOR_RECEIPT", "READY_FOR_REISSUE"}
                or state.get("dispatch_comment_id") != dispatch["id"]):
            # Receipt adjudication may have just emitted a newer retry dispatch.
            continue
        if not dispatch_released:
            created_at = dispatch.get("created_at")
            if not created_at:
                continue
            dispatched_at = _utc(created_at)
            if now - dispatched_at < ttl:
                continue

            activity = [
                row for row in comments
                if row.get("id", 0) > dispatch["id"]
                and (row.get("user") or {}).get("login") != "github-actions[bot]"
                and WORKER_ACTIVITY.search(row.get("body") or "")
                and row.get("created_at")
            ]
            if activity:
                latest_activity = max(_utc(row["created_at"]) for row in activity)
                if now - latest_activity < ttl:
                    record.setdefault("overdue_active_tasks", []).append({
                        "task_id": task_id, "dispatch_comment_id": dispatch["id"],
                        "last_worker_activity": latest_activity.isoformat(),
                    })
                    continue

        current, _ = call_github_api(f"{issues_url}/{issue_number}", token)
        if current.get("state") != "open" or not reissue_source_matches(packet, current):
            record.setdefault("timeout_reissue_blocked", []).append({
                "task_id": task_id, "dispatch_comment_id": dispatch["id"],
                "blocker": "SOURCE_CHANGED_OR_ISSUE_NOT_OPEN",
            })
            continue

        previous_chair = packet.get("target chair", "")
        used_chairs = {
            prior.get("target chair", "")
            for _, prior in dispatches if prior.get("task id") == task_id
        }
        states, _ = pilot_state.availability(wake_comments, reporters, now)
        eligible = lambda chair: (
            chair not in used_chairs
            and chair.strip("[]").upper() not in benched_seats
            and states.get(chair.strip("[]"), "unknown") != "unavailable"
        )
        # Prefer a positively available live seat; scheduled pickup is the fallback.
        next_chair = next((
            chair for chair in CHAIR_FALLBACK_ORDER
            if eligible(chair) and states.get(chair.strip("[]")) == "available"
        ), None)
        if next_chair is None:
            next_chair = next((chair for chair in SCHEDULED_PICKUP_CHAIRS if eligible(chair)), None)

        invalidate_assignment_lock(
            issues_url, issue_number, comments, wake_comments, task_id, dispatch, packet, token,
        )
        release_marker = (
            f"{pilot_state.ASSIGNMENT_RELEASED}\nTask ID: {task_id}\n"
            f"Previous Chair: {previous_chair}\nDispatch Comment ID: {dispatch['id']}\n"
            "Previous Chair Status: NON_RESPONSIVE\nReason: RECEIPT_TTL_EXPIRED"
        )
        release_comment = next((
            row for row in comments
            if (row.get("body") or "").startswith("[ICARUS ASSIGNMENT RELEASED]")
            and f"Dispatch Comment ID: {dispatch['id']}" in (row.get("body") or "")
        ), None)
        if release_comment is None:
            release_id = post_and_read_comment(
                issues_url, f"{issues_url}/{issue_number}/comments", token, release_marker,
            )
            comments.append({"id": release_id, "body": release_marker,
                             "user": {"id": pilot_state.PULSE_ACTOR_ID, "login": "github-actions[bot]"}})
        else:
            release_id = release_comment["id"]

        nonresponsive = {
            "task_id": task_id, "issue_number": issue_number,
            "chair": previous_chair, "status": "NON_RESPONSIVE",
            "dispatch_comment_id": dispatch["id"],
            "timeout_hours": ttl.total_seconds() / 3600,
            "assignment_release_comment_id": release_id,
        }
        record.setdefault("non_responsive_chairs", []).append(nonresponsive)
        record.setdefault("assignment_releases", []).append({
            "task_id": task_id, "issue_number": issue_number,
            "previous_chair": previous_chair, "dispatch_comment_id": dispatch["id"],
            "release_comment_id": release_id,
        })

        if next_chair is None:
            state.update(status="READY_FOR_REISSUE", assignment_released=True)
            record.setdefault("timeout_reissue_blocked", []).append({
                "task_id": task_id, "dispatch_comment_id": dispatch["id"],
                "blocker": "NO_ELIGIBLE_ALTERNATE_CHAIR",
            })
            continue

        claim_body = (
            f"{CLAIM_HEADER}\nTask ID: {task_id}\nTarget Chair: {next_chair}\n"
            f"Reassigned From: {previous_chair}\nPrevious Dispatch Comment ID: {dispatch['id']}\n"
            "Budget: €0.00 | Repair Leash: 1 attempt"
        )
        claim_id = post_and_read_comment(
            issues_url, f"{issues_url}/{issue_number}/comments", token, claim_body,
        )
        state.update(status="CLAIMED", target_chair=next_chair,
                     previous_chair=previous_chair, previous_dispatch_comment_id=dispatch["id"],
                     assignment_released=True, assignment_release_comment_id=release_id)
        task = (task_id, next_chair, packet.get("directive", ""), [packet.get("source file", "")])
        dispatch_task(
            outbox_url, token, {"issue_number": issue_number, "source_comment_id": claim_id},
            task, mailbox, record,
            reassigned_from={"dispatch_comment_id": dispatch["id"], "chair": previous_chair},
        )
        new_packet = {"task id": task_id, "target chair": next_chair,
                      "directive": packet.get("directive", "")}
        state["wake_comment_id"] = ensure_task_wake(
            repo, issue_number, new_packet, wake_url, wake_comments, issues_url, token,
        )
        record.setdefault("timeout_reissues", []).append({
            "task_id": task_id, "issue_number": issue_number,
            "previous_chair": previous_chair, "new_chair": next_chair,
            "previous_dispatch_comment_id": dispatch["id"],
            "new_dispatch_comment_id": state["dispatch_comment_id"],
            "claim_comment_id": claim_id, "wake_comment_id": state["wake_comment_id"],
        })


def monitor_issues(repo, mailbox, token, record):
    issues_url = f"https://api.github.com/repos/{repo}/issues"
    outbox_url = f"{issues_url}/{mailbox}/comments"
    # Issue #6 remains the canonical room; PR #8 is the existing wake/availability relay.
    # Task dispatches and signed receipts use each task's own issue thread.
    wake_url = f"{issues_url}/{WAKE_ISSUE}/comments"
    issues = fetch_pages(f"{issues_url}?state=open&sort=created&direction=asc", token)
    open_issues = {issue["number"]: issue for issue in issues if "pull_request" not in issue}
    outbox_comments = fetch_pages(outbox_url, token)
    wake_comments = fetch_pages(wake_url, token)
    mailbox_full = len(outbox_comments) >= 2500
    record["wake_issue_number"] = WAKE_ISSUE
    record["canonical_mailbox_comments"] = len(outbox_comments)
    policy, policy_digest = pilot_state.load_policy()
    reporters = policy["seat_reporters"]
    benched_seats = load_benched_seats()
    dispatch_packets = [packet for _, packet in comment_packets(outbox_comments, DISPATCH_HEADER)]
    bot_dispatches = list(comment_packets(outbox_comments, DISPATCH_HEADER, bot_only=True))
    dispatched = {packet["task id"] for packet in dispatch_packets}
    for wake_comment in wake_comments:
        wake_body = wake_comment.get("body") or ""
        if wake_body.startswith(TEAMCHAT_WAKE_HEADER):
            task_marker = re.search(r"^TASK_ID: ([^\r\n]+)$", wake_body, re.MULTILINE)
            if task_marker:
                dispatched.add(task_marker[1].strip())
    dispatched_sources = {
        int(source[1]) for packet in dispatch_packets
        if (source := re.match(r"^#(\d+)(?:\s|$)", packet.get("source issue", "")))
    }
    pending = []
    candidates = []
    issue_comments_by_number = {mailbox: outbox_comments}
    scheduled = os.environ.get("GITHUB_EVENT_NAME") == "schedule"
    target_issue_raw = os.environ.get("ICARUS_TASK_ISSUE", "").strip()
    target_issue = int(target_issue_raw) if target_issue_raw.isdecimal() else None
    backlog_scan = scheduled or (
        os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch" and target_issue is not None
    )
    owner_comments = fetch_pages(f"{issues_url}/99/comments", token)
    owner_comments_by_id = {int(row["id"]): row for row in owner_comments}
    live_schedule = (pilot_state.on_live_schedule(repo)
                     or os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch")
    task_states = record["task_states"]
    for dispatch, packet in sorted(bot_dispatches, key=lambda entry: entry[0]["id"]):
        task_id = packet["task id"]
        backlog = re.fullmatch(r"BACKLOG-(\d+)", task_id)
        if backlog and int(backlog[1]) not in open_issues:
            continue
        state = task_states[task_id] = {
            "status": "WAITING_FOR_RECEIPT", "dispatch_comment_id": dispatch["id"],
            "target_chair": packet.get("target chair"),
        }
        if packet.get("source file") and packet.get("source blob"):
            state.update(source_preflight="VERIFIED", source_file=packet["source file"],
                         source_blob=packet["source blob"])
    for adjudication, packet in comment_packets(outbox_comments, ADJUDICATION_HEADER, bot_only=True):
        if packet["task id"] in task_states:
            task_states[packet["task id"]].update(
                status="ADJUDICATED", adjudication_comment_id=adjudication["id"],
            )

    # Finish discovery and read all prior receipts before making any dispatch writes.
    for number, issue in sorted(open_issues.items()):
        if target_issue is not None and number != target_issue:
            continue
        if number == mailbox:
            comments = outbox_comments
        elif issue.get("comments") == 0:
            comments = []
        else:
            comments = fetch_pages(f"{issues_url}/{number}/comments", token)
        issue_comments_by_number[number] = comments
        dispatched.update(packet["task id"] for _, packet in comment_packets(comments, DISPATCH_HEADER))
        pending.extend(inspect_directives(issue, sorted(comments, key=lambda c: c["id"]), record))
        record["issue_numbers_inspected"].append(number)
        if (backlog_scan and number not in {mailbox, WAKE_ISSUE}
                and (target_issue is None or number == target_issue)
                and (candidate := backlog_candidate(
                    issue, owner_originated_bot_task(issue, owner_comments_by_id)))):
            task_id = f"BACKLOG-{number}"
            if task_id not in dispatched and number not in dispatched_sources:
                claim = next((comment for comment, packet in comment_packets(comments, CLAIM_HEADER, bot_only=True)
                              if packet["task id"] == task_id
                              and (packet.get("target chair") == candidate[2] or candidate[2] == "[ANY]")), None)
                candidates.append((claim is None, candidate, claim))

    # Explicit operator work overrides automatic selection. Dispatch the named seat
    # directly; only an explicit bench restriction can hold a route.
    considered = set(dispatched)
    for origin, task in pending:
        task_id = task[0]
        if task_id in considered:
            record["duplicate_directives_ignored"] += 1
            continue
        considered.add(task_id)
        if not preflight_source(task, record):
            continue
        chair = task[1]
        selected_chair = direct_dispatch_chair(chair, benched_seats)
        if selected_chair is None:
            seat = chair.strip("[]")
            record["held_specialist_routes"].append({
                "task_id": task_id, "target_chair": chair,
                "reason": f"{seat} is benched in current-state.md",
            })
            continue
        if selected_chair != chair:
            record.setdefault("chair_fallbacks", []).append(
                {"task_id": task_id, "requested_chair": chair, "selected_chair": selected_chair}
            )
            task = (task[0], selected_chair, task[2], task[3])
        dispatch_task(outbox_url, token, origin, task, mailbox, record, mailbox_full=mailbox_full)
        record["loop_state"] = "DISPATCHED"
    # All task-specific dispatches and receipts live on their source issue thread.
    migrated_task_ids = migrate_legacy_backlog_dispatches(
        repo, issues_url, mailbox, bot_dispatches, outbox_comments,
        issue_comments_by_number, token, record,
    )
    local_issue_numbers = {
        number for number, comments in issue_comments_by_number.items()
        if number not in {mailbox, WAKE_ISSUE} and (
            list(comment_packets(comments, DISPATCH_HEADER, bot_only=True))
            or list(comment_packets(comments, TASK_HEADER))
        )
    }
    local_issue_numbers.update(
        receipt["issue_number"] for receipt in record["dispatch_receipts"]
        if receipt.get("issue_number") not in {mailbox, WAKE_ISSUE}
    )
    # The wake log is the durable index for task threads, including closed issues
    # whose terminal adjudication may need to resume after an ambiguous API response.
    for wake_comment in wake_comments:
        wake_body = wake_comment.get("body") or ""
        if wake_body.startswith(TEAMCHAT_WAKE_HEADER):
            match = re.search(r"NEW_TASK #(\d+)", wake_body)
            if match and int(match[1]) not in {mailbox, WAKE_ISSUE}:
                local_issue_numbers.add(int(match[1]))
    for number in sorted(local_issue_numbers):
        local_url = f"{issues_url}/{number}/comments"
        local_comments = fetch_pages(local_url, token)
        local_dispatches = list(comment_packets(local_comments, DISPATCH_HEADER, bot_only=True))
        finished = {
            packet["task id"]
            for header in (ADJUDICATION_HEADER, TERMINAL_CLOSED_HEADER)
            for _, packet in comment_packets(local_comments, header, bot_only=True)
        }
        released_local = pilot_state.released_dispatches(local_comments)
        for dispatch, packet in local_dispatches:
            task_id = packet["task id"]
            task_state = task_states.setdefault(task_id, {})
            released_dispatch = (task_id, str(dispatch["id"])) in released_local
            task_state.update(
                status=("ADJUDICATED" if task_id in finished else
                        "READY_FOR_REISSUE" if released_dispatch else "WAITING_FOR_RECEIPT"),
                dispatch_comment_id=dispatch["id"], target_chair=packet.get("target chair"),
                outbox_issue_number=number,
            )
            if packet.get("source file") and packet.get("source blob"):
                task_state.update(source_file=packet["source file"], source_blob=packet["source blob"])
                anchor = ISSUE_ANCHOR.fullmatch(packet["source file"])
                if anchor:
                    current_source, _ = call_github_api(f"{issues_url}/{number}", token)
                    task_state["source_preflight"] = (
                        "VERIFIED" if issue_anchor(current_source) == (packet["source file"], packet["source blob"])
                        else "DISPATCH_SOURCE_CHANGED"
                    )
                else:
                    source_record = {"task_states": {}}
                    source_task = (task_id, packet.get("target chair"), packet.get("directive"),
                                   [packet["source file"]])
                    if preflight_source(source_task, source_record):
                        task_state["source_preflight"] = "VERIFIED"
                    else:
                        task_state["source_preflight"] = source_record["task_states"][task_id]["source_preflight"]
            if task_id not in finished:
                task_states[task_id]["wake_comment_id"] = ensure_task_wake(
                    repo, number, packet, wake_url, wake_comments, issues_url, token,
                )
        local_intakes = {
            packet["task id"] for _, packet in comment_packets(local_comments, TASK_HEADER)
            if packet["task id"].startswith("CANARY-INTAKE-")
            and packet.get("target chair") == "[WORK]"
            and packet.get("directive") == ECHO_DIRECTIVE
        }
        if local_intakes:
            record["waiting_canary"].extend(adjudicate_canaries(
                repo, number, local_comments, local_dispatches, local_url, token, record,
            ))
        if any(re.fullmatch(r"BACKLOG-[0-9]+", packet["task id"])
               for _, packet in local_dispatches):
            adjudicate_backlog(
                issues_url, mailbox, local_comments, local_dispatches, token, record,
                outbox_issue=number,
            )
        reissue_timed_out_tasks(
            repo, issues_url, outbox_url, mailbox, number, local_comments,
            local_dispatches, token, record, wake_url, wake_comments,
            reporters, benched_seats,
        )
    # Legacy dispatches remain adjudicable only when they have not been migrated.
    legacy_remaining = [entry for entry in bot_dispatches if entry[1]["task id"] not in migrated_task_ids]
    for receipt in record["adjudication_receipts"]:
        task_states.setdefault(receipt["task_id"], {}).update(
            status="ADJUDICATED", adjudication_comment_id=receipt["adjudication_comment_id"],
        )
    if record["adjudication_receipts"]:
        record["loop_state"] = "ADJUDICATED"

    if not backlog_scan:
        return

    if scheduled:
        record["waiting_canary"].extend(adjudicate_canaries(
            repo, mailbox, outbox_comments, bot_dispatches, outbox_url, token, record,
        ))
        adjudicate_backlog(issues_url, mailbox, outbox_comments, legacy_remaining, token, record)
        record["waiting_backlog"] = [
            {"task_id": task_id, "dispatch_comment_id": state["dispatch_comment_id"]}
            for task_id, state in task_states.items()
            if re.fullmatch(r"BACKLOG-[0-9]+", task_id) and state["status"] == "WAITING_FOR_RECEIPT"
        ]
        if record["adjudication_receipts"]:
            for receipt in record["adjudication_receipts"]:
                task_states[receipt["task_id"]].update(
                    status="ADJUDICATED", adjudication_comment_id=receipt["adjudication_comment_id"],
                )
            record["loop_state"] = "ADJUDICATED"
        if record["terminal_receipts"]:
            record["loop_state"] = "ADJUDICATED"

    # Outstanding receipts are recorded above. Discovery already excludes their dispatched backlog tasks.
    # Resume a previously persisted claim first. The workflow serializes Pulse jobs.
    backlog_dispatched = 0
    for _, candidate, claim in sorted(candidates, key=lambda item: item[1][1]):
        _, number, chair, _ = candidate
        task_id = f"BACKLOG-{number}"
        if task_id in considered:
            continue
        current, _ = call_github_api(f"{issues_url}/{number}", token)
        fresh = backlog_candidate(
            current, owner_originated_bot_task(current, owner_comments_by_id),
        )
        if fresh != candidate:
            continue
        scope = f"{fresh[3]}. Read the canonical scope and evidence gates in https://github.com/{repo}/issues/{number}."
        sources = re.findall(r"^\[SOURCE_FILE\][ \t]*([^\r\n]*)", current.get("body") or "", re.I | re.M)
        if sources:
            task = (task_id, chair, scope, [source.strip() for source in sources])
            if not preflight_source(task, record):
                continue
        else:
            # Pin the issue body itself when no source file was declared.
            anchor, blob = issue_anchor(current)
            task = (task_id, chair, scope, [anchor])
            task_states[task_id] = {
                "target_chair": chair, "status": "PREFLIGHT_VERIFIED",
                "source_preflight": "ISSUE_BODY_PINNED", "source_file": anchor,
                "source_blob": blob,
            }
        if chair == "[ANY]" and claim is not None:
            claimed_packet = next((packet for comment, packet in comment_packets(comments, CLAIM_HEADER, bot_only=True)
                                   if comment["id"] == claim["id"]), {})
            if claimed_packet.get("target chair") in pilot_state.SEATS:
                chair = claimed_packet["target chair"]
        selected_chair = direct_dispatch_chair(chair, benched_seats)
        if selected_chair is None or (claim is not None and selected_chair != chair):
            seat = chair.strip("[]")
            held = {"task_id": task_id, "target_chair": chair,
                    "reason": f"{seat} is benched in current-state.md" if seat.upper() in benched_seats
                    else "no non-benched executor is configured for [ANY]"}
            record["held_specialist_routes"].append(held)
            if not backlog_dispatched:
                record["loop_state"] = "WAITING_FOR_SPECIALIST"
            continue
        if selected_chair != chair:
            record.setdefault("chair_fallbacks", []).append(
                {"task_id": task_id, "requested_chair": chair, "selected_chair": selected_chair}
            )
            chair = selected_chair
            task = (task[0], chair, task[2], task[3])
        task_states[task_id]["target_chair"] = chair
        claim_id = claim["id"] if claim else post_comment(f"{issues_url}/{number}/comments", token, (
            f"{CLAIM_HEADER}\nTask ID: {task_id}\nTarget Chair: {chair}\n"
            "Budget: €0.00 | Repair Leash: 1 attempt"
        ))
        if record["backlog_claim"] is None:
            # The first claim stays the Pulse reasoning anchor (runtime.pulse_reserve).
            record["backlog_claim"] = {"issue_number": number, "claim_comment_id": claim_id}
        task_states[task_id]["status"] = "CLAIMED"
        dispatch_task(outbox_url, token, {"issue_number": number, "source_comment_id": claim_id},
                      task, mailbox, record, mailbox_full=mailbox_full)
        record["loop_state"] = "DISPATCHED"
        backlog_dispatched += 1
        if backlog_dispatched >= MAX_BACKLOG_DISPATCHES_PER_RUN:
            break

def append_status(record):
    try:
        with open(STATUS_PATH, encoding="utf-8") as status_file:
            history = json.load(status_file)
    except FileNotFoundError:
        history = []
    if isinstance(history, dict):
        history = [history]
    history.append(record)

    temp_path = f"{STATUS_PATH}.tmp"
    with open(temp_path, "w", encoding="utf-8") as status_file:
        json.dump(history, status_file, indent=2)
        status_file.write("\n")
    os.replace(temp_path, STATUS_PATH)


def append_ledger(record):
    with open(LEDGER_PATH, "a", encoding="utf-8") as ledger:
        ledger.write(json.dumps(record) + "\n")


# Claim review, ported from icarus/athena-gas/Athena.gs (classifyComment_ 'claim' + claimGates_).
# A team comment that claims PASS is checked against the repo files and commits it names as
# evidence. Deterministic only: a review checks the cited evidence exists, not the work's quality.
CLAIM_PASS = re.compile(r"^[ \t>*-]*(?:\[STATUS\]\s*PASS\b|STATUS\s*:\s*PASS\b|/evidence\s+\S+\s+PASS\b)", re.I | re.M)
CLAIM_REVIEW_HEADER = "[ICARUS CLAIM REVIEW]"
CLAIM_OWN_OUTPUT = re.compile(r"^\s*(# Icarus run|\[ICARUS|\[TEAMCHAT_WAKE\]|\[TASK_INCOMING\])")
CLAIM_REVIEW_WINDOW_HOURS = 6
MAX_CLAIM_REVIEWS_PER_RUN = 5


def claim_evidence_gates(body):
    """Athena claimGates_: repo paths and commit hashes named on EVIDENCE lines, at most six."""
    text = " ".join(
        match.group(1) for match in re.finditer(
            r"^[ \t>*-]*(?:\[EVIDENCE[^\]]*\]|EVIDENCE\s*:|/evidence\s+\S+\s+PASS\s*\|)(.*)$", body or "", re.I | re.M)
    )
    gates = []

    def add(gate):
        if gate not in gates and len(gates) < 6:
            gates.append(gate)

    for match in re.finditer(r"github\.com/the1mburke-blip/Teamchat/blob/[^/\s]+/([^\s#?)'\"]+)", text, re.I):
        add(("file", urllib.parse.unquote(match.group(1))))
    no_urls = re.sub(r"https?://\S+", " ", text)
    for match in re.finditer(
            r"(?:^|[\s('\"])((?:[\w.-]+/)+[\w.-]+\.[A-Za-z0-9]{1,8}|[\w-][\w.-]*\.(?:md|json|js|gs|py|ya?ml|txt|ipynb|html|csv))"
            r"(?=[\s)'\",;:]|\.(?:\s|$)|$)", no_urls):
        add(("file", match.group(1)))
    for value in re.findall(r"\b[0-9a-f]{7,40}\b", no_urls):
        if re.search(r"\d", value) and re.search(r"[a-f]", value):
            add(("commit", value))
    return gates


def check_claim_gate(repo, token, gate):
    kind, value = gate
    if kind == "file":
        path = PurePosixPath(value)
        ok = (not path.is_absolute() and ".." not in path.parts and not value.startswith(".git")
              and (REPO_ROOT / value).is_file())
        return ok, f"file {value}: exists on main={ok}"
    try:
        call_github_api(f"https://api.github.com/repos/{repo}/commits/{value}", token)
        return True, f"commit {value}: exists=True"
    except RuntimeError as error:
        return False, f"commit {value}: exists=False ({str(error)[-40:]})"


def review_claims(repo, token, record, now=None):
    """Post one deterministic review under each new team PASS claim in the review window."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    since = (now - datetime.timedelta(hours=CLAIM_REVIEW_WINDOW_HOURS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    rows, _ = call_github_api(
        f"https://api.github.com/repos/{repo}/issues/comments?since={since}&per_page={PAGE_SIZE}&sort=created&direction=asc", token)
    for row in rows if isinstance(rows, list) else []:
        if len(record["claim_reviews"]) >= MAX_CLAIM_REVIEWS_PER_RUN:
            break
        body = row.get("body") or ""
        if (row.get("author_association") not in TRUSTED_ASSOCIATIONS or "/pull/" in str(row.get("html_url"))
                or CLAIM_OWN_OUTPUT.match(body) or not CLAIM_PASS.search(body)):
            continue
        issue_url = str(row.get("issue_url") or "")
        number = issue_url.rsplit("/", 1)[-1]
        if not number.isdigit():
            continue
        marker = f"Claim comment: {row['id']}"
        comments = fetch_pages(f"{issue_url}/comments", token)
        if any(marker in (c.get("body") or "") and (c.get("body") or "").startswith(CLAIM_REVIEW_HEADER) for c in comments):
            continue
        results = [check_claim_gate(repo, token, gate) for gate in claim_evidence_gates(body)]
        verdict = "PASS" if results and all(ok for ok, _ in results) else "FAIL"
        reason = ("every cited file/commit was found" if verdict == "PASS" else
                  "the claim names no checkable evidence (repo file path or commit hash); a PASS claim without checkable evidence is FAIL"
                  if not results else "cited evidence was not found")
        review_id = post_comment(f"{issue_url}/comments", token, "\n".join([
            f"{CLAIM_REVIEW_HEADER} {verdict}",
            marker,
            f"Claim link: {row.get('html_url')}",
            "Reviewer: Icarus duty runner (deterministic evidence check; the claimant cannot self-PASS)",
            "Checks:", *(f"- {'ok' if ok else 'FAIL'}: {detail}" for ok, detail in results), *([] if results else ["- none"]),
            f"Reason: {reason}",
            "Scope: confirms the cited evidence exists; it does not judge the quality of the work.",
        ]))
        record["claim_reviews"].append({"issue_number": int(number), "claim_comment_id": row["id"],
                                        "verdict": verdict, "review_comment_id": review_id})


# Self-takeover (owner 2026-11-25): Icarus is the team member who picks up work no agent is doing.
SELF_TAKEOVER_AFTER_HOURS = 6
SELF_TAKEOVER_MARKER = "[ICARUS via runtime] TAKEOVER"
WORKER_ACTIVITY = re.compile(r"^[ \t>*-]*(?:\[STATUS\]|STATUS\s*:)\s*(?:CLAIMED|EXECUTING|VERIFYING|PASS|PARTIAL|BLOCKED|FAIL)\b",
                             re.I | re.M)
MAX_SELF_TAKEOVER_CHECKS = 5


def _utc(value):
    return datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def select_self_task(repo, token, record, mailbox, now=None):
    """Pick one backlog task for Icarus to do himself: held this run, or dispatched long ago with no worker activity.

    The assignment stays in place; Icarus adds one attempt of his own per task (marker-checked)."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    issues_url = f"https://api.github.com/repos/{repo}/issues"
    held = [(entry["task_id"], None) for entry in record["held_specialist_routes"]]
    stale = sorted(
        (task_id, state["dispatch_comment_id"]) for task_id, state in record["task_states"].items()
        if state.get("status") == "WAITING_FOR_RECEIPT" and state.get("dispatch_comment_id")
    )
    checked = 0
    for task_id, dispatch_id in held + sorted(stale, key=lambda item: item[1]):
        match = re.fullmatch(r"BACKLOG-([1-9][0-9]{0,9})", str(task_id))
        if not match or int(match[1]) == mailbox:
            continue
        if checked >= MAX_SELF_TAKEOVER_CHECKS:
            break
        checked += 1
        number = int(match[1])
        dispatched_at = None
        if dispatch_id is not None:
            dispatch, _ = call_github_api(f"{issues_url}/comments/{dispatch_id}", token)
            dispatched_at = _utc(dispatch["created_at"])
            if now - dispatched_at < datetime.timedelta(hours=SELF_TAKEOVER_AFTER_HOURS):
                continue
        comments = fetch_pages(f"{issues_url}/{number}/comments", token)
        if any((c.get("body") or "").startswith(SELF_TAKEOVER_MARKER) for c in comments):
            continue
        if any((c.get("user") or {}).get("type") != "Bot" and WORKER_ACTIVITY.search(c.get("body") or "")
               and (dispatched_at is None or _utc(c["created_at"]) > dispatched_at) for c in comments):
            continue
        record["self_task"] = {
            "issue_number": number, "task_id": task_id,
            "reason": "held: no available agent" if dispatch_id is None
            else f"no worker activity {SELF_TAKEOVER_AFTER_HOURS}+ h after dispatch {dispatch_id}",
        }
        return


def main():
    timestamp = datetime.datetime.now(datetime.timezone.utc)
    entry = {
        "timestamp_utc": timestamp.isoformat(),
        "run_id": f"RUN-{timestamp:%Y%m%d-%H%M%SZ}",
    }
    status = {
        "monitoring_result": "SUCCESS",
        "issue_numbers_inspected": [],
        "eligible_directives_detected": 0,
        "duplicate_directives_ignored": 0,
        "authorization_rejections": 0,
        "monitor_only_events": [],
        "dispatch_receipts": [],
        "legacy_dispatch_migrations": [],
        "legacy_dispatch_migrations_blocked": [],
        "adjudication_receipts": [],
        "terminal_receipts": [],
        "waiting_canary": [],
        "waiting_backlog": [],
        "task_states": {},
        "backlog_claim": None,
        "held_specialist_routes": [],
        "chair_fallbacks": [],
        "pilot_attempt": None,
        "loop_state": "IDLE_SELECT",
        "first_processing_error": None,
        "claim_reviews": [],
        "claim_review_error": None,
        "self_task": None,
        "self_task_error": None,
        "non_responsive_chairs": [],
        "assignment_releases": [],
        "timeout_reissues": [],
        "timeout_reissue_blocked": [],
        "overdue_active_tasks": [],
    }
    # GitHub drops and delays many scheduled slots, so every scheduled run,
    # heartbeat included, does intake. Only a run whose trigger cron is unknown
    # skips. Pulse reasoning stays gated to the duty cron in the workflow.
    cadence_skip = (
        os.environ.get("GITHUB_EVENT_NAME") == "schedule"
        and not os.environ.get("ICARUS_PULSE_TRIGGER_SCHEDULE")
    )
    try:
        if cadence_skip:
            status.update(monitoring_result="SKIPPED", loop_state="SKIPPED_CADENCE")
        else:
            token = os.getenv("GITHUB_TOKEN")
            if not token:
                raise RuntimeError("GITHUB_TOKEN is missing or empty")
            repo = os.getenv("GITHUB_REPOSITORY", "the1mburke-blip/Teamchat")
            mailbox = int(os.getenv("ICARUS_ISSUE_NUMBER", "6"))
            monitor_issues(repo, mailbox, token, status)
            if os.environ.get("GITHUB_EVENT_NAME") == "schedule":
                try:
                    review_claims(repo, token, status)
                except Exception as error:  # a review failure never blocks task dispatch
                    status["claim_review_error"] = str(error)
                try:
                    select_self_task(repo, token, status, mailbox)
                except Exception as error:  # selection failure never blocks task dispatch
                    status["self_task_error"] = str(error)
    except Exception as error:
        status.update(monitoring_result="FAILURE", first_processing_error=str(error))

    failed = status["first_processing_error"] is not None
    receipts = status["dispatch_receipts"]
    status["open_issues_inspected"] = len(status["issue_numbers_inspected"])
    status["new_tasks_dispatched"] = len(receipts)
    if failed:
        status["intake_state"] = "ERROR"
    elif cadence_skip:
        status["intake_state"] = "SKIPPED"
    elif receipts:
        status["intake_state"] = "DELEGATED"
    else:
        status["intake_state"] = "IDLE"
        if (not status["adjudication_receipts"] and not status["terminal_receipts"]
                and all(state["status"] in {"ADJUDICATED", "CLOSED"}
                        for state in status["task_states"].values())):
            # This is a receipt for the completed inspection only. Task
            # execution keeps its independent tool and evidence requirements.
            status["idle_receipt"] = {
                "verdict": "PASS", "reason": "NO_TASK_ACTION_REQUIRED",
                "required_task_tool_calls": 0, "exit_code": 0,
            }
    record = {**entry, **status}
    append_ledger(record)
    append_status(record)
    print(json.dumps(record), file=sys.stderr if failed else sys.stdout)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
