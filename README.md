# nobby-agents-harness

A harness for running AI agents as ordinary Linux services.

An agent is a daemon. Linux already has the means to schedule one, hand it only the secrets it
needs, limit what it can see and use, collect its logs, and install and update it. This project
uses those means and adds only what is specific to agents.

| Need | Provided by |
|---|---|
| Scheduling and triggers | systemd timers and path units |
| Secrets, per agent | systemd `LoadCredential`, read through `nobby_harness.settings` |
| Limits | systemd resource controls |
| What an agent can see | bubblewrap, through `libexec/sandbox` |
| Logs | journald |
| Model calls, with usage logs and traces | `nobby_harness.claude_call`, `nobby_harness.local_call`, `nobby_harness.otel` |
| Where code, state and configuration live | `nobby_harness.paths` |
| Prompts built from a shipped template and an owner's file | `nobby_harness.prompt` |
| Status and control | `dashboard/` |
| Installation and updates | apt (Debian packaging, in progress) |

## Status

Early. The code was split out of a working set of agents on 2026-11-10 and still carries
assumptions from them: the dashboard knows those agents by name, and `bin/run-agent` and
`libexec/sandbox-probe` expect a development tree. Removing those assumptions and adding the
Debian packaging is the current work.

## Layout

- `nobby_harness/` the Python library agents import
- `libexec/` helpers that units run: `sandbox`, `sandbox-probe`, `notify.sh`
- `bin/` commands for a person: `run-agent`
- `dashboard/` the web dashboard

## License

Apache License 2.0. See `LICENSE`.
