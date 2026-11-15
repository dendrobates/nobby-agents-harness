# Gmail triage and digest

Two agents.

**Triage** (`triage.py`, `agent-gmail.service`) reads new inbox mail. A local model sorts each
message into reply, attention or ignore. For mail that needs a reply, Claude writes a draft in
the owner's voice and the draft is saved in Gmail on the right thread. It never sends. Anything
that needs the owner is alerted at once.

**Digest** (`digest.py`, `agent-gmail-digest.service`) sends one alert, a few times a day, with
everything triage logged since the last one. It calls no model and holds no mail token: its
unit gives it the triage agent's decision log read-only and nothing else.

## Why it is built this way

- **The cheap model reads everything, the expensive one writes a few replies.** Sorting is a
  local call. Claude is called only for mail that needs a reply, at most `MAIL_DRAFT_CAP` times
  a day.
- **Rules that matter are code, not prompt.** Who the mail is addressed to is read from the
  headers. Only bulk mail can be ignored. A subject that claims to be a reply with nothing
  before it, or that hides invisible characters, is a scam whatever the model thought. A
  calendar invitation is never drafted.
- **Mail is untrusted input.** Claude runs with every tool and every MCP server off, in its own
  work folder. The worst a hostile message can do is produce a bad draft, which a person reads
  before it goes anywhere.
- **No send path.** There is no call to send in the code. Gmail has no drafts-only permission,
  so the token could send; the guarantee is the code and the sandbox around it.

## What the triage unit grants

Read-only: the owner's voice file. Writable: its own state, the harness's usage logs and the
service user's Claude sign-in. Nothing under `/home` or `/srv`, and nothing under `/run` but its
private items and the name server file. It sees only its own processes.

It reaches Gmail, Claude and the local model over the network, which the sandbox does not limit.
Not yet run on a real machine since `/run` became empty and the agent got its own process view:
that Claude Code and Google's client library need nothing else is not proven.

## Setting it up

After the steps in `../README.md`:

1. Private items: `gmail-address` (your address), `ntfy-url`, and optionally `priority-domains`
   (uncomment its line in the unit).
2. In `agent-gmail.service`, set `MAIL_SORT_MODEL` to a model your local endpoint serves.
3. Copy `voice.default.md` to `/etc/nobby-agents/gmail/voice.md` and make it yours.
4. Put your Google OAuth client file at `/var/lib/nobby-agents/gmail/credentials.json`, owned by
   `nobby-agents`, mode 600, and run `auth.py` as its docstring says.
5. The service user needs its own Claude Code sign-in in `/var/lib/nobby-agents/.claude`.
6. Try it without side effects:
   `nobby-run-agent gmail -- /usr/bin/python3 /usr/local/share/nobby-agents/gmail/triage.py --dry-run`

## Files

| File | Purpose |
|---|---|
| `triage.py` | The triage agent |
| `sort.md` | The sorting prompt for the local model, filled from the owner's file |
| `prompt.md` | The drafting prompt for Claude, filled from the owner's file |
| `voice.default.md` | The owner's file, as shipped |
| `digest.py` | The digest agent |
| `auth.py` | One-time Gmail authorization |
| `agent-gmail*.service`, `agent-gmail*.timer` | The units and their schedules |

State, under `/var/lib/nobby-agents/`: `gmail/token.json` and `gmail/credentials.json`;
`gmail/state/` (`log.jsonl`, the decision log and audit trail; `processed.json`; `budget.json`);
`gmail/work/` (Claude's working folder); `gmail-digest/last_digest`.

Python packages beyond the standard library: `google-api-python-client`, `google-auth`,
`google-auth-oauthlib` (Debian and Ubuntu: `python3-googleapi`, `python3-google-auth`,
`python3-google-auth-oauthlib`).
