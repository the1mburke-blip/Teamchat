# Icarus laptop daemon — operator checklist

For whoever is looking after the Icarus daemon on Michael's Windows laptop. Run each command in PowerShell.
Source of the names and paths below: `icarus/primitives/HANDOFF.md` (branch `claude/daemon-uptime-guard`;
absent from `main`), `docker/icarus-watchdog.ps1` and `docker/install-icarus-watchdog.ps1`
(branch `claude/daemon-uptime-guard`; not yet on `main`), and
`icarus/ledger/heartbeat/laptop-daemon.json` (branch `icarus-ledger`).

Never open, print, copy or paste `%USERPROFILE%\.icarus\primitives.env`. It holds the daemon's secrets.

## Is it running?

1. **Check Docker Desktop is up.** Run `docker info --format "{{.ServerVersion}}"`. A version number means the
   engine is running. An error proves the engine is unavailable to that command; it does not by itself prove
   Docker Desktop is closed or still starting. Read the exact error and check Docker Desktop state before acting.
2. **Check the container is up.** Run `docker ps --filter name=icarus-primitives`. You should see one row named
   `icarus-primitives` with a STATUS starting `Up`. No row means the container is stopped or missing. Go to step 10.
3. **Check it is not restart-looping.** Run
   `docker inspect -f "{{.State.Status}} {{.RestartCount}}" icarus-primitives`. `running` with a restart count
   that stays flat between checks is healthy. `restarting`, or a count that keeps climbing, means it is crashing.
4. **Read the last log lines.** Run `docker logs --tail 20 icarus-primitives`. Look for the latest cycle and any
   error text. If a job is mid-run, do not stop or rebuild the container until it finishes.

## Is it doing its job?

5. **Check the heartbeat.** Open `icarus/ledger/heartbeat/laptop-daemon.json` on branch `icarus-ledger`
   (GitHub → Teamchat → switch branch to `icarus-ledger`). Its `utc` field is the last time the daemon reported in.
   It writes every `interval_seconds` (1800 s = 30 min). A `utc` more than about an hour old means the daemon
   has stopped reporting, even if `docker ps` says `Up`.
6. **Read what the heartbeat does and does not prove.** It says only that the loop is alive (`last_status`,
   `jobs_settled_since_start`). It is not evidence that any job was done. Job results live in
   `icarus/ledger/state/` and `icarus/ledger/run_log.jsonl` on the same branch.

## Is the watchdog working?

7. **Check the watchdog task exists.** Run `Get-ScheduledTask -TaskName IcarusDaemonWatchdog`. State should be
   `Ready` or `Running`. It runs at logon and every 10 minutes while you are logged in.
8. **Read the watchdog log.** Run `Get-Content "$env:USERPROFILE\.icarus\watchdog.log" -Tail 20`. Healthy lines read
   `ok icarus-primitives running`. `recovered:` means it restarted something itself. `FAIL` lines mean it tried and
   will try again on the next run.

## When something is wrong

9. **"OWNER ASSISTANCE REQUIRED" means stop and get Michael.** The watchdog or the harness writes this when it
   cannot fix the problem itself, for example: Docker Desktop is not installed or not found, the `docker` command is
   missing, or the `icarus-primitives` container does not exist. In the watchdog log
   (`docker/icarus-watchdog.ps1`), the reason is on the same line after `OWNER ASSISTANCE REQUIRED -`.
   The harness runner (`icarus/harness/runner.py`, `escalate()`) instead emits a separate second
   `Blocked On:` line. Do not expect a separate `Blocked On:` line in the watchdog log.
   Automatic retries will not clear it. It needs a person.
10. **Container missing or stopped.** If `docker ps -a --filter name=icarus-primitives` shows it as `Exited`, run
    `docker start icarus-primitives`. It reuses its saved settings and never reads the env file. If it does not
    exist at all, that is an OWNER ASSISTANCE REQUIRED case: Michael recreates it with
    `docker\setup-primitives.ps1`. That script is not on `main`; it exists on branch
    `claude/daemon-uptime-guard`. Do not run it from `main` until it lands there.
11. **Restart-looping.** Do not keep restarting it. Copy the output of `docker logs --tail 20 icarus-primitives`
    to Michael. (A past cause was Windows line endings in the entrypoint: `set: Illegal option -`.)

## Pausing the daemon safely

12. **Disable the watchdog first:** `Disable-ScheduledTask -TaskName IcarusDaemonWatchdog`.
    If you skip this, the watchdog will start the container again within 10 minutes.
13. **Then stop the container:** `docker stop icarus-primitives`. The container is set to
    `--restart unless-stopped`, so a manual stop keeps it stopped, including after Docker restarts.
14. **Confirm it is paused.** `docker ps --filter name=icarus-primitives` should show no row, and
    `(Get-ScheduledTask -TaskName IcarusDaemonWatchdog).State` should read `Disabled`.
15. **To resume, reverse the order:** run `docker start icarus-primitives`, then
    `Enable-ScheduledTask -TaskName IcarusDaemonWatchdog`. Check steps 2 and 5 again within the hour.
