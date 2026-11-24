# Model access

Proposal. Not decided. Nothing in it is built.

How an agent reaches a model with no address and no key in its code, and how the person who runs
the machine sets that up. Written as what each person types and what they get.

Two people use it. The administrator sets up a model service once. An author writes an agent that
calls a model, with the client it already uses or with one line of the library.

## What the administrator types

    sudo nobby-model setup

It asks which service: a model server on this machine, a hosted one, or another address. It asks
for the key if the service has one, and which model to use when an agent names none, chosen from
the list the service itself gives. It stores the key as a private item, writes the service's
file, sends one request and prints the answer. A model server already listening on this machine
is offered first. At the end it prints the two lines an agent's unit needs.

    nobby-model list

    local    http://127.0.0.1:8080/v1      openai-chat   answers     some-local-model
    hosted   https://api.example.com/v1    openai-chat   no answer   some-model

    sudo nobby-model ask hosted "hello"

prints the model's answer. `--model ID` asks another model of the same service, which is how a
model released today is tried today.

## What a service's file holds

`/etc/nobby-agents/models/hosted.conf`, in the harness's one settings format:

    [service]
    form = openai-chat
    url = https://api.example.com/v1
    key = model-hosted
    model = some-model

`key` is the name of a private item, never the key. A service without a key has no `key` line.
`model` is the administrator's choice and is theirs to change. There is no list of models. The
package names no model, limit or price anywhere, so nothing in it goes out of date when a
provider ships a new one.

There are two forms, `openai-chat` and `anthropic-messages`, one file each in
`nobby_harness/forms/`. A service that speaks neither needs a new file there, and no other
change. An optional `[env]` section sets extra variables for a client that reads the usual ones
differently.

## What an agent's unit says

    ExecStart=/usr/libexec/nobby-agents-harness/sandbox --model hosted ... -- COMMAND
    LoadCredential=model-hosted:/etc/nobby-agents/private/model-hosted

The sandbox then gives the agent's command the variables the official clients of that form
already read: `OPENAI_BASE_URL` and `OPENAI_API_KEY`, or `ANTHROPIC_BASE_URL` and
`ANTHROPIC_API_KEY`. `--model` may be given more than once. Every service also gets variables
under its own name (`NOBBY_MODEL_HOSTED_URL`, `_KEY`, `_FORM`, `_MODEL`); the usual variables of
a form go to the first service of that form. `nobby-run-agent` does the same for a manual run.

## What an author writes

An agent that has its own client changes nothing:

    from openai import OpenAI
    client = OpenAI()        # the address and the key come from the unit

A new agent can use one line:

    from nobby_harness import model
    text = model.ask('Summarise this.', input=mail)
    text = model.ask('Sort this.', input=mail, service='local', model='another-model')

A shell script uses `nobby-model ask "Summarise this." < mail.txt`, which inside an agent reads
the same variables.

`ask` sends instructions and text and returns text. Each call is one telemetry record under the
step the agent is in: service, model, the tokens the service reports, how long, and why it
failed. A failure is one of a fixed set (no such service, no answer, timeout, refused, bad
reply), and its message says what to do. It never holds the key.

## What it does not do

- An agent can read the key it is granted: the key is in its environment. Keeping keys away from
  agents needs a gateway.
- A call an agent makes with its own client is not recorded by the harness.
- No names of your own for models beyond each service's one `model`, no usage across agents, no
  fallback to another model, no budgets, no caching. Those are a gateway's work. One is to be
  adopted as a shared service later, not written here.
- `claude_call` and `local_call` are not changed.

## Built in three parts, each usable when it lands

1. Service files, the two forms, `nobby-model list` and `ask`, `model.ask`.
2. `sandbox --model` and the same in `nobby-run-agent`.
3. `nobby-model setup`.

## Not verified

- That the official clients read those four variables is taken from their documentation on
  2026-11-24. Nothing here has run against one.
- Whether a given local server gives a list of its models. Where a service gives none, `setup`
  asks for the model's id.
