# Notifications: routes, channels and the `notify` secret

Status: built. Decided by the maintainer 2026-11-14. Modules: `nobby_harness/notify.py`,
`config.py`, `post.py`, `notify_cli.py`, `channels/`, and `libexec/notify.sh`. Guide:
`notifications.md`. This note was rewritten on 2026-12-09 from the code; the original
proposal is in the history of this file.

## Problem statement

Before this design, `notify.sh` sent every notification to one ntfy topic, and a failed send
logged nothing. The channel that reaches an owner depends on the owner and on the priority
of the notification. Changing the channel required a code change.

## Design rules

- An agent states a title, a message and a priority. It does not name a channel.
- The owner maps each priority to channels in one file.
- A channel with no section in that file is disabled.
- `nobby_harness.notify` names no channel. It loads each channel's file by name.
- A new channel is a new file. It requires no change to `notify.py`, to an agent or to a
  unit.

## Interface

| Caller | Call |
|---|---|
| Shell | `nobby-agent notify TITLE MESSAGE [PRIORITY]`, or `libexec/notify.sh TITLE MESSAGE [PRIORITY]` |
| Python | `nobby_harness.notify.send(title, message, priority=3)` |

- Priority is 1 to 5. Default 3. Any other value is sent as 3, with one line on standard
  error.
- `notify.send` never raises. It returns `True` when no channel failed.
- `libexec/notify.sh` calls the module and implements nothing itself.

## Settings loader: `nobby_harness.config`

One loader for every settings file of the harness.

- Format: sections of `key = value` lines.
- Each module declares the keys it accepts and which are required. The loader validates a
  file against the declaration and reports the file, section and key of each error. An
  undeclared key is an error.
- A module requests its settings by name, `config.load('notify')`, and opens no file itself.

## The `notify` secret

`/etc/nobby-agents/private/notify`, readable only by root:

    [routes]
    default = ntfy
    4 = ntfy slack
    5 = ntfy slack pushover

    [ntfy]
    url = https://ntfy.sh/<topic>

    [slack]
    webhook = https://hooks.slack.com/services/<...>

    [pushover]
    token = <application token>
    user = <user key>
    emergency_from = 5

| Section | Keys | Meaning |
|---|---|---|
| `[routes]` | `default`, `1` to `5` | A space-separated list of channel names. A priority with no key uses `default`. An empty value sends nothing. Any other key is an error |
| `[<channel>]` | Declared by the channel's `SETTINGS` | Passed to the channel after validation. `notify.py` does not interpret it |

- A route that names a channel with no section, or with no channel file, is a failure of
  that channel on every send.
- A channel named twice in one route is called once.
- Routing is by priority only.

An agent unit loads the secret with one line:

    LoadCredential=notify:/etc/nobby-agents/private/notify

## Channel interface

A channel is one Python file named `<channel>.py`:

    SETTINGS = {'url': 'required secret'}

    def send(title, message, priority, settings):
        ...

| Element | Contract |
|---|---|
| `SETTINGS` | The keys of the channel's section, in the vocabulary of `nobby_harness.config`: `required` or `optional`, and `secret` |
| `send` | Delivers one notification. `priority` is 1 to 5. Returns when the service accepted it |
| Failure | Raises `notify.Failed(reason)`. The reason is logged and must contain no secret |
| Any other exception | Counts as a failure. Only the exception's type is logged |

`nobby_harness.post.post(url, body, headers)` performs one HTTP `POST` with a 20 s timeout
and raises `notify.Failed` with a reason that does not contain the URL. A redirect (HTTP 3xx)
is not followed and raises `notify.Failed`, so the request's headers and body are sent only to
the host in `url`. An `http.client.HTTPException` (an invalid URL, an incomplete response
body, an invalid status line) raises `notify.Failed` with the exception's type only.

Search order for `<channel>.py`:

1. `nobby_harness/channels/`: channels shipped with the package, or installed there by
   another package.
2. `/usr/local/lib/nobby-agents-harness/channels/`: channels the owner added. Writable only
   by root.

The first match is used. A file without a `SETTINGS` dictionary and a `send` function is a
failure of that channel.

## Shipped channels

| Channel | `SETTINGS` | Destination | Priority mapping |
|---|---|---|---|
| `ntfy` | `url` | An ntfy topic URL | The `Priority` header, 1 to 5 unchanged |
| `slack` | `webhook`; optional `mention_from` | A Slack incoming webhook | Printed in the message text. At `mention_from` and above, the message mentions `@here` |
| `pushover` | `token`, `user`; optional `emergency_from`, `retry`, `expire` | The Pushover message API | 1 to 5 become -2, -1, 0, 1, 1. At `emergency_from` and above: priority 2, with `retry` and `expire` in seconds, each from 30 to 10800 |

## Delivery behavior

| Property | Behavior |
|---|---|
| Fan-out | Every channel on the route is called, concurrently. A failure of one does not stop the others |
| Time limit | 25 s for all channels together. One HTTP request: 20 s |
| Failure log | One line on standard error per failed channel: channel, title, reason. The unit's journal records it. No secret |
| Exit status of `notify.sh` | 0 when no channel failed or the route is empty. 1 when any channel failed or the settings are invalid |
| Effect on the agent | None, unless the agent checks the exit status |

## Owner commands

| Command | Effect |
|---|---|
| `libexec/notify.sh --check` | Validates the settings. Prints the routes and channel names with secrets masked |
| `libexec/notify.sh --test` | Sends one labeled test notification to every configured channel and prints each result |

Run through `nobby run AGENT -- ...`, both read the settings that the agent's unit grants.

## Environment variables and compatibility

| Setting | Effect |
|---|---|
| `NOBBY_NOTIFY=off` | Sends nothing. `NOBBY_NTFY=off` is the older name and has the same effect |
| `NOBBY_NTFY_URL=URL` | Sends every notification to that ntfy topic. For a run from a checkout |
| A unit that grants the credential `ntfy-url` and no `notify` | Every notification goes to that ntfy topic |

## Threats not mitigated

- Every agent that sends notifications holds every channel's secret. An agent that can read
  the ntfy topic URL can read every notification sent to that topic.
- A channel file runs in the process of every agent that sends notifications.

## Not implemented

- Routing by agent. It can be added as `[routes.<agent>]` with no change to the format.
- Quiet hours, de-duplication and rate limits.
- Tracking of whether a person acknowledged a notification.
- Delivery by a service outside the agent: agents append to a spool, and a service that
  holds the channel secrets delivers and retries. Design decision 5 defers it. The
  interface, the settings file and the channel files would not change.

## Design decisions (2026-11-14)

1. Routes and channel secrets are in one secret. A unit then needs one `LoadCredential=`
   line, and a change of channels edits one file. Cost: the routes, which are not secret,
   are readable only by root.
2. Owner-added channel files are under `/usr/local` only, in one directory, not under
   `/etc`: the files are code.
3. Slack's `@here` mention is off unless `mention_from` is set.
4. Exit status 1 means that at least one routed channel failed.
5. Delivery from inside the agent is built first. A notifier service is later.
6. Routing is by priority only.

## Implementation steps

1. `nobby_harness.config`, with tests. Built.
2. The channel interface, `nobby_harness.notify`, and the `ntfy` channel. Built.
3. The `slack` and `pushover` channels. Built.
4. `notify.sh` as an entry point of the module; `--check` and `--test`. Built.
