# Keep model keys out of agents

An agent granted a model service with `--model` holds that service's key
(`model-access.md`). The key proxy holds the key instead. The agent's client is pointed at
the proxy and given a token. The proxy adds the real key and forwards the request.

A key an agent holds can be copied and used anywhere. A token works only through the
proxy, for one model service, up to a daily limit, until you revoke it.

## Set it up

    sudo nobby keys add anthropic deepseek --cap 200
    sudo systemctl enable --now nobby-key-proxy.service

Each name is a model service you already set up (`nobby model list`). `--cap` is the
number of requests each agent may make per day. `add` starts nothing itself.

## Give an agent a token

For OpenClaw or Hermes Agent, while the agent runs:

    sudo nobby keys grant AGENT SERVICE

The harness creates the token, sets the agent's own address and key settings with the
agent's own commands, and restarts it. The token is never shown. The agent's older tokens
for that service are revoked. The agent's kind is read from its unit, where
`nobby adopt --kind KIND` wrote it. For an agent adopted before 0.8.2, add `--kind openclaw`
or `--kind hermes` once. `nobby adopt --keys SERVICE --kind KIND` does the same at adoption.

For any other agent:

    sudo nobby keys grant AGENT SERVICE --show

This prints the token once, with the address to give the agent's client. You put both in
the agent's settings yourself. Older tokens stay valid until you revoke them.

## Revoke, and see usage

    sudo nobby keys revoke AGENT        revoke all its tokens; the next request is refused
    sudo nobby keys list                each agent's requests today, by service and result

`nobby remove` revokes an agent's tokens before it removes anything.

## After you give a token

The key the agent held before is still in its files. Rotate that key with the provider.
Until you do, the agent, or anything that read its files, can still use it directly.

## What the proxy refuses

- No token, or a token it did not issue.
- A token used for a different model service.
- A request past the agent's daily limit.
- More than 16 requests in progress from one agent.
- A body larger than 32 MB.
- A request with `Transfer-Encoding`, or with two different `Content-Length` values.
- A request with a header line folded over more than one line.
- A path containing `.` or `..`, however it is encoded.

Nothing is forwarded for any of these.

## What counts against the daily limit

Every forwarded request, except one the service answers with 404 or 405. A client that
probes for endpoints does not consume its daily limit. Requests the service rejects for other
reasons still count.

## Capacity

- 16 requests in progress per agent, and 256 connections in total. Both are settings in
  `/etc/nobby-agents/key-proxy.conf`: `requests` and `connections`.
- A connection has one minute to send its request line and headers.
- One agent cannot use up the proxy for the others.

## What it logs

One line per request, to the journal: the agent, the model service, the path, the status,
the sizes and the time. Never a key, a token, a header or content.

## What it does not prevent

- The agent spending the key through the proxy, up to its limit.
- A program running as the same user as the agent reading the agent's token.
- An agent with an open network bypassing the proxy and calling any host directly
  (`private-network.md`).
- The limit counts requests. It does not count tokens or money.
- A local program holding connections open without sending a request, up to the proxy's
  total, one minute each.

## Limits

- `grant` without `--show`, and `adopt --keys`, are for a long-running agent. A scheduled agent gets its
  token with `nobby keys grant --show`.
- Hermes Agent takes its token as an argument of its own command. Other programs of the
  same user can read it while that command runs.

## Tested

With OpenClaw 2026.11.12 on Anthropic and Hermes Agent 0.23.5 on DeepSeek, in one virtual
machine, from the built package, against the real services: both did their work through
the proxy, a missing token and the real key offered as a token were refused, and an agent
past its limit was refused.

Not tested: any other agent or provider, and a token given by hand with `nobby keys grant --show`.

Why it is built this way: `design/key-proxy.md`. The dated runs: `trials/key-proxy.md`.
