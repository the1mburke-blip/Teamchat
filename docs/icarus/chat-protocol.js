(function (root, factory) {
  "use strict";
  var api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.IcarusChatProtocol = api;
}(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  function ownerCommands(comments, ownerId) {
    return (comments || []).filter(function (c) {
      return c && c.user && Number(c.user.id) === Number(ownerId) &&
        /^(\*\*)?ICARUS_RUN(\s|\*\*|$)/.test(String(c.body || ""));
    }).sort(function (a, b) {
      return Date.parse(a.created_at || 0) - Date.parse(b.created_at || 0) || Number(a.id) - Number(b.id);
    });
  }

  function escapeRegExp(value) {
    return String(value).replace(/[.*+?^()|[\]\\]/g, "\\$&").replace(/[$]/g, "\\$");
  }

  function receiptCommentIndex(comments, ownerId, repository, issueNumber) {
    var index = new Map();
    var commandPattern = new RegExp(
      "^Command:\\s*" + escapeRegExp(repository) + "/" +
      Number(issueNumber) + "/(\\d+)\\s*$", "mi"
    );
    (comments || []).forEach(function (c) {
      if (!c || !c.user || Number(c.user.id) !== Number(ownerId)) return;
      var body = String(c.body || "");
      if (body.indexOf("# Icarus run receipt v1") !== 0) return;
      var match = commandPattern.exec(body);
      if (!match) return;
      var key = String(match[1]);
      if (!index.has(key)) index.set(key, []);
      index.get(key).push(c);
    });
    index.forEach(function (items) {
      items.sort(function (a, b) {
        return Date.parse(a.created_at || 0) - Date.parse(b.created_at || 0) || Number(a.id) - Number(b.id);
      });
    });
    return index;
  }

  function statusCommentIndex(comments, ownerId, repository, issueNumber) {
    var index = new Map();
    var commandPattern = new RegExp(
      "^Command:\\s*" + escapeRegExp(repository) + "/" +
      Number(issueNumber) + "/(\\d+)\\s*$", "mi"
    );
    (comments || []).forEach(function (c) {
      if (!c || !c.user) return;
      var author = String(c.user.login || "");
      if (Number(c.user.id) !== Number(ownerId) && author !== "github-actions[bot]") return;
      var body = String(c.body || "");
      if (body.indexOf("# Icarus status v1") !== 0) return;
      if (!/^State:\s*PROCESSING\s*$/mi.test(body)) return;
      var match = commandPattern.exec(body);
      if (!match) return;
      var key = String(match[1]);
      var previous = index.get(key);
      if (!previous || Date.parse(c.created_at || 0) >= Date.parse(previous.created_at || 0)) index.set(key, c);
    });
    return index;
  }

  function parseReceipt(text) {
    var sections = {}, current = "_head";
    sections[current] = [];
    String(text || "").split(/\r?\n/).forEach(function (line) {
      var heading = line.match(/^##\s+(.*)$/);
      if (heading) {
        current = heading[1].trim();
        sections[current] = [];
      } else {
        sections[current].push(line);
      }
    });
    var head = sections._head.join("\n");
    var legacyVerdict = head.match(/^- VERDICT:\s*(.*)$/m);
    var executionVerdict = head.match(/^- Execution verdict:\s*(PASS|FAIL)\s*-\s*(.*)$/m);
    var outcome = head.match(/^Outcome:\s*EXECUTION_(PASS|FAIL)\s*$/m);
    var verdict = legacyVerdict ? legacyVerdict[1].trim() :
      executionVerdict ? executionVerdict[1] + " - " + executionVerdict[2] :
      outcome ? outcome[1] : "";

    var outputKey = Object.keys(sections).find(function (key) { return /^Model output/i.test(key); });
    var answer = outputKey ? sections[outputKey].join("\n").trim() : "";
    var errorKey = Object.keys(sections).find(function (key) { return /^Error/i.test(key); });
    if (!answer && errorKey) answer = sections[errorKey].join("\n").trim();
    var ownerKey = Object.keys(sections).find(function (key) { return /^Owner needed/i.test(key); });
    var owner = ownerKey ? ownerKey.replace(/^Owner needed:\s*/i, "").trim() : "";
    var modelMatch = head.match(/\bmodel:\s*([^\n]+)/i);
    return {
      verdict: verdict,
      answer: answer,
      owner: owner,
      model: modelMatch ? modelMatch[1].trim() : ""
    };
  }

  return Object.freeze({
    ownerCommands: ownerCommands,
    receiptCommentIndex: receiptCommentIndex,
    statusCommentIndex: statusCommentIndex,
    parseReceipt: parseReceipt
  });
}));
