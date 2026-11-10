# Agent dashboard

Web UI for the agents in `~/agents`: state, run history, output stats, Claude usage, logs, and
controls (start/stop schedule, run now, stop a run, restart a daemon, edit schedule).

- Service: `agent-dashboard.service` (user unit, enabled at boot, memory cap 256MB).
- Bind address and accepted Host names come from the private item `dashboard-bind` (a JSON object,
  see `_lib/settings.py`). Port 8090.

## What the controls do

| Button | Command |
|---|---|
| Start schedule | `systemctl --user enable --now agent-X.timer` |
| Stop schedule | `systemctl --user disable --now agent-X.timer` (a run in progress finishes) |
| Run now | `systemctl --user start --no-block agent-X.service` |
| Stop run | `systemctl --user stop --no-block agent-X.service` |
| Restart (Edge) | `systemctl --user restart --no-block agent-ust-edge.service` |

The Edge service has no stop.

## Schedule editing

Edits only the trigger lines of `[Timer]` in `~/agents/systemd/agent-X.timer`: `OnCalendar`,
`OnBootSec`, `OnStartupSec`, `OnActiveSec`, `OnUnitActiveSec`, `OnUnitInactiveSec`, `Persistent`,
`RandomizedDelaySec`, `AccuracySec`. Every line is checked with `systemd-analyze calendar` or
`systemd-analyze timespan`. On save:

1. old file copied to `dashboard/state/backups/agent-X.timer.<timestamp>`
2. new file written, `systemctl --user daemon-reload`
3. if systemd does not load it, the backup is restored automatically
4. if the timer was on, it is restarted to pick up the new schedule

The timer files are in git, so a schedule edit shows up in `git status`. Commit it or
`git checkout` it. The timer `Description=` line is not updated.

## Stats sources

- systemd: `systemctl --user show`, `list-timers -o json`
- runs: systemd's Starting/Finished/Failed journal lines, last 7 days
- Gmail: `gmail/state/log.jsonl`, `budget.json`, `CLAUDE_DAILY_CAP` in `triage.py`
- Calendar sync: `ust/calsync/state/calsync.json` and its journal output
- Watcher: `watcher/state/*`
- Edge: `127.0.0.1:9333/json/version`
- Claude: `_lib/state/claude_usage.jsonl`, written by `_lib/claude_call.py`. Any agent that calls
  Claude should go through `claude_call.run()` so it shows up here.

## Security

- Binds the address in `dashboard-bind` (127.0.0.1 if it sets none). Host header must be one listed there
  (blocks DNS rebinding).
- Every POST/PUT needs `X-Requested-By: dashboard`, so another web page cannot drive the controls.
- No sudo; only `systemctl --user` and `journalctl --user`.

## Later: Tailscale

Keep the bind on 127.0.0.1 and put `tailscale serve` in front:

```
tailscale serve --bg --https=443 http://127.0.0.1:8090
```

Then set the private item `dashboard-bind` to:

```json
{"auth": "tailscale", "allowed_users": ["you@example.com"], "extra_hosts": ["nobby.<tailnet>.ts.net"]}
```

and `systemctl --user restart agent-dashboard`. With `auth: tailscale`, only requests carrying a
`Tailscale-User-Login` header in `allowed_users` are served. `tailscale serve` sets that header
from the tailnet identity; the 127.0.0.1 bind is what stops anyone else from forging it.
Do not use `tailscale funnel` (public internet).
