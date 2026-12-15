/**
 * Outbound-only relay for GitHub Pages.
 * 
 * Script Properties:
 * - GH_RELAY_TOKEN: Fine-grained token with Contents read/write access.
 * - GITHUB_REPO: "the1mburke-blip/Teamchat"
 * - RELAY_PATH: "docs/data/relay.json"
 */

function publishStatus() {
  const props = PropertiesService.getScriptProperties();
  const token = props.getProperty('GH_RELAY_TOKEN');
  const repo = props.getProperty('GITHUB_REPO');
  const path = props.getProperty('RELAY_PATH');
  
  if (!token || !repo || !path) {
    console.error('Missing configuration in Script Properties');
    return;
  }

  const status = {
    timestamp: new Date().toISOString(),
    status: 'ready',
    tasks: [{ id: 'task-001', description: 'Orbital UI sync', progress: 100 }]
  };

  const url = `https://api.github.com/repos/${repo}/contents/${path}`;
  
  // 1. Get current SHA
  const getResponse = UrlFetchApp.fetch(url, {
    method: 'get',
    headers: { Authorization: `Bearer ${token}`, Accept: 'application/vnd.github+json' },
    muteHttpExceptions: true
  });
  
  let sha = null;
  if (getResponse.getResponseCode() === 200) {
    sha = JSON.parse(getResponse.getContentText()).sha;
  }

  // 2. Put file
  const payload = {
    message: 'Update relay status',
    content: Utilities.base64Encode(JSON.stringify(status)),
    sha: sha
  };

  const putResponse = UrlFetchApp.fetch(url, {
    method: 'put',
    headers: { Authorization: `Bearer ${token}`, Accept: 'application/vnd.github+json' },
    payload: JSON.stringify(payload),
    muteHttpExceptions: true
  });

  if (putResponse.getResponseCode() !== 200 && putResponse.getResponseCode() !== 201) {
    console.error('Failed to update: ' + putResponse.getContentText());
  } else {
    console.log('Successfully updated status JSON');
  }
}
