# Notifications: how an agent's alert reaches a person

Status: decided by the maintainer 2026-11-14 (see "Decided" at the end), and built that day:
`nobby_harness/config.py`, `notify.py`, `notify_cli.py`, `post.py`, `channels/` and
`libexec/notify.sh`. It began as a design proposal, and the text below is as it was written
then. The guide is `notifications.md`.

## The problem

An alert that arrives and does not get the owner's attention is a failed alert. Which channel gets
attention differs by person, by phone and by how urgent the alert is. One hard-wired channel
cannot be right for everyone, and changing it today means changing code.

Notifications are also the first of several things the harness will make configurable. How this
one is built sets the pattern for the rest.

## The rules

The harness supplies mechanism. The user supplies policy.

- Agents say what happened and how urgent it is. They never name a channel.
- The user decides which channels each level of urgency goes to, in one file.
- No channel is on until the user's file turns it on.

The harness is modular and easy to extend.

- The core knows nothing about any specific channel or service.
- Each module has one job and one documented entry point.
- Adding an option never requires a change to an agent or a unit.
- Adding a channel means adding a file, not editing the core.

## Three parts

| Part | What it is | Who changes it |
|---|---|---|
| Interface | `notify.sh "title" "message" [priority 1-5]` | nobody; agents already use it |
| Settings | one file: routes, and a section per channel | the user |
| Channels | one small file per channel, found by name | whoever adds a channel |

The parts meet at two fixed points: the settings loader, shared by the whole harness, and the
channel contract. Both are described below. Neither is specific to notifications.

## Interface

    notify.sh "title" "message" [priority 1-5]

Priority 3 is the default, 4 is high, 5 is urgent. Existing agents need no change. `notify.sh`
becomes an entry point that only calls the library; the work moves into the library (`nobby_harness.notify`), Python
standard library only, like the rest of the harness.

## Settings

### The shared loader

A new module, `nobby_harness.config`, reads every settings file the harness has, now and later:

- One format for all of them: sections of `key = value` lines.
- Each module that takes settings declares what it accepts: its sections, its keys, and which are
  required. The loader checks a file against that declaration and reports the file, section and
  key of anything wrong. An unknown key is an error, not ignored.
- A module asks for its settings by name (`config.load('notify')`) and never opens a file itself.
  Where a file lives, and whether it is private, is the loader's business.

The next configurable thing declares its settings and calls the loader. It adds no parsing code,
no new file format and no new error style.

### The notifications file

One secret named `notify`, a root-only file like every other secret:

    /etc/nobby-agents/private/notify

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

- `[routes]` maps a priority to a list of channels. A priority with no line of its own uses
  `default`. A route may be empty, which sends nothing at that priority.
- Every other section is a channel's own settings, named after the channel. The core passes the
  section to that channel and does not read it.
- A route that names a channel with no section, or no installed channel file, is a configuration
  error, reported on every send.
- Routing is by priority only. Routing by agent is left out on purpose and can be added later as
  `[routes.<agent>]` without changing this format.

### Why one file, and why it is private

A unit grants secrets by name, and the sandbox shows an agent only the paths its unit lists.
If routes lived in one file and each channel's secret in its own credential, adding a channel would mean
editing every alerting unit. With one credential, a unit has one permanent line:

    LoadCredential=notify:/etc/nobby-agents/private/notify

After that, adding, removing or re-routing a channel is an edit to one file. No unit changes and
no release.

The cost: routes are not secret, and they sit in a file only root can read. That is accepted.

## Channels

### The contract

A channel is one Python file named after the channel, with two things in it:

    SETTINGS = {'url': 'required'}

    def send(title, message, priority, settings):
        ...

- `SETTINGS` declares the keys the channel accepts. The shared loader uses it to check the
  channel's section. This is the same declaration every configurable module makes.
- `send` delivers one alert. `priority` is the harness's 1 to 5; the channel maps it to whatever
  its service uses. It returns on success and raises with a plain reason on failure. It never
  prints or raises a secret.

The core finds a channel by looking for a file with the route's name. It imports nothing else and
has no list of known channels.

