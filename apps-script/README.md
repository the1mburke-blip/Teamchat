# Status Relay

This script updates `docs/data/relay.json` on the GitHub Pages site via the GitHub Contents API.

## Owner Steps
1. Create a GitHub fine-grained token for `the1mburke-blip/Teamchat` with **Contents: Read/Write** permission.
2. In the Google Apps Script project:
    - Set `GH_RELAY_TOKEN` to your token.
    - Set `GITHUB_REPO` to `the1mburke-blip/Teamchat`.
    - Set `RELAY_PATH` to `docs/data/relay.json`.
3. Deploy the script.
4. Set a time-driven trigger to run `publishStatus` periodically.

## Rollback
Simply update the file manually on GitHub or remove the trigger in the Apps Script project.
