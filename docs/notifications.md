# Notifications: how an agent's alert reaches a person

Status: a design proposal, first drafted 2026-11-14. Nothing here is built. Today `notify.sh`
sends every alert to one ntfy topic.

## The problem

An alert that arrives and does not get the owner's attention is a failed alert. Which channel gets
attention differs by person, by phone and by how urgent the alert is. One hard-wired channel
cannot be right for everyone, and changing it today means changing code.

## The rule

The harness supplies mechanism. The user supplies policy.

- Agents say what happened and how urgent it is. They never name a channel.
- The user decides which channels each level of urgency goes to, in one file.
- No channel is on until the user's file turns it on.

## What does not change

The interface agents already use:

    notify.sh "title" "message" [priority 1-5]

Priority 3 is the default, 4 is high, 5 is urgent. Existing agents need no change.

## The settings file

One private item named `notify`, a root-only file like every other private item:

    /etc/nobby-agents/private/notify

It holds the routes and each channel's own settings:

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
- A channel section exists only for a channel the user uses. A route that names a channel with no
  section is a configuration error, reported on every send.
- Routing is by priority only. Routing by agent is left out on purpose and can be added later as
  `[routes.<agent>]` without changing this format.

### Why one file, and why it is private

A unit grants private items by name, and the sandbox shows an agent only the paths its unit lists.
If routes lived in one file and each channel's secret in its own item, adding a channel would mean
editing every alerting unit. With one item, a unit carries one line for good:

    LoadCredential=notify:/etc/nobby-agents/private/notify

After that, adding, removing or re-routing a channel is an edit to one file. No unit changes and
no release.

The cost: routes are not secret, and they sit in a file only root can read. That is accepted.

## Channels

Each channel is a small function: take title, message and priority, make one HTTPS request.

| Channel | Sends to | Priority becomes |
|---|---|---|
| `ntfy` | an ntfy topic URL | ntfy's own 1 to 5, unchanged |
| `slack` | a Slack incoming webhook | no native priority; the level is shown in the message text |
| `pushover` | the Pushover message API | Pushover's -2 to 2; at `emergency_from` and above, its emergency level, which repeats until acknowledged |

Pushover's emergency level needs a retry interval and an expiry. Both get settings with no
built-in value: the user must set them to use `emergency_from`. The exact API fields are to be
checked against Pushover's documentation before any code is written.

A new channel is one more function and one more section name. Email and a plain webhook are the
likely next two.

## Behavior

- **Fan-out.** An alert goes to every channel on its route. One channel failing does not stop the
  others.
- **Failures are recorded.** A failed send writes one line to standard error, which the unit's
  journal keeps: the channel, the title and the reason. Never a secret. Today a failed send is
  silent.
- **Exit status.** 0 when every routed channel accepted the alert, or the route is empty. 1 when
  any channel failed or the configuration is wrong. Agents may ignore it, as they do now.
- **A failed alert never fails the agent's work** unless the agent chooses to act on the exit
  status.
- **Time limit.** Each channel gets 20 seconds, as ntfy does today.

## Commands for a person

Run through `nobby-run-agent`, so they see exactly what an agent sees:

    notify.sh --check    parse the file, print the routes and channel names, secrets masked
    notify.sh --test     send one labeled test message to every configured channel

`--test` reports each channel's result. It is the answer to "would an alert reach me right now".

## Compatibility

- A unit that still grants only `ntfy-url`, with no `notify` item, behaves exactly as today.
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
larger change: a new service and a spool with its own permissions. This proposal does not block it.
The agent interface and the settings file stay the same; only who reads the file changes.

## Open questions

1. One private file for routes and secrets, as proposed, or routes in a readable file with a
   one-time edit of every unit to show it in the sandbox?
2. Should Slack mention the channel (`@here`) from some priority up, as a setting?
3. Is "any channel failed" the right meaning for exit status 1, or should it be "every channel
   failed"?
4. Build the notifier service first and skip the in-agent step?
