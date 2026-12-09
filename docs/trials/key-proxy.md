# The key proxy: trial record

The dated runs behind `key-proxy.md`: what was tested, on what, and what was not. The text
below is as it was written at the time of each run.

## Test results

In a virtual machine, from the built package, against the real services:

- OpenClaw 2026.11.12 on Anthropic and Hermes Agent 0.23.5 on DeepSeek, each given its token by
  `nobby-keys give` and by `adopt --keys`, did their five kinds of work through the proxy.
- A request without a token, and the real key offered as a token, were refused.
- An agent past its limit was refused until the limit was raised.
- No key and no token appears in the proxy's lines.

By `tests/test_key_proxy.py` and `tests/test_keys_cli.py`, with mocks: every refusal, a
token taken away refused at the next request, a token for one service refused at another, the
count kept across a restart, and that no key or token is in any message.

On 2026-12-03, in the same virtual machine, from a built package of each change, with two
mock agents that each held a token and a mock model service on the machine that could
be made slow to answer. Each was shown to go wrong on the build before the change.

- 12 requests at once from one agent, each with a body of 30 MiB, arrived whole, and the proxy
  used 28 MiB. On the build before, the proxy was killed at its memory limit, no body arrived,
  and the other agent had no model for about 20 seconds.
- Of 20 requests at once from one agent to the slow service, 16 were under way and 4 were
  refused with 429. The other agent was answered meanwhile.
- Of 300 connections that sent nothing, 256 were held and the rest refused at once. One that
  sent nothing was dropped after a minute. A request head sent a byte every five seconds was
  ended after 70 seconds; on the build before, it was still held after 80.
- A request sent in pieces was answered 400 and was not forwarded. On the build before, it was
  forwarded without its body.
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

By `tests/test_key_proxy.py`, with a mock for the tokens file changing between two readings:
whose a token is and what it is good for come from one reading.

## Test coverage

- Any agent but the two named, and any provider but the two named.
- A person typing `nobby-keys token` and giving an agent its token by hand.
- The tokens file changing between two readings on a machine. The time between them is too
  short to hit on purpose; the offline test stands in for it.

## Not implemented

- `--keys` is for an agent that stays up. An agent that runs and finishes is given a token by hand.
- Hermes Agent takes its token as an argument of its own command, where other programs of the
  same user could read it while the command runs.
- A request that ends because the agent hung up is listed with the service's failures.
