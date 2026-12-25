# Key proxy: `nobby-key-proxy.service` and `nobby keys`

`nobby-key-proxy.service` (the key proxy) holds the API key of a model service. An agent
holds a per-agent token. The agent's HTTP client sends its requests to the key proxy with
the token; the key proxy replaces the token with the API key and forwards the request to the
model service.

The key proxy serves an agent's own systemd unit only. It reads the unit of each caller from
the kernel when the connection is accepted (`design/agent-identity.md`), and a request must
carry a token of the agent whose unit sent it. A program started from a shell is in no
agent's unit and is refused, also with a valid token. Run it inside the agent:

    sudo nobby exec AGENT -- COMMAND

Without the key proxy, an agent granted a model service with `--model` has the API key in
its environment (`model-access.md`).

| | API key in the agent | Token |
|---|---|---|
| Accepted by | The provider, from any host | `nobby-key-proxy.service` only, from the unit of its agent only |
| Scope | Everything the key permits | One model service |
| Limit | The provider's | A daily request count per agent |
| Revoked by | Rotating the key at the provider | `sudo nobby keys revoke AGENT` |

Design decisions: `design/key-proxy.md`. Test record: `trials/key-proxy.md`.

## Enable the key proxy

    sudo nobby keys add anthropic deepseek --cap 200
    sudo systemctl enable --now nobby-key-proxy.service

- Each argument of `add` is the name of an existing model service (`nobby model list`).
- `--cap N`: the maximum number of requests per agent per day.
- `add` does not start the unit.

## Issue a token: `nobby keys grant`

The agent's own commands are run in a transient unit with the agent's user, sandbox and
environment (`design/agent-configuration.md`, decision 16). The token reaches the command
through a pipe: it is not in that unit's properties or in the journal. Hermes Agent's own
command takes the token as an argument, so while that command runs the token is in the
machine's process list, which every user of the machine reads. The command is the agent's
program: the token it is given is the agent's own, and what it prints is not evidence
(`threat-model.md`).

| Form | For | Effect |
|---|---|---|
| `sudo nobby keys grant AGENT SERVICE` | An OpenClaw or Hermes Agent, running or not | Creates the token. Writes the key proxy's address and the token into the agent's settings with the agent's own commands. Restarts the agent. Does not print the token. Revokes the agent's earlier tokens for SERVICE |
| `sudo nobby keys grant AGENT SERVICE --show` | Any other agent | Prints the token once, and the address for the agent's client. The owner writes both into the agent's settings. Earlier tokens stay valid until revoked |

- The agent's kind is read from its unit, where `nobby adopt --kind KIND` writes it. For an
  agent adopted before 0.8.2, pass `--kind openclaw` or `--kind hermes` once.
- `nobby adopt --keys SERVICE --kind KIND` issues the token at adoption.
- The form without `--show`, and `adopt --keys`, require a daemon agent. For a
  scheduled agent use `--show`.
- Hermes Agent receives its token as a command-line argument. Other processes of the same
  Unix user can read it while that command runs.

## Revoke tokens and list usage

    sudo nobby keys revoke AGENT
    sudo nobby keys list

- `revoke` revokes every token of AGENT. Its next request is rejected.
- `list` prints each agent's requests today, by model service and result.
- `nobby remove` revokes an agent's tokens before it removes anything else.

## Rotate the API key the agent held

After a token is issued, the API key the agent held before is still in the agent's files.
Until the owner rotates that key at the provider, the agent and any process that read its
files can use it directly.

## Requests the key proxy rejects

Nothing is forwarded for any of these:

- A connection from a process that is in no agent's unit, or from the unit of an agent that
  has no token. It is answered 403 when it is accepted, before a request is read.
- No token, or a token the key proxy did not issue.
- A token issued to another agent than the one whose unit sent the request. The journald
  entry names both agents.
- A token issued for another model service.
- A request beyond the agent's daily limit.
- More than 16 requests in progress from one agent, or more than 32 connections.
- A body larger than 32 MB.
- A `Transfer-Encoding` header, or two different `Content-Length` values.
- A folded header line.
- A path with a `.` or `..` segment, in any encoding.

## Daily limit accounting

Every forwarded request counts, except one the model service answers with 404 or 405.
Requests the model service rejects with any other status count. The limit counts requests,
not model tokens and not cost.

## Capacity

| Limit | Default | Setting in `/etc/nobby-agents/key-proxy.conf` |
|---|---|---|
| Requests in progress per agent | 16 | `requests` |
| Connections per agent | 32 | `agent_connections` |
| Connections in total | 256 | `connections`, at most 21,834 with the unit's `LimitNOFILE=65536` |
| Connections turned away before a request is read that are read from, so that the caller receives its answer | 16, for 1 second in all each. One more is answered and closed at once. None of them counts in the total | None |
| Connections waiting to be accepted | 128 | None |
| Time to send the request line and headers | 60 s | None |

