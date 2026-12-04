# Private Icarus conversation web app

The personal conversation UI is served by the existing Icarus Apps Script project through HtmlService. GitHub credentials remain in Apps Script Script Properties; the browser never receives a PAT and never calls the GitHub API directly.

## Security boundary

- appsscript.json must keep webapp.access set to MYSELF.
- webapp.executeAs must remain USER_DEPLOYING.
- Do not change access to ANYONE, ANYONE_ANONYMOUS, or DOMAIN.
- The bridge checks the effective Google account and validates that the server-side GitHub credential belongs to the repository owner before posting.
- Writes are fixed to Teamchat issue #99. No client-supplied repository or issue is accepted.
- Messages are read back from GitHub before the client is told the send succeeded.

## Runtime integration

- doGet() serves IcarusApp.html.
- google.script.run calls icarusChatSnapshot() and icarusChatSend().
- icarusChatSnapshot() reads the persistent issue #99 conversation and legacy receipts from icarus-runs.
- icarusChatSend() posts an ICARUS_RUN owner comment to issue #99 using the existing server-side GITHUB_PAT Script Property.
- Existing Athena polling triggers and the existing runtime source are not modified by the bridge.

## Deployment

Deploy the existing Apps Script project as a Web App using the manifest configuration. Keep the existing Apps Script project and Script Properties. The GitHub Pages entry point should redirect to the resulting private /exec URL; do not put credentials in the Pages repository.
