# Model access

An agent reaches a model with no address and no key in its code. The owner sets up a
model service once. An agent uses it with the client it already has, or with one line of
the harness library.

## Set up a model service

    sudo nobby-model setup

    Which model service?
      1  the model server found on this machine at http://127.0.0.1:8080/v1
      2  anthropic: Anthropic's API
      3  openai: OpenAI's API
      4  another address
    Choice [1]:

It asks for a name, the address, the key if there is one, and the default model, chosen
from the list the service returns. A model server on this machine is offered first. A key
is tested at once. `setup` stores the key as a secret only root can read, writes the
service file, sends one test request and prints the two lines an agent's unit needs.

Nothing is written until every question is answered. An existing service is replaced only
on a yes.

    sudo nobby-model list

    local    http://127.0.0.1:8080/v1      openai-chat   answers     some-local-model
    hosted   https://api.example.com/v1    openai-chat   no answer   some-model

    sudo nobby-model ask hosted "hello"

`list` checks that each service replies and accepts the key. It sends no prompt. `ask`
prints a model's reply. `--model ID` uses another model of the same service, which is how
you try a model released today.

## Give an agent a model

Two lines in the agent's unit:

    ExecStart=/usr/libexec/nobby-agents-harness/sandbox --model hosted ... -- COMMAND
    LoadCredential=model-hosted:/etc/nobby-agents/private/model-hosted

`nobby-agent new` and `nobby-agent adopt` write these for you. `--model` can be given
more than once.

## In the agent's code

An agent with its own client changes nothing. The sandbox sets the variables the OpenAI
and Anthropic clients already read:

    from openai import OpenAI
    client = OpenAI()        # the address and the key come from the unit

A new agent can use the library:

    from nobby_harness import model
    text = model.ask('Summarise this.', input=mail)
    text = model.ask('Sort this.', input=mail, service='local', model='another-model')

A shell script uses `nobby-model ask --input mail.txt "Summarise this."`. `--input -`
reads standard input.

A failed call raises `model.Error` with a fixed type: `no_service`, `bad_settings`,
`no_model`, `no_key`, `no_answer`, `timeout`, `refused`, `redirect`, `http_<status>` or
`bad_reply`. The message says what to do and never contains the key. Redirects are not
followed, so a key is never sent to an address the service file does not name.

## Environment variables

- `OPENAI_BASE_URL` and `OPENAI_API_KEY`, or `ANTHROPIC_BASE_URL` and
  `ANTHROPIC_API_KEY`, for the first service of each form.
- `NOBBY_MODEL`: the name of the first service.
- `NOBBY_MODEL_<NAME>_URL`, `_KEY`, `_FORM` and `_MODEL` for every service.
- A service with no key gives `none` as the key, because clients refuse to start without
  one.
- A variable the unit sets itself is left alone.

## The service file

`/etc/nobby-agents/models/hosted.conf`:

    [service]
    form = openai-chat
    url = https://api.example.com/v1
    key = model-hosted
    model = some-model

    [request]
    max_tokens = 4096

- `form` is `openai-chat` or `anthropic-messages`.
- `key` is the name of a secret, never the key itself. Leave it out for a service with
  no key.
- `model` is the default. The harness ships no list of models, limits or prices, so
  nothing goes out of date when a provider releases a model.
- `[request]` is sent with every request as written. `anthropic-messages` requires
  `max_tokens` here.

Two optional sections: `[headers]` replaces a form's own headers, and `[env]` sets extra
variables for a client that reads different ones. `{key}`, `{url}` and `{model}` are
substituted.

A file written by hand does everything `setup` does. A new provider is a template file in
`/usr/share/nobby-agents-harness/models`. A new protocol is one file in
`nobby_harness/forms/`.

## Telemetry

Each `model.ask` call is one telemetry record: service, form, model, token counts,
duration, and the error type on failure. The prompt and the reply are not recorded.

A call an agent makes with its own client is not recorded by the harness.

## What it does not prevent

- **The agent can read the key it is granted.** The key is in its environment and in the
  environment of every command it starts. To keep the key from the agent, use the key
  proxy (`key-proxy.md`).
- No usage totals across agents, no fallback model, no budgets, no caching.

## Tested

- Offline tests against stand-in model services: both forms, every error type, and that
  no key appears in a message or a telemetry record.
- On one machine, against a local model server with no key: `setup`, `list`, `ask`,
  `model.ask` inside the sandbox, and an agent's own client finding the service.
- The official `openai` and `anthropic` Python clients, against a stand-in.

Not tested: a service with a key on a real machine, `anthropic-messages` against a real
service, either form against a hosted service, and clients in other languages.

The dated runs are in `trials/model-access.md`.
