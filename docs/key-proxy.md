# The key proxy: an agent asks a model without holding its key

Decided by the maintainer 2026-12-01. Built, in 0.8.1, not released.

An agent granted a model service with `--model` holds that service's key (`model-access.md`). The
key proxy holds the key in the agent's place. The agent's own client is pointed at the proxy and
given a token; the proxy puts the real key in and sends the request on.

## What its owner types

    sudo nobby-keys setup anthropic deepseek --cap 200     which model services it holds the keys of
    sudo systemctl enable --now nobby-key-proxy.service
    sudo nobby-keys give AGENT SERVICE --as KIND           make a token and give it to the agent itself
    sudo nobby-keys token AGENT SERVICE                    make a token and show it once, for any agent
    sudo nobby-keys revoke AGENT                           take its tokens away, at once
    nobby-keys list                                        each agent's requests today, by service

    sudo nobby-agent adopt NAME ... --keys SERVICE --as KIND -- COMMAND

## What it is

`nobby-key-proxy.service`, running as its own user, listening on 127.0.0.1. It gets the keys as
private items of its unit. A request for `/SERVICE/...` with a token it gave is sent to that
service's own address, under that address's path, with the service's key.

## Decided

| Question | Decision | Why |
|---|---|---|
| What comes first, holding keys or limiting hosts | Holding keys | A key an agent holds can be copied and used anywhere |
| How an agent is known to the proxy | A token for each agent, sent in place of the key, to a local port | The agent's own client needs no change but an address and a key |
| What is kept of a token | Its SHA-256. The token is shown once, or never when `give` hands it to the agent | The proxy's files give nobody a usable token |
| What a token is good for | One agent and one model service | A token for one service cannot spend another's key |
| A second `give` | Replaces the agent's older tokens for that service | Old tokens do not pile up |
| An agent that is removed | `nobby-agent remove` takes its tokens away before it removes anything, and removes nothing when it cannot | The proxy knows an agent by its token alone, so a token left behind would be answered after the agent is gone |
| A limit | A most number of requests a day for each agent, kept across a restart | A stolen or runaway token spends a bounded amount |
| What counts | Every request sent on, counted before it is sent. One the service answers 404 or 405 is taken off again | An agent's client that tries addresses the service has not would use its day up. Requests the service refuses for another reason still count, so a faulty agent is stopped |
| How a token begins | As keys of that kind begin, from a fixed list; nothing else of the key | Some agents go by how a key begins. Hermes Agent takes a bare `sk-ant-` key for a sign-in token |
| Agents the harness knows | One file each in `nobby_harness/agents`: the agent's own commands for its address and its key | A new agent is a new file |

## What it refuses

A request with no token or a token it did not give; one for another model service than the token
was made for; one for a service it does not serve; one past the agent's limit for the day; one
larger than 32 MB; one more than the agent may have under way at once. Nothing is sent on for
any of these.

## What one agent can take from the others

Every agent that holds a token asks through this one service, so it is kept from being used up.

- An agent may have 16 requests under way at once (`requests` in `/etc/nobby-agents/key-proxy.conf`).
  One more is refused at once and is not counted against its day.
- The proxy holds 256 connections at once (`connections`). One more is refused at once.
- The head of a request, which carries the token, has a minute to arrive from the moment the
  connection is made, however it is sent. A connection whose head has not arrived by then is
  ended. Before the head is here the proxy does not know which agent asks.
- A connection carries one request and is closed after its answer.
- The body of a request is sent on as it arrives and is never held whole. An agent that sends
  its body a little at a time holds one of its own requests and no other agent's.
- A request gives its length once, with Content-Length. One sent in pieces (Transfer-Encoding),
  or with two lengths, is refused.
- Whose a token is and what it is good for are read from the tokens file in one reading.

`nobby-keys setup` keeps `requests` and `connections` when they were written in by hand.

## What it writes

One line for each request: the agent, the model service, the path, the status, the sizes and the
time. Never a key, a token, a header or any content. `nobby-keys list` counts those lines.

## What it does not prevent

- The agent spending the key through the proxy, up to its limit.
- A program that runs as the same user as the agent reading the agent's token.
- An agent whose network is open going round the proxy to any host (`private-network.md`).
- A key the agent held before it was given a token is still in the agent's files. It has to be
  changed where it was made.
- The limit counts requests. It does not count tokens or money.
- Requests to an address the service has not are not limited. Each still writes a line.
- A program on this machine holding connections whose request it does not send, up to the
  proxy's number of them, a minute each, and making them again. Who asks is known only by the
  token, which comes with the request.

## Proven

In a virtual machine, from the built package, against the real services:

- OpenClaw 2026.11.12 on Anthropic and Hermes Agent 0.23.5 on DeepSeek, each given its token by
  `nobby-keys give` and by `adopt --keys`, did their five kinds of work through the proxy.
- A request without a token, and the real key offered as a token, were refused.
- An agent past its limit was refused until the limit was raised.
- No key and no token appears in the proxy's lines.

By `tests/test_key_proxy.py` and `tests/test_keys_cli.py`, with stand-ins: every refusal, a
token taken away refused at the next request, a token for one service refused at another, the
count kept across a restart, and that no key or token is in any message.

On 2026-12-03, in the same virtual machine, from a built package of each change, with two
stand-in agents that each held a token and a stand-in model service on the machine that could
be made slow to answer. Each was shown to go wrong on the build before the change.

- 12 requests at once from one agent, each with a body of 30 MiB, arrived whole, and the proxy
  used 28 MiB. On the build before, the proxy was killed at its memory limit, no body arrived,
  and the other agent had no model for about 20 seconds.
- Of 20 requests at once from one agent to the slow service, 16 were under way and 4 were
  refused with 429. The other agent was answered meanwhile.
- Of 300 connections that sent nothing, 256 were held and the rest refused at once. One that
  sent nothing was dropped after a minute. A request head sent a byte every five seconds was
  ended after 70 seconds; on the build before, it was still held after 80.
- A request sent in pieces was answered 400 and was not sent on. On the build before, it was
  sent on without its body.
- An agent named `day` was answered. On the build before, its connection was ended with no
  answer.
- When the model service's answer broke off after it had begun, one answer was begun on the
  connection. On the build before, a second one, 502, was begun inside the first.
- Of two requests on one connection, the first was answered and the connection closed.
- Hermes Agent's five kinds of work, its model asked through the proxy at DeepSeek with one
  request for each connection: 23 requests, each answered 200.
- On the last build, `nobby-keys give` for OpenClaw on Anthropic and for Hermes Agent on
  DeepSeek, each while it ran: each got a new token, and the one it had was taken away. Then
  each did its five kinds of work with that token, one request for each connection: 18 requests
  of OpenClaw and 22 of Hermes Agent, each answered 200.

By `tests/test_key_proxy.py`, with a stand-in for the tokens file changing between two readings:
whose a token is and what it is good for come from one reading.

## Not proven

- Any agent but the two named, and any provider but the two named.
- A person typing `nobby-keys token` and giving an agent its token by hand.
- The tokens file changing between two readings on a machine. The time between them is too
  short to hit on purpose; the offline test stands in for it.

## Not built

- `--keys` is for an agent that stays up. An agent that runs and finishes is given a token by hand.
- Hermes Agent takes its token as an argument of its own command, where other programs of the
  same user could read it while the command runs.
- A request that ends because the agent hung up is listed with the service's failures.
