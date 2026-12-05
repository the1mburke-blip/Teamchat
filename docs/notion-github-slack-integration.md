# Notion, GitHub and Slack integration

This repository uses the Notion **Tasks & Bugs** database as the task source of truth.

## Credentials

Configure these repository Actions secrets; never place their values in source or logs:

- `NOTION_API_KEY`: Notion integration token with access to the Tasks & Bugs database.
- `SLACK_WEBHOOK_URL`: Slack incoming webhook for the engineering notification channel.

The workflows normalize surrounding whitespace and validate Notion authentication through `GET /v1/users/me` before making changes.

## Ready-task dispatch

`.github/workflows/notion-ready-dispatch.yml` polls the Tasks & Bugs database every five minutes.

- It selects only rows whose `Status` is exactly `Ready` **and** whose `GitHub Dispatch` checkbox is checked.
- The checkbox is an explicit opt-in; new and existing tasks remain ineligible until an owner checks it. A Ready status alone never dispatches a task.
- It creates or links the deterministic `feat/NOT-<id>-<slug>` branch from `main`.
- It changes the task to `In Progress` only after the branch exists.
- It reads the Notion page back and verifies both the status and branch URL.
- It posts a Slack message containing the Notion task and branch links.

The schedule is deliberately gated by the repository Actions variable `NOTION_DISPATCH_ENABLED=true`. Manual dispatch requires one explicit task number. The first live canary will be restricted to NOT-40, and only that page will have its `GitHub Dispatch` checkbox enabled. Do not enable unrestricted scheduled dispatch; opt each task in explicitly by checking its `GitHub Dispatch` box.

A manual `workflow_dispatch` requires a task number; it cannot accidentally process the entire queue.

## Slack bug capture

Use the GitHub app's **Create an issue** message shortcut on the Slack message that reports the bug. The GitHub app creates the issue and includes the Slack conversation permalink.

`.github/workflows/notion-slack-issue-capture.yml` handles the resulting GitHub issue:

- It ignores issues without a Slack permalink.
- It creates a Notion task in Tasks & Bugs with Status `Ready` and Priority `Normal`, or links an existing Notion task if its URL is present.
- It writes the GitHub issue URL and Slack thread URL to the Notion task.
- It writes the Notion task URL back to the GitHub issue.
- It reads the Notion task and GitHub issue back to verify both links.

The issue workflow is idempotent: the Notion page link added to the issue triggers an edit event, which updates the same page rather than creating a duplicate.

## PR lifecycle

Every PR must contain the canonical Notion task URL in its title or description. The pull-request template prompts for it.

`.github/workflows/pr-notion-slack-sync.yml` maps PR events to the linked task:

- PR opened, reopened or marked ready for review → `In Review`.
- PR closed without merge → `In Progress`.
- PR merged → `Done`.

Every update is followed by a Notion API readback that verifies the status and GitHub PR URL.

## Slack engineering notifications

`.github/workflows/slack-github-events.yml` sends filtered notifications through the configured Slack webhook for:

- PR opened, reopened, ready for review, merged or closed.
- Submitted PR reviews.
- Terminal deployment states: success, failure or error.

The GitHub Slack app can be subscribed in `#dev-prs` with these commands:

```text
/github subscribe the1mburke-blip/Teamchat pulls
/github subscribe the1mburke-blip/Teamchat reviews:"channel"
/github subscribe the1mburke-blip/Teamchat deployments
```

The GitHub app's `pulls` subscription covers PR lifecycle events; `reviews:"channel"` broadcasts review events to the channel rather than only the PR thread; `deployments` enables deployment status notifications. The app's subscription is a Slack slash-command action, not a GitHub repository secret.

Until the app subscription is verified, `.github/workflows/slack-github-events.yml` delivers the same filtered events through `SLACK_WEBHOOK_URL`. After a real app notification is observed, set repository variable `SLACK_GITHUB_APP_SUBSCRIBED=true` to disable the webhook fallback and prevent duplicate messages. The GitHub app's message shortcut (message menu → Create an Issue GitHub) automatically appends the Slack conversation link; the issue-capture workflow uses that link.
