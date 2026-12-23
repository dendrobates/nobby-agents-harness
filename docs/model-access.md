# Model access: `nobby model`, model service files and `nobby_harness.model`

A model service is a named model API endpoint that the owner configures once: its URL, API
type, API key and default model. An agent unit names the model services the agent may call.
The agent's code contains no URL and no API key: its own OpenAI or Anthropic client reads
them from the environment, or it calls `nobby_harness.model.ask`.

Test record: `trials/model-access.md`.

## Configure a model service: `nobby model add`

    sudo nobby model add

    Which model service?
      1  the model server found on this machine at http://127.0.0.1:8080/v1
      2  anthropic: Anthropic's API
      3  openai: OpenAI's API
      4  another address
    Choice [1]:

- A model server found on the host is the first choice.
- The command prompts for a name, the URL, the API key if the service has one, and the
  default model, chosen from the list the service returns.
- It validates the key against the service, stores it as a secret readable only by root,
  writes the service file, sends one test request, and prints the two unit lines an agent
  needs.
- Nothing is written until every prompt is answered. An existing service is replaced only
  after a `y`.

## List and test: `nobby model list`, `nobby model ask`

    sudo nobby model list

    local    http://127.0.0.1:8080/v1      openai-chat   responds    some-local-model
    hosted   https://api.example.com/v1    openai-chat   no response   some-model

    sudo nobby model ask hosted "hello"

| Command | Effect |
|---|---|
| `list` | Checks that each service responds and accepts its key. Sends no prompt |
| `ask SERVICE PROMPT` | Prints the completion |
| `ask --model ID` | Uses another model of the same service |

## Grant a model service to an agent

Two lines in the agent unit:

    ExecStart=/usr/libexec/nobby-agents-harness/sandbox --model hosted ... -- COMMAND
    LoadCredential=model-hosted:/etc/nobby-agents/private/model-hosted

`nobby new` and `nobby adopt` write them. `--model` is repeatable.

## Agent code

An agent with an OpenAI or Anthropic client needs no change. `libexec/sandbox` sets the
environment variables those clients read:

    from openai import OpenAI
    client = OpenAI()        # the address and the key come from the unit

With the library:

    from nobby_harness import model
    text = model.ask('Summarise this.', input=mail)
    text = model.ask('Sort this.', input=mail, service='local', model='another-model')

From a shell: `nobby-agent ask --input mail.txt "Summarise this."`. `--input -` reads
standard input.

A failed call raises `model.Error` with one error type:

| Error type |
|---|
| `no_service`, `bad_settings`, `no_model`, `no_key` |
| `no_answer`, `timeout`, `refused`, `redirect` |
| `http_<status>`, `bad_reply` |

The exception message never contains the API key. HTTP redirects are not followed, so the
key is sent only to the URL in the service file.

At most 16 MiB of a response are read. A longer response raises `bad_reply`.

## Environment variables set by `libexec/sandbox`

| Variable | Value |
|---|---|
| `OPENAI_BASE_URL`, `OPENAI_API_KEY` | The first granted `openai-chat` service |
| `ANTHROPIC_BASE_URL`, `ANTHROPIC_API_KEY` | The first granted `anthropic-messages` service |
| `NOBBY_MODEL` | The name of the first granted service |
| `NOBBY_MODEL_<NAME>_URL`, `_KEY`, `_API`, `_MODEL` | Each granted service |

- For a service with no key, the key variable is `none`, because the clients exit at start
  without one.
- A variable that the unit sets with `Environment=` is not overwritten.

## Model service file

`/etc/nobby-agents/models/hosted.conf`:

    [service]
    api = openai-chat
    url = https://api.example.com/v1
    key = model-hosted
    model = some-model

    [request]
    max_tokens = 4096

| Key or section | Meaning |
|---|---|
| `api` | `openai-chat` or `anthropic-messages` |
| `url` | The service's base URL |
| `key` | The name of a secret, never the key. Omitted for a service with no key |
| `model` | The default model |
| `[request]` | Fields added to every request body as written. `anthropic-messages` requires `max_tokens` |
| `[headers]`, optional | Replaces the API type's default headers |
| `[env]`, optional | Extra environment variables for a client that reads other names |

`{key}`, `{url}` and `{model}` are substituted in `[headers]` and `[env]`.

- The package ships no list of models, limits or prices.
- A file written by hand is equivalent to one written by `nobby model add`.
- A new provider is a template file in `/usr/share/nobby-agents-harness/models`.
- A new API type is one file in `nobby_harness/apis/`.

## Telemetry

Each `model.ask` call sends one span: service, API type, model, token counts, duration, and
the error type on failure. The prompt and the completion are not sent. A call made with the
agent's own client sends no span.

## Threats not mitigated

- The agent reading the API key it is granted. The key is in the agent's environment and in
  the environment of every process it starts. `nobby-key-proxy.service` holds the key
  outside the agent (`key-proxy.md`).

## Not implemented

Usage totals across agents, a fallback model, budgets, caching.

## Test coverage

- Offline, against mock model services: both API types, every error type, and that no API
  key appears in an exception message or a span.
- On one machine, against a local model server with no key: `add`, `list`, `ask`,
  `model.ask` in the sandbox, and an agent's own client reading the environment variables.
- The official `openai` and `anthropic` Python clients, against a mock.

Not tested: a service with an API key on a physical machine; `anthropic-messages` against a
real service; either API type against a hosted service; clients in other languages.
