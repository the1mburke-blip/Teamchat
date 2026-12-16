# Orbital UI relay (Google Apps Script)

The Orbital UI (`orbital-ui.html`) polls this web app. It shows only the Pilot sun until
sub-agents report in; each connected sub-agent appears as an orbiting planet and disappears
on `stop`, or after 30 s without a heartbeat.

## Pieces
- `relay.gs`: `doGet` serves `{timestamp, pilot, agents[]}`; `doPost` accepts feeder updates (needs `FEED_KEY`).
- `orbital_feed.py`: local feeder (`pilot`, `start`, `stop`, `clear`, `show`).
- `publishStatus()` (optional): copies the live view to `docs/data/relay.json` on GitHub Pages.

## Owner steps (once)
1. Turn on the Apps Script API: https://script.google.com/home/usersettings
2. `clasp login` (Google sign-in).

## Deploy
```
cd apps-script
clasp create --type standalone --title "Orbital UI Relay" --rootDir .
clasp push -f
clasp create-deployment --description "orbital relay"
```
Set Script Property `FEED_KEY` (Project Settings > Script Properties) to a random secret, and put
the web app URL + key in `~/.orbital_relay.json` (`{"url": "...", "key": "..."}`). Never commit the key.

## Rollback
Archive the deployment in the Apps Script editor; the UI falls back to `./state.json` (sun only).
