"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const Chat = require("./chat-protocol.js");

const OWNER_ID = 324897963;
const REPO = "the1mburke-blip/Teamchat";
const ISSUE = 99;

function comment(id, body, userId = OWNER_ID, created = "2026-12-04T10:00:00Z") {
  return {
    id,
    body,
    user: { id: userId, login: userId === OWNER_ID ? "the1mburke-blip" : "someone-else" },
    created_at: created,
    html_url: "https://github.com/" + REPO + "/issues/" + ISSUE + "#issuecomment-" + id
  };
}

test("owner commands are sorted chronologically and non-owner comments are excluded", () => {
  const rows = [
    comment(12, "ICARUS_RUN second", OWNER_ID, "2026-12-04T10:02:00Z"),
    comment(13, "ICARUS_RUN spoof", 123),
    comment(11, "ICARUS_RUN first", OWNER_ID, "2026-12-04T10:01:00Z"),
    comment(14, "# Icarus run receipt v1")
  ];
  assert.deepEqual(Chat.ownerCommands(rows, OWNER_ID).map((x) => x.id), [11, 12]);
});

test("GAS receipt comments correlate to the exact source command", () => {
  const receipt = [
    "# Icarus run receipt v1",
    "Command: " + REPO.toLowerCase() + "/" + ISSUE + "/7353941193",
    "Attempt: run-123",
    "Receipt key: key-123",
    "Digest: sha256:abc",
    "Outcome: EXECUTION_FAIL",
    "",
    "# Icarus run 2026-12-04T10:00:00Z"
  ].join("\n");
  const rows = [
    comment(20, receipt),
    comment(21, receipt.replace("/7353941193", "/7353941194")),
    comment(22, receipt, 123)
  ];
  const index = Chat.receiptCommentIndex(rows, OWNER_ID, REPO, ISSUE);
  assert.deepEqual(index.get("7353941193").map((x) => x.id), [20]);
  assert.deepEqual(index.get("7353941194").map((x) => x.id), [21]);
  assert.equal(index.has("7353941195"), false);
});


test("processing status comments correlate to the exact command and exclude unrelated authors", () => {
  const status = [
    "# Icarus status v1",
    "Command: " + REPO.toLowerCase() + "/" + ISSUE + "/7353941193",
    "Attempt: run-123",
    "State: PROCESSING",
    "Icarus has accepted this command and started execution."
  ].join("\n");
  const bot = comment(32, status, 41898282);
  bot.user.login = "github-actions[bot]";
  const rows = [comment(30, status), comment(31, status, 123), bot];
  const index = Chat.statusCommentIndex(rows, OWNER_ID, REPO, ISSUE);
  assert.equal(index.get("7353941193").id, 32);
  assert.equal(index.has("7353941194"), false);
});

test("receipt parser reads GAS verdict, model output and model name", () => {
  const receipt = [
    "# Icarus run receipt v1",
    "Command: " + REPO + "/" + ISSUE + "/7353941193",
    "Outcome: EXECUTION_FAIL",
    "- Executed by: Icarus runtime cloud-4.6; model: gemini-3.5-flash-lite",
    "- Execution verdict: FAIL - no evidence gate supplied",
    "",
    "## Task",
    "Read-only status check",
    "",
    "## Model output (UNVERIFIED)",
    "Icarus is online but has no verified evidence.",
    "",
    "## Owner needed: false"
  ].join("\n");
  const parsed = Chat.parseReceipt(receipt);
  assert.equal(parsed.verdict, "FAIL - no evidence gate supplied");
  assert.equal(parsed.answer, "Icarus is online but has no verified evidence.");
  assert.equal(parsed.model, "gemini-3.5-flash-lite");
});


test("private GAS chat app uses server-side RPC and contains no browser GitHub credential", () => {
  const appPath = path.join(__dirname, "../../icarus/athena-gas/IcarusApp.html");
  const protocolPath = path.join(__dirname, "../../icarus/athena-gas/ChatProtocol.html");
  const html = fs.readFileSync(appPath, "utf8");
  const protocol = fs.readFileSync(protocolPath, "utf8");
  assert.ok(html.includes("include_('ChatProtocol')"));
  for (const forbidden of ["github_pat_", "icarus-chat-token", "api.github.com", "Authorization", "localStorage", "fetch("]) {
    assert.equal(html.includes(forbidden), false, "browser source contains " + forbidden);
  }
  const expanded = html.replace("<?!= include_('ChatProtocol'); ?>", protocol);
  const scripts = expanded.split("<script>").slice(1).map((part) => part.split("</script>")[0]);
  assert.equal(scripts.length, 2);
  assert.doesNotThrow(() => new Function(scripts[0]));
  assert.doesNotThrow(() => new Function(scripts[1]));
  assert.ok(scripts[1].includes("google.script.run"));
  assert.ok(scripts[1].includes("icarusChatSnapshot"));
  assert.ok(scripts[1].includes("icarusChatSend"));
});

test("legacy branch receipt format remains readable", () => {
  const parsed = Chat.parseReceipt([
    "# Icarus run",
    "- VERDICT: PASS - verified",
    "",
    "## Model output (UNVERIFIED)",
    "Legacy reply"
  ].join("\n"));
  assert.equal(parsed.verdict, "PASS - verified");
  assert.equal(parsed.answer, "Legacy reply");
});