- The per-agent limits keep one agent from using the total for all agents. A connection is
  counted for its agent from the moment it is accepted, and until its response is written.
- Measured with a mock model service that answers at once, in one virtual machine with 4
  CPUs: about 1,100 requests per second in total, from 1 client, from 16, and from 64 in four
  agents (`trials/agent-identity.md`). The key proxy is one process and uses one CPU. With a
  real model service the service's response time and rate limit set the rate.
- A package upgrade does not restart the key proxy. It runs the earlier release's code, and
  accepts a token from any sender, until `sudo systemctl restart nobby-key-proxy.service`.
- Requests held in progress, measured with a mock model service that answers after 10 s:
  1,000 and 2,000 at once were all answered, with a memory peak of 96 MB and 181 MB, about
  90 KB for each. `MemoryMax=256M` of the unit is reached near 2,800
  (`trials/agent-identity.md`). To serve more, raise `connections` and, past 2,800,
  `MemoryMax=` in a drop-in.
- A request in progress holds two open files. A `connections` value that needs more open
  files than the unit's `LimitNOFILE=` allows is refused when the service starts, with exit
  status 2 and the largest value it can serve.
- When the key proxy cannot determine the unit of a connection of its own at start, it exits
  with status 4, and the unit is `failed` and is not restarted.

## journald entries

One entry per request: agent, model service, path, status, sizes and time. No API key,
token, header or body. The agent is the one whose unit sent the request. Connections refused
before a request is read are counted in one entry for each agent, reason and unit, at most
every 10 s. `nobby keys list` and `sudo nobby check` print the counts.

## Span of each request

Specification: `design/proxy-spans.md`. Attributes: `telemetry.md`.

`nobby-key-proxy.service` sends one span for each request of an agent unit to
`nobby-telemetry-proxy.service`, with `nobby.source=harness`. `nobby telemetry show AGENT`
prints it with `sent by the key proxy`.

- The span has the agent, the model service, the method, the path without its query, the
  status and the sizes. No API key, token, header or body.
- A request the key proxy refused after reading it has a span with status `error` and
  `nobby.key_proxy.refused=true`: at most 16 for each agent in 10 s. A connection refused
  before a request is read has none.
- When the service is stopped, each request in progress has its span sent with
  `nobby.end=service-stopped`.

- For a model call the key proxy reads these fields of the response as it relays it: the
  token counts, the model, the response ID and the finish reason. It stores no other part of
  the response and reads nothing of the request body.
- To read nothing of a model service's responses, add a line to `[key-proxy]` in
  `/etc/nobby-agents/key-proxy.conf` and restart the service:

      usage_off = SERVICE ...

  Each name must be in `services`. The span is still sent, without those fields.
- An agent unit with `Environment=NOBBY_OTEL=off` has no span. One with `NOBBY_OTEL=harness` has it.
- No limit of the key proxy reads spans. The daily limit counts requests in the key proxy.
- `traceparent`, `tracestate` and `baggage` request headers are not forwarded to the model
  service. A valid `traceparent` sets the trace and the parent of the span.

## Threats not mitigated

- The agent using the API key through the key proxy, up to its daily limit.
- A defect in the reader of responses (`nobby_harness/usage.py`): it parses bytes that a
  model service sent, in the process that holds the API keys. It keeps at most 256 bytes of
  a value and never the response whole. `usage_off` turns it off for a model service.
- A model service stating token counts that are false: the span has what the response
  states.
- A process that runs inside the agent's unit using the agent's token: it is the agent. A
  process outside that unit that reads the token cannot use it.
- An agent with no egress allowlist connecting to any host directly, without the key proxy
  (`private-network.md`).
- An agent holding its own connections open without sending a request, up to its limit of
  32, for 60 s each.

## Test coverage

Run in one virtual machine, from the built package, against the real services: OpenClaw
2026.11.12 with Anthropic, and Hermes Agent 0.23.5 with DeepSeek.

- Both agents completed model calls through the key proxy.
- A request with no token was rejected.
- A request with the real API key in place of a token was rejected.
- A request beyond the daily limit was rejected.

Run on 2026-12-12 in two virtual machines, Ubuntu 26.04.1 and Ubuntu 26.10, against a mock
model service (`trials/agent-identity.md`):

- A token issued with `nobby keys grant --show`, from its agent's unit, from another agent's
  unit, from `sudo nobby run`, from a shell and from a system unit that is no agent's.
- The limit of connections for each agent, and the rates and memory under "Capacity".
- A token issued by release 0.8.3, after an upgrade of the package.

Not tested: any other agent or provider with a real model service.
