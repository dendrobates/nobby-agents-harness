# Notifications: `nobby-agent notify`, `nobby_harness.notify` and the `notify` secret

An agent sends a notification with a title, a message and a priority from 1 to 5. The
owner's routes map each priority to channels. The package ships three channels: `ntfy`,
`slack` and `pushover`. An agent never names a channel.

Design decisions: `design/notifications.md`.

## Configure routes and channels

One secret, `/etc/nobby-agents/private/notify`, readable only by root:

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

| Section | Content |
|---|---|
| `[routes]` | A priority, 1 to 5, and its list of channels. A priority with no line uses `default`. An empty list sends nothing |
| Any other section | One channel's settings |

A channel with no section in this file is disabled.

Grant the secret to each agent that sends notifications, with one line in its unit:

    LoadCredential=notify:/etc/nobby-agents/private/notify

A later change of channels or routes is an edit to this one file. No unit changes.

## Send a notification

    nobby-agent notify "title" "message" 4

    from nobby_harness import notify
    notify.send('title', 'message', priority=4)

Priority: 3 is the default, 4 is high, 5 is urgent.

## Validate and test

| Command | Effect |
|---|---|
| `sudo nobby check` | Validates the file, among its other checks |
| `sudo nobby notify test` | Sends a labeled test notification to every configured channel |
| `sudo nobby run NAME -- /usr/libexec/nobby-agents-harness/notify.sh --check` | In the agent's sandbox: validates the file and prints the routes with secrets masked |
| `sudo nobby run NAME -- /usr/libexec/nobby-agents-harness/notify.sh --test` | In the agent's sandbox: sends a labeled test to every configured channel and prints each result |

## Channels

| Channel | Destination | Priority mapping | Optional setting |
|---|---|---|---|
| `ntfy` | An ntfy topic URL | ntfy's 1 to 5 | None |
| `slack` | A Slack incoming webhook | Printed in the message text | `mention_from = 5` adds `@here` at that priority and above |
| `pushover` | The Pushover API | Pushover's -2 to 2 | `emergency_from = 5` uses Pushover's emergency priority, which repeats until acknowledged |

## Delivery behavior

- A notification is sent to every channel on its route. A failure on one channel does not
  stop the others.
- A failed send writes one journald entry: channel, title, reason. No secret.
- Exit status: 0 when every channel accepted the notification; 1 when any channel failed or
  the file is invalid.
- A failed notification does not fail the agent unless the agent checks the exit status.
- `Environment=NOBBY_NOTIFY=off` in the unit disables sending.

## Add a channel

A channel is one Python file named after the channel, in
`/usr/local/lib/nobby-agents-harness/channels/`, writable only by root:

    SETTINGS = {'url': 'required secret'}

    def send(title, message, priority, settings):
        ...

Code in that directory runs in the process of every agent that sends notifications.

## Threats not mitigated

- Every agent that sends notifications holds the channel secrets. An agent that can read the
  ntfy topic URL can read every notification sent to that topic.

## Not implemented

- Quiet hours, de-duplication and rate limits.
- Tracking of whether a person read a notification.
