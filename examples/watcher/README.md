# Watcher

A machine health check with no model. Every 15 minutes it runs a few checks and alerts only when
one changes state, in both directions: a problem alert, then a "back to ok" alert when it
clears. Nothing is sent while things stay the same. The first run of a check records a baseline
without alerting, unless the check cannot read its source: `unreadable` always alerts.

| Check | Problem when | Configured by |
|---|---|---|
| Memory | Available memory under the limit | `MEM_MIN_GB` |
| Temperature | The hottest hwmon sensor at or over the limit | `TEMP_MAX_C` |
| Disks | A listed disk at or over the limit | `DISK_MAX_PCT`, and the `disks` file |
| Failed units | The set of failed system units changes | `FAILED_UNITS`, `IGNORE_UNITS` |
| Claude calls | The newest call failed on sign-in, or the newest three all failed | `CLAUDE_CALLS` |

Every limit is yours. A check with no value does not run.

## Files

| File | Purpose |
|---|---|
| `watch.sh` | The whole agent |
| `config.default` | Copy to `/etc/nobby-agents/watcher/config` and edit |
| `disks.default` | Copy to `/etc/nobby-agents/watcher/disks` and edit |
| `agent-watcher.service`, `agent-watcher.timer` | The unit and its schedule |

State: `/var/lib/nobby-agents/watcher/state/` holds the last value of each check, one file per
check, and `watch.log` beside it gets one line per run.

Private item: `ntfy-url`, the address alerts are posted to (see `libexec/notify.sh`).

## What the unit grants

Read-only: its configuration folder, the harness's usage logs and the system bus socket.
Writable: its own state folder. Nothing under `/home` or `/srv`, no other agent's state, no
other private item, and nothing else under `/run`.

The failed-units check asks systemd over the system bus. `/run` is empty inside the sandbox, so
the unit adds that one socket back. With the socket an agent can ask the system bus anything the
service user is allowed to ask; leave the line out if `FAILED_UNITS` is off. Without it the
check reports `unreadable` and alerts, it does not report that all is well.

Not yet run on a real machine since `/run` became empty: that the socket alone is enough for
`systemctl --failed` from inside the sandbox is not proven.

## Operating it

    tail -n 5 /var/lib/nobby-agents/watcher/watch.log      # recent readings (as root)
    systemctl start agent-watcher.service                  # run now

To make a check alert again from scratch, delete its file in `state/`: the next run records a
new baseline silently and the run after that alerts on any change.

To add a check: compute a short state word and call
`change <key> <state> "<title>" "<message>" <priority>`. Make a check that cannot read its
source report that, not `ok`.

For tests, `WATCH_STATE`, `WATCH_LOG`, `WATCH_NOTIFY`, `WATCH_CONFIG` and `CLAUDE_USAGE` override
the locations; see the top of `watch.sh`.