### Where channel files live

- Shipped with the harness: inside the library, `nobby_harness/channels/`.
- Added by the user: one further directory, `/usr/local/lib/nobby-agents-harness/channels/`,
  writable only by root. A file there is code that runs inside every alerting agent's sandbox,
  so there is exactly one such place, and it is not under `/etc`.
- Added by another package: that package installs its channel file into the library's own
  `channels/` directory. This matches the direction already set for third-party agents, which
  drop their definition into a directory the harness owns.

A channel shipped with the harness takes precedence over an added file of the same name.

### The first three

| Channel | Sends to | Priority becomes |
|---|---|---|
| `ntfy` | an ntfy topic URL | ntfy's own 1 to 5, unchanged |
| `slack` | a Slack incoming webhook | no native priority; the level is shown in the message text |
| `pushover` | the Pushover message API | Pushover's -2 to 2; at `emergency_from` and above, its emergency level, which repeats until acknowledged |

Slack can mention the channel (`@here`) from a chosen priority up, with `mention_from = 5` in its
section. Without that line it never mentions anyone.

Pushover's emergency level needs a retry interval and an expiry. Both are settings with no
built-in value: the user must set them to use `emergency_from`. The exact API fields are to be
checked against Pushover's documentation before any code is written.

Email and a plain webhook are the likely next two. Each is one more file.

## Behavior

- **Fan-out.** An alert goes to every channel on its route. One channel failing does not stop the
  others.
- **Failures are recorded.** A failed send writes one line to standard error, which the unit's
  journal records: the channel, the title and the reason. Never a secret. Today a failed send is
  silent.
- **Exit status.** 0 when every routed channel accepted the alert, or the route is empty. 1 when
  any channel failed or the configuration is wrong. Agents may ignore it, as they do now.
- **A failed alert never fails the agent's work** unless the agent chooses to act on the exit
  status.
- **Time limit.** Each channel gets 20 seconds, as ntfy does today.

## Commands for a person

Run through `nobby-run-agent`, so they see exactly what an agent sees:

    notify.sh --check    check the file, print the routes and channel names, secrets masked
    notify.sh --test     send one labeled test message to every configured channel

`--check` is the shared loader's check, pointed at this file. Every later settings file gets the
same check without new code. `--test` reports each channel's result. It is the answer to "would
an alert reach me right now".

## Compatibility

- A unit that still grants only `ntfy-url`, with no `notify` credential, behaves exactly as today.
- `NOBBY_NTFY=off` keeps working. `NOBBY_NOTIFY=off` is the new name for the same switch.
- `NOBBY_NTFY_URL` keeps working for a run from a checkout.

## Left out, on purpose

- Routing by agent (see above).
- Quiet hours, de-duplication and rate limits. The channels' own apps do these.
- Tracking whether a person acknowledged an alert.

## A later direction: delivery outside the agent

In this design every alerting agent holds the channel secrets, as it holds the ntfy topic today.
An agent that can read the ntfy topic can read every alert sent to it.

The stronger design is a small notifier service that owns the secrets. Agents write an alert to a
spool they can only append to, and the service delivers it. Agents then hold no channel secret,
delivery can be retried when the network is down, and one place records every alert sent. It is a
larger change: a new service and a spool with its own permissions.

Because the parts are separate, this proposal does not block it. The interface, the settings file
and the channel files all stay the same. Only the caller of `send` moves, from the agent's
process to the service.

## Decided, 2026-11-14

1. Routes and secrets live together in one private file, as proposed.
2. Added channel files live under `/usr/local` only.
3. Slack's `@here` is a setting, off unless the user sets it.
4. Exit status 1 means any routed channel failed.
5. The in-agent version is built first. The notifier service comes later.
6. Routing is by priority only.

## Build order

Each step stops for review before the next.

1. The shared settings loader, `nobby_harness.config`, with tests.
2. The channel contract, `nobby_harness.notify`, and the ntfy channel, shown to behave as
   `notify.sh` does today.
3. The Slack and Pushover channels.
4. `notify.sh` becomes an entry point that only calls the library; `--check` and `--test`.
