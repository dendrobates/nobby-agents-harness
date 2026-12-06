# Example agents

Two small agents that show what the harness is for, and one example shared service. To start an
agent of your own, `sudo nobby-agent new NAME` makes one that already runs (`docs/new-agent.md`);
these show what a finished one looks like.

| Example | What it shows |
|---|---|
| `watcher/` | The smallest useful agent: a shell script, no model, one private item, a timer. Everything it may see is in its unit file. |
| `gmail/` | Two agents that work together: a triage agent that calls a local model and Claude and holds a mail token, and a digest agent that reads only the first one's decision log. |
| `models/` | Three model services to copy and edit: a model server on this machine and two hosted ones. See `docs/model-access.md`. |
| `echo-service/` | A shared service: a declaration and a twenty-line program that runs outside the sandbox as its own user, and an agent that calls it. See `docs/writing-a-service.md`. |

What every example has in common:

- **An agent is a unit file plus code.** The unit says who it runs as, when, with which limits,
  which paths the sandbox adds back, and which private items it gets. There is no other place
  where an agent is granted anything.
- **The sandbox starts closed.** Inside it `/run`, `/home`, `/srv` and the harness's state and
  configuration roots are empty, and the agent sees only its own processes. The unit adds back
  what its agent needs, by path. The network is not limited: an agent reaches every localhost
  port. `docs/design/confinement-baseline.md` says what the sandbox does and does not prevent.
- **Code, state and configuration are separate.** Code is read-only at run time. State is under
  `/var/lib/nobby-agents/<agent>`. What the owner edits is under `/etc/nobby-agents/<agent>`.
  Agents find all three through `nobby_harness.paths`, never by a fixed path.
- **Secrets are private items.** One file each in `/etc/nobby-agents/private/` (root only). A
  unit grants an item by name with `LoadCredential=`; the agent reads it through
  `nobby_harness.settings` and cannot see an item it was not granted.
- **Model calls go through the library** (`nobby_harness.claude_call`, `nobby_harness.local_call`),
  which logs usage per agent and sends one span per call. The agent writes no telemetry code.
- **The owner's text is not code.** A prompt is a shipped template filled from a file the owner
  edits (`nobby_harness.prompt`), so an update never overwrites a voice or a name.

## Installing an example by hand

The examples are not installed as running agents by any package. To try one, as root, with the
`nobby-agents-harness` package installed (it creates the `nobby-agents` service user and the
state and configuration roots):

1. Copy the agent's code folder to `/usr/local/share/nobby-agents/<agent>/`.
2. Copy its `agent-*.service` and `agent-*.timer` files to `/etc/systemd/system/` and run
   `systemctl daemon-reload`.
3. Create the private items its unit names, in `/etc/nobby-agents/private/`, mode 600.
4. Follow the example's own README for its configuration.
5. Check what the agent will see before it runs:
   `nobby-run-agent <agent> -- /usr/libexec/nobby-agents-harness/sandbox-probe`
6. Run it once by hand (`systemctl start agent-<agent>.service`), read its journal, then enable
   its timer.

The example service has steps of its own, in `echo-service/README.md`.

An agent meant for other people would be its own package that installs under `/usr/share` and
`/usr/lib/systemd/system`; `/usr/local` and `/etc/systemd/system` are where an administrator
puts things by hand.
