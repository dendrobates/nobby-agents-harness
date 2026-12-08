# The key proxy: design decisions

Why the key proxy is built the way it is. Decided by the maintainer 2026-12-01; built and
released in 0.8.1. The guide is `key-proxy.md`.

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
| What counts | Every forwarded request, counted before it is forwarded. One the service answers 404 or 405 is subtracted | An agent's client that probes for endpoints the service does not have would consume its daily limit. Requests the service refuses for another reason still count, so a faulty agent is stopped |
| How a token begins | As keys of that kind begin, from a fixed list; nothing else of the key | Some agents go by how a key begins. Hermes Agent takes a bare `sk-ant-` key for a sign-in token |
| Agents the harness knows | One file each in `nobby_harness/agents`: the agent's own commands for its address and its key | A new agent is a new file |

