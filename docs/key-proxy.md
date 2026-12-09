# Key proxy: `nobby-key-proxy.service` and `nobby keys`

`nobby-key-proxy.service` (the key proxy) holds the API key of a model service. An agent
holds a per-agent token. The agent's HTTP client sends its requests to the key proxy with
the token; the key proxy replaces the token with the API key and forwards the request to the
model service.

Without the key proxy, an agent granted a model service with `--model` has the API key in
its environment (`model-access.md`).

| | API key in the agent | Token |
|---|---|---|
| Accepted by | The provider, from any host | `nobby-key-proxy.service` only |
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

| Form | For | Effect |
|---|---|---|
| `sudo nobby keys grant AGENT SERVICE` | A running OpenClaw or Hermes Agent | Creates the token. Writes the key proxy's address and the token into the agent's settings with the agent's own commands. Restarts the agent. Does not print the token. Revokes the agent's earlier tokens for SERVICE |
| `sudo nobby keys grant AGENT SERVICE --show` | Any other agent | Prints the token once, and the address for the agent's client. The owner writes both into the agent's settings. Earlier tokens stay valid until revoked |

- The agent's kind is read from its unit, where `nobby adopt --kind KIND` writes it. For an
  agent adopted before 0.8.2, pass `--kind openclaw` or `--kind hermes` once.
- `nobby adopt --keys SERVICE --kind KIND` issues the token at adoption.
- The form without `--show`, and `adopt --keys`, require a long-running agent. For a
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

- No token, or a token the key proxy did not issue.
- A token issued for another model service.
- A request beyond the agent's daily limit.
- More than 16 requests in progress from one agent.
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
| Connections in total | 256 | `connections` |
| Time to send the request line and headers | 60 s | None |

The per-agent limit keeps one agent from using the total for all agents.

## journald entries

One entry per request: agent, model service, path, status, sizes and time. No API key,
token, header or body.

## Threats not mitigated

- The agent using the API key through the key proxy, up to its daily limit.
- A process running as the agent's Unix user reading the agent's token.
- An agent with no egress allowlist connecting to any host directly, without the key proxy
  (`private-network.md`).
- A local process holding connections open without sending a request, up to the connection
  total, for 60 s each.

## Test coverage

Run in one virtual machine, from the built package, against the real services: OpenClaw
2026.11.12 with Anthropic, and Hermes Agent 0.23.5 with DeepSeek.

- Both agents completed model calls through the key proxy.
- A request with no token was rejected.
- A request with the real API key in place of a token was rejected.
- A request beyond the daily limit was rejected.

Not tested: any other agent or provider, and a token issued with
`nobby keys grant --show`.
