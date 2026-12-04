/**
 * Private server-side bridge for the Icarus Pages conversation UI.
 * Security boundary: appsscript.json webapp.access MUST remain MYSELF.
 * GitHub credentials stay in Script Properties and never leave this server.
 */
var ICARUS_CHAT_OWNER_ID = 324897963;
var ICARUS_CHAT_ISSUE = 99;
var ICARUS_CHAT_REPO = 'the1mburke-blip/Teamchat';
var ICARUS_CHAT_RECEIPT_BRANCH = 'icarus-runs';
var ICARUS_CHAT_MAX_MESSAGE = 5000;
var ICARUS_CHAT_MAX_PAGES = 50;

function doGet() {
  icarusChatAssertGoogleOwner_();
  return HtmlService.createTemplateFromFile('IcarusApp').evaluate().setTitle('Icarus');
}

function include_(filename) {
  return HtmlService.createHtmlOutputFromFile(filename).getContent();
}

function icarusChatSnapshot() {
  var R = icarusChatContext_();
  var comments = icarusChatAllComments_(R);
  var legacyReceipts = icarusChatLegacyReceipts_(R, comments);
  return { comments: comments, legacyReceipts: legacyReceipts, fetchedAt: new Date().toISOString() };
}

function icarusChatSend(message, readOnly) {
  var R = icarusChatContext_();
  var text = String(message || '').trim();
  if (!text) throw new Error('Message is empty.');
  if (text.length > ICARUS_CHAT_MAX_MESSAGE) throw new Error('Message exceeds ' + ICARUS_CHAT_MAX_MESSAGE + ' characters.');
  text = text.replace(/^ICARUS_RUN\s*/i, '');
  if (!text) throw new Error('Message is empty.');

  var who = http_(R, 'GET', GH_API + '/user');
  if (who.code !== 200) throw new Error('The server-side GitHub credential failed validation (HTTP ' + who.code + ').');
  var identity = JSON.parse(who.text);
  if (Number(identity.id) !== ICARUS_CHAT_OWNER_ID) throw new Error('The configured server-side GitHub credential is not the repository owner.');

  var body = 'ICARUS_RUN ' + (readOnly === true && !/^\s*LOOP:\s*off\s*$/im.test(text) ? 'LOOP: off\n' : '') + text;
  var posted = gh_(R, 'POST', 'issues/' + ICARUS_CHAT_ISSUE + '/comments', { body: body });
  if (posted.code !== 201) throw new Error('GitHub rejected the message (HTTP ' + posted.code + ').');
  var created = JSON.parse(posted.text);
  var readback = gh_(R, 'GET', 'issues/comments/' + created.id);
  if (readback.code !== 200) throw new Error('GitHub accepted the message, but readback failed. Refresh before retrying.');
  var saved = JSON.parse(readback.text);
  if (Number(saved.id) !== Number(created.id) || saved.body !== body || !saved.user || Number(saved.user.id) !== ICARUS_CHAT_OWNER_ID) {
    throw new Error('Message readback did not match the owner command. Refresh before retrying.');
  }
  return saved;
}

function icarusChatAssertGoogleOwner_() {
  var effective = String(Session.getEffectiveUser().getEmail() || '').toLowerCase();
  var active = String(Session.getActiveUser().getEmail() || '').toLowerCase();
  if (!effective || (active && active !== effective)) throw new Error('Access denied. Open this private app with the Google account that owns the deployment.');
}

function icarusChatContext_() {
  icarusChatAssertGoogleOwner_();
  var R = newRun_({ id: 'pages-chat', actor: 'owner', issue: ICARUS_CHAT_ISSUE, branch: 'main' });
  if (String(R.repo).toLowerCase() !== ICARUS_CHAT_REPO.toLowerCase()) throw new Error('Icarus repository configuration does not match the personal chat target.');
  if (!R.gh) throw new Error('The existing server-side GitHub credential is missing from Script Properties.');
  return R;
}

function icarusChatAllComments_(R) {
  var all = [];
  for (var page = 1; page <= ICARUS_CHAT_MAX_PAGES; page++) {
    var r = gh_(R, 'GET', 'issues/' + ICARUS_CHAT_ISSUE + '/comments?per_page=100&page=' + page);
    if (r.code !== 200) throw new Error('Could not read Teamchat #' + ICARUS_CHAT_ISSUE + ' (HTTP ' + r.code + ').');
    var rows = JSON.parse(r.text);
    if (!Array.isArray(rows)) throw new Error('GitHub returned an invalid conversation page.');
    all = all.concat(rows);
    if (!/rel="next"/i.test(r.link || '')) return all;
  }
  throw new Error('Conversation history exceeds 5,000 comments; pagination stopped rather than silently dropping older messages.');
}

function icarusChatLegacyReceipts_(R, comments) {
  var commands = comments.filter(function (c) {
    if (!c || !c.user || Number(c.user.id) !== ICARUS_CHAT_OWNER_ID) return false;
    var body = String(c.body || '');
    return body === 'ICARUS_RUN' || body.indexOf('ICARUS_RUN ') === 0 ||
      body.indexOf('ICARUS_RUN\n') === 0 || body.indexOf('**ICARUS_RUN ') === 0;
  });
  if (!commands.length) return {};

  var hasReceipt = {};
  var commandPrefix = R.repo.toLowerCase() + '/' + ICARUS_CHAT_ISSUE + '/';
  comments.forEach(function (c) {
    if (!c || !c.user || Number(c.user.id) !== ICARUS_CHAT_OWNER_ID) return;
    var body = String(c.body || '');
    if (body.indexOf('# Icarus run receipt v1') !== 0) return;
    var line = body.split('\n').find(function (x) { return x.indexOf('Command:') === 0; });
    var value = line ? line.slice(8).trim().toLowerCase() : '';
    if (value.indexOf(commandPrefix) === 0) {
      var id = value.slice(commandPrefix.length);
      if (/^\d+$/.test(id)) hasReceipt[id] = true;
    }
  });
  var missing = commands.filter(function (c) { return !hasReceipt[String(c.id)]; }).slice(-25);
  if (!missing.length) return {};

  var index = gh_(R, 'GET', 'commits?sha=' + encodeURIComponent(ICARUS_CHAT_RECEIPT_BRANCH) + '&path=icarus/runs&per_page=100');
  if (index.code !== 200) return {};
  var commits = JSON.parse(index.text);
  if (!Array.isArray(commits)) return {};
  var shaByComment = {};
  commits.forEach(function (c) {
    var message = String((c.commit || {}).message || '').toLowerCase();
    var marker = 'receipt for comment ';
    var pos = message.indexOf(marker);
    var id = pos >= 0 ? (message.slice(pos + marker.length).match(/^\d+/) || [])[0] : '';
    if (id && !shaByComment[id]) shaByComment[id] = c.sha;
  });

  var out = {};
  missing.forEach(function (command) {
    var cid = String(command.id), sha = shaByComment[cid];
    if (!sha) return;
    var commit = gh_(R, 'GET', 'commits/' + sha);
    if (commit.code !== 200) return;
    var files = JSON.parse(commit.text).files || [];
    var file = files.find(function (f) { return String(f.filename || '').endsWith('-' + cid + '.md'); });
    if (!file) return;
    var originalBranch = R.branch;
    delete R.cache[file.filename];
    R.branch = ICARUS_CHAT_RECEIPT_BRANCH;
    var receipt;
    try { receipt = ghGet_(R, file.filename); } finally { R.branch = originalBranch; }
    if (receipt && receipt.code === 200 && receipt.text !== null) out[cid] = { text: receipt.text, path: file.filename };
  });
  return out;
}

