# Notifications

An agent says what happened and how urgent it is. The owner decides where it goes. Three
channels ship with the harness: ntfy, Slack and Pushover.

## Set it up

Create one secret, `/etc/nobby-agents/private/notify`, readable only by root:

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

- `[routes]` maps a priority, 1 to 5, to a list of channels. A priority with no line uses
  `default`. An empty route sends nothing.
- Every other section holds one channel's settings.
- No channel is on until this file turns it on.

Grant the secret to each agent that sends notifications, with one line in its unit:

    LoadCredential=notify:/etc/nobby-agents/private/notify

After that, adding or re-routing a channel is an edit to the one file. No unit changes.

## Send a notification

From a shell script:

    nobby-agent notify "title" "message" 4

From Python:

    from nobby_harness import notify
    notify.send('title', 'message', priority=4)

Priority 3 is the default, 4 is high, 5 is urgent. An agent never names a channel.

## Check it

As the owner:

    sudo nobby check
    sudo nobby notify test

`check` validates the file among its other checks. `notify test` sends a labeled test to
every configured channel.

To see what one agent sees, run the helper the way the agent runs:

    sudo nobby run NAME -- /usr/libexec/nobby-agents-harness/notify.sh --check
    sudo nobby run NAME -- /usr/libexec/nobby-agents-harness/notify.sh --test

`--check` validates the file and prints the routes with secrets masked. `--test` sends a
labeled test to every configured channel and reports each result.

## Channels

| Channel | Sends to | Priority |
|---|---|---|
| `ntfy` | an ntfy topic URL | ntfy's own 1 to 5 |
| `slack` | a Slack incoming webhook | shown in the message text. `mention_from = 5` adds `@here` from that priority up. |
| `pushover` | the Pushover API | Pushover's -2 to 2. `emergency_from = 5` uses its emergency level, which repeats until acknowledged. |

## How it behaves

- A notification goes to every channel on its route. One failing channel does not stop
  the others.
- A failed send writes one line to the journal: the channel, the title and the reason.
  Never a secret.
- Exit status 0 when every channel accepted it, 1 when any failed or the file is wrong.
- A failed notification never fails the agent's work unless the agent checks the status.
- `NOBBY_NOTIFY=off` in the unit sends nothing.

## Add a channel

A channel is one Python file named after it, in
`/usr/local/lib/nobby-agents-harness/channels/`, writable only by root:

    SETTINGS = {'url': 'required secret'}

    def send(title, message, priority, settings):
        ...

Code there runs inside every agent that sends notifications.

## What it does not prevent

- **Every agent that sends notifications holds the channel secrets.** An agent that can
  read the ntfy topic can read every notification sent to it.
- No quiet hours, de-duplication or rate limits. The channels' own apps do those.
- Nothing tracks whether a person saw a notification.

Why it is built this way: `design/notifications.md`.
