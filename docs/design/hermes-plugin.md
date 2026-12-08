# Hermes Agent plugin: design decisions

A plugin that gives an adopted Hermes Agent telemetry through Hermes Agent's own plugin
interface (issue #12). Decided by the maintainer 2026-12-04 and 2026-12-06. It is a feature of
0.8.2. The plugin is built and sends telemetry from a read-only directory. The package installs
it, and `nobby telemetry on AGENT` puts it into an agent. `nobby adopt --kind hermes` offers
it, and `nobby remove` takes it out. The dated runs are in
`trials/hermes-plugin.md`.

Changed on 2026-12-06, after the first decisions:

- The plugin in 0.8.2 is telemetry. Approvals and notifications through it come later (#34).
  The two decisions about approvals below stand and are not built.
- The command is `nobby telemetry on AGENT` and `off`, from the design of the whole command
  line (`commands.md`). It replaces `nobby-agent plugin NAME`, and there is no `--ask` yet.
  Other commands are named here as that design names them.

## What it is

An adopted Hermes Agent gets the sandbox, the unit, the key proxy and the limited network with
no change to it. It does not get telemetry, approvals or notifications, because those are
reached through the harness's library and Hermes Agent does not call it.

Hermes Agent loads plugins from a directory of its own: a directory with `plugin.yaml` and
`__init__.py`, with hooks at the start and end of a session, before and after each tool call,
and before and after each model call. The harness's plugin is one such directory. Nothing in
Hermes Agent's code is changed.

- Telemetry: a span for each turn, tool call and model call, with the ids, status, duration
  and token counts the hooks carry. No content. Hermes Agent's hook for the end of a session
  fires at the end of every turn, so the span is a turn.
- Approvals: before a tool call the owner named, the plugin asks through the harness's
  approvals, and refuses the call unless the owner said yes.
- Notifications: the plugin sends the owner a notification through the harness's channels.

## Decided

| Question | Decision | Why |
|---|---|---|
| How a call waits for a person's answer | The plugin asks, waits about 20 seconds, then refuses with the request's id. The same call made again after a yes goes through, and a yes is used once | Hermes Agent gives a hook 30 seconds unless its own settings say more. This is how the harness's approvals already work, and it changes nothing in Hermes Agent's settings. Every request is in `nobby-approve` beside every other agent's |
| Which tool calls ask | The owner names the tools that ask; the rest run. With none named, nothing asks. No list is shipped | A shipped list is policy and goes out of date as tools are added and renamed. Asking for every tool stops a new agent at its first call |
| What one trace is | One trace for each Hermes Agent conversation. Every span carries the systemd invocation id as an attribute | A long-running agent serves many conversations; one trace for its whole run has no end. The invocation id finds the journal and the harness's own records for that start of the agent |
| Whether `adopt` puts the plugin in | `nobby adopt --kind hermes` asks. Enter and `--yes` take yes. `--no-telemetry` declines | The plugin changes the agent's own files, so the owner is told when it happens. With no tool named it cannot stop the agent |
| The command | `nobby telemetry on AGENT` puts the plugin in, mounts it read-only and enables it. `nobby telemetry off AGENT` takes it out. First decided as `nobby-agent plugin NAME` with `--ask` and `--remove` | The command is named for what the owner gets, and the harness knows the agent's kind (`commands.md`) |
| The plugin's directory | Read-only to the agent: the harness copies the plugin in and the agent's unit mounts that directory read-only | An agent that can write the directory can change the plugin to approve everything while it still shows as enabled and still sends telemetry |

## What it does not prevent

The plugin runs inside the agent. What it records is the agent's word, and what it asks is
cooperative.

- The agent can turn the plugin off in its own settings. Its spans then stop, and
  `nobby show AGENT` says it is not enabled.
- A command run with `nobby exec` is outside the read-only mount, as it is outside the
  network limit.
- The copy does not follow a package upgrade. `nobby telemetry on AGENT` is run again after
  one, and `nobby show AGENT` says when the copy is older than the package's.

The controls an agent cannot turn off are the sandbox, the key proxy and the limited network.

## What changes elsewhere

- `nobby_harness.otel` makes its trace id once for each process. The plugin passes one for each
  conversation.
- `nobby remove AGENT` takes the plugin out and disables it in Hermes Agent's settings, or
  says that it could not.
- `nobby show AGENT` says whether the plugin is in and whether it is enabled.

## Shown before this note

The comment on issue #12: with Hermes Agent 0.23.5 under the harness in one virtual machine, a
hook refused a terminal call and the call did not run; a hook that did not answer in 30 seconds
was taken as a refusal; Hermes Agent loaded the plugin without a restart.

## Not known

- Whether the hooks hold across Hermes Agent versions. One version was tried.
- Refusing a tool other than the terminal.
- How the rules file says "the rest run" for one agent.
- Where the agent's kind is kept, for `nobby telemetry on AGENT` to read. `commands.md` says it
  is given once, at `adopt`, and kept with the agent.
- What Hermes Agent's own OTLP export sends.
- Which of Hermes Agent's hooks fires when a turn is cut off by a stop. Today such a turn's
  span is never sent, and its model calls and tool calls name a parent that no span has (#33).

Step 1 answered two that were here: Hermes Agent works with a plugin directory it cannot write,
and the harness's library loads inside Hermes Agent's own Python (`trials/hermes-plugin.md`).

## Order of work

1. The plugin with telemetry only, in a read-only directory, shown in the trial machine. Built.
2. The command, `adopt`, `remove` and `show`, and the package installing the plugin. This is
   step 3 of the command line's own order of work (`commands.md`).

Approvals were step 2 and are later (#34).

Each step stops for review.
