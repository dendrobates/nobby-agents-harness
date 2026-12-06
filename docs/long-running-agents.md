# Long-running agents

Some agents do not run and exit. They start, listen and keep running: the OpenClaw gateway
and the Hermes Agent gateway are two. `nobby-agent adopt --stays-up` gives a long-running
agent a systemd unit that keeps it running in the sandbox, restarts it when it exits, and lets
it shut down cleanly. It changes nothing in the agent.

A scheduled agent, one that runs on a timer and exits, is covered in `existing-agent.md`.

## Before you adopt

- Get the command that starts the agent from its existing unit.
- Stop that unit: `systemctl --user stop UNIT` for a user service, `sudo systemctl stop UNIT`
  for a system service. Disable it if it would start again at login or boot.
- `adopt` leaves the old service in place. Remove it once the new one works.

## Adopt it

    sudo nobby-agent adopt openclaw --stays-up -- /home/someone/oc/node_modules/.bin/openclaw gateway --port 18789

`adopt` asks the same questions as for any existing agent (`existing-agent.md`), plus the
memory limit. It shows the unit, asks `Write it? [y/N]`, writes it and starts the agent.
After three seconds it reports whether the agent is still running. If it is not, `adopt`
stops it so systemd does not restart it in a loop, and prints how to find the cause.

Options for a long-running agent:

| Option | What it does |
|---|---|
| `--stays-up` | Marks the agent as long-running. Without it, `adopt` asks. |
| `--memory SIZE` | Memory limit, as systemd writes it. Default `2G`. |
| `--groups NAME` | For an agent that manages control groups of its own. It starts in the group `NAME`. |
| `--keys SERVICE --as KIND` | After it starts, replaces its model key with a key proxy token (`key-proxy.md`). `KIND` is `openclaw` or `hermes`. |
| `--limited`, `--open` | Limits its network to a host list, or leaves it open. Default limited (`private-network.md`). |

## What the unit does

- Starts the agent in the sandbox and keeps it running. There is no timer.
- Restarts it five seconds after it exits, for any reason. Only a stop keeps it down.
- On a stop, signals the agent and gives it 90 seconds to shut down before killing it.
- Applies the memory limit.
- Does not start at boot until you enable it.

## Day to day

    sudo systemctl enable --now agent-openclaw.service     start now and at boot
    sudo journalctl -u agent-openclaw.service -f           follow its log
    sudo nobby-agent run openclaw                          restart it and follow its log
    sudo nobby-agent in openclaw -- COMMAND                run a command inside its sandbox
    sudo nobby-agent see openclaw                          what it can read, write and reach
    sudo nobby-agent remove openclaw                       stop it and remove the unit

Use `nobby-agent in` for the agent's own commands: status, settings, installing a plugin.
Run from your own shell they cannot find the agent, because it is in another namespace.
Root and the agent's own user can run it. A command run this way is not held by the unit's
memory limit or its network limit.

## OpenClaw

    sudo nobby-agent adopt openclaw --stays-up --groups gateway --memory 4G --in-place --no-model --open -- \
        /home/someone/oc/node_modules/.bin/openclaw gateway --port 18789

- **Memory: use 4G.** The 2G default is too little. It used up to 2.7 GB in testing.
- **`--groups gateway`** lets OpenClaw isolate the processes it starts. Without it OpenClaw
  reports that isolation as unavailable.
- **Browser:** set OpenClaw's `browser.noSandbox` to `true`. The browser's own sandbox
  cannot start inside the harness's sandbox. The browser then runs inside the harness's
  sandbox only, so a page that takes over the browser can reach what the agent can reach.
- **Home folder permissions:** OpenClaw refuses to start when its home, or a folder above
  it, is writable by its group or by everyone. It says what to change.
- **Limited network:** add `--as openclaw`. The harness then points OpenClaw's browser at
  the egress proxy and allows it DNS, which it needs.

## Hermes Agent

- **Memory:** the 2G default is enough. It used up to 0.6 GB in testing.
- **Grants:** its installer puts the code inside the folder it writes to. Give the code
  folder as read-only and the folder around it as writable.
- **Browser:** works with no setting changed.
- **Its self-check** reports a missing link in the home folder, which is empty in the sandbox.

## Limits

- Every port on 127.0.0.1 is reachable by every agent, limited or not. The unit does not
  restrict the port the agent listens on.
- A command under `/snap/bin` does not work with `adopt` (issue #18).
- `--keys` is only for a long-running agent.
- `nobby-agent new` does not create a long-running agent.
- `adopt` does not install the agent, Node or Python.

## Tested

With OpenClaw 2026.11.12 and Hermes Agent 0.23.5 on Ubuntu 26.04, in a virtual machine and
on one real machine: adoption, five kinds of work each, restart after a kill, a clean stop,
the agent's own commands through `nobby-agent in`, and removal. Not tested: a messaging
channel, an agent updating itself, and OpenClaw's browser with its own sandbox on.

The dated runs are in `trials/openclaw-hermes.md`.
