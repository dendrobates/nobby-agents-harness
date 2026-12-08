# The key proxy: design decisions

Why the key proxy is built the way it is. Decided by the maintainer 2026-12-01; built and
released in 0.8.1. The guide is `key-proxy.md`.

## Decided

| Question | Decision | Why |
|---|---|---|
| What comes first, holding keys or limiting hosts | Holding keys | A key an agent holds can be copied and used anywhere |
| How the proxy identifies an agent | A token for each agent, sent in place of the key, to a local port | The agent's own client needs no change but an address and a key |
| What is stored of a token | Its SHA-256. The token is shown once, or never when `give` passes it to the agent | The proxy's files give nobody a usable token |
| What a token authorizes | One agent and one model service | A token for one service cannot spend another's key |
| A second `give` | Replaces the agent's older tokens for that service | Old tokens do not accumulate |
| An agent that is removed | `nobby-agent remove` revokes its tokens before it removes anything, and removes nothing when it cannot | The proxy identifies an agent by its token alone, so a token that is not revoked would still be accepted after the agent is removed |
| A limit | A maximum number of requests a day for each agent, preserved across a restart | A stolen or runaway token spends a bounded amount |
| What counts | Every forwarded request, counted before it is forwarded. One the service answers with 404 or 405 is subtracted | An agent's client that probes for endpoints the service does not have would consume its daily limit. Requests the service refuses for another reason still count, so a faulty agent is stopped |
| A token's prefix | The prefix of keys of that kind, from a fixed list; nothing else of the key | Some agents select behavior by a key's prefix. Hermes Agent treats a bare `sk-ant-` key as a sign-in token |
| Agents the harness supports | One file each in `nobby_harness/agents`: the agent's own commands that set its address and its key | A new agent is a new file |

