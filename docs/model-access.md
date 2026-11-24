# Model access

Decided by the maintainer 2026-11-24. Part 1 of three is built: service files, the two forms,
`nobby-model list` and `ask`, and `model.ask`. The sandbox option and `nobby-model setup` are
not. Each heading below says which part it belongs to.

How an agent reaches a model with no address and no key in its code, and how the person who runs
the machine sets that up. Written as what each person types and what they get.

Two people use it. The administrator sets up a model service once. An author writes an agent that
calls a model, with the client it already uses or with one line of the library.

## What the administrator types

Not built (part 3). Until it is, a service's file is written by hand; `examples/models/` has
three to copy.

    sudo nobby-model setup

It asks which service: a model server on this machine, a hosted one, or another address. It asks
for the key if the service has one, and which model to use when an agent names none, chosen from
the list the service itself gives. It stores the key as a private item, writes the service's
file, sends one request and prints the answer. A model server already listening on this machine
is offered first. At the end it prints the two lines an agent's unit needs.

Built (part 1):

    sudo nobby-model list

    local    http://127.0.0.1:8080/v1      openai-chat   answers     some-local-model
    hosted   https://api.example.com/v1    openai-chat   no answer   some-model

"answers" means the address replied and did not refuse the key. No model is asked anything. The
other words are "refused the key", "no answer", "redirects", "key not readable" and "key is
empty". `sudo` because a key is a private item, and only root reads the store.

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

    [request]
    max_tokens = 4096

`key` is the name of a private item, never the key. A service without a key has no `key` line.
`model` is the administrator's choice and is theirs to change. There is no list of models. The
package names no model, limit or price anywhere, so nothing in it goes out of date when a
provider ships a new one.

What is under `[request]` is sent with every request to the service, as written: whatever its
model needs or the administrator wants. The harness does not read it.

There are two forms, `openai-chat` and `anthropic-messages`, one file each in
`nobby_harness/forms/`. A service that speaks neither needs a new file there, and no other
change. `anthropic-messages` takes no request without `max_tokens`, and the right number depends
on the model, so it is written under `[request]`; a file without it is refused before anything
is sent. An optional `[env]` section sets extra variables for a client that reads the usual ones
differently; it is read and checked now and used by part 2.

## What an agent's unit says

Today (part 1), for an agent that uses `model.ask` or `nobby-model ask`: the folder of service
files added back read-only, and the key.

    ExecStart=/usr/libexec/nobby-agents-harness/sandbox --ro /etc/nobby-agents/models ... -- COMMAND
    LoadCredential=model-hosted:/etc/nobby-agents/private/model-hosted
    Environment=NOBBY_MODEL=hosted

`NOBBY_MODEL` is needed only when there is more than one service and the agent names none.

Not built (part 2), and what lets an agent's own client work unchanged:

    ExecStart=/usr/libexec/nobby-agents-harness/sandbox --model hosted ... -- COMMAND
    LoadCredential=model-hosted:/etc/nobby-agents/private/model-hosted

The sandbox then gives the agent's command the variables the official clients of that form
already read: `OPENAI_BASE_URL` and `OPENAI_API_KEY`, or `ANTHROPIC_BASE_URL` and
`ANTHROPIC_API_KEY`. `--model` may be given more than once. Every service also gets variables
under its own name (`NOBBY_MODEL_HOSTED_URL`, `_KEY`, `_FORM`, `_MODEL`); the usual variables of
a form go to the first service of that form. `nobby-run-agent` does the same for a manual run.

## What an author writes

An agent that has its own client changes nothing (part 2, not built):

    from openai import OpenAI
    client = OpenAI()        # the address and the key come from the unit

A new agent can use one line (part 1, built):

    from nobby_harness import model
    text = model.ask('Summarise this.', input=mail)
    text = model.ask('Sort this.', input=mail, service='local', model='another-model')

A shell script uses `nobby-model ask --input mail.txt "Summarise this."`. `--input -` reads
standard input, which is read only when asked for.

`ask` sends instructions and text and returns text. Without `input` the first argument is the
whole question. Each call is one telemetry record under the step the agent is in: service, form,
model, the tokens the service reports, how long, and for a failure its type. Neither the text
nor the answer is recorded.

A failure raises `model.Error`. Its type is one of a fixed set: `no_service`, `bad_settings`,
`no_model`, `no_key`, `no_answer`, `timeout`, `refused`, `redirect`, `http_<status>`,
`bad_reply`. Its message says what to do, and carries the service's own words for an error, cut
short. It never holds the key. A redirect is not followed, so a key goes to no address the file
does not name.

## What it does not do

- An agent can read the key it is granted: the key is in its environment. Keeping keys away from
  agents needs a gateway.
- A call an agent makes with its own client is not recorded by the harness.
- No names of your own for models beyond each service's one `model`, no usage across agents, no
  fallback to another model, no budgets, no caching. Those are a gateway's work. One is to be
  adopted as a shared service later, not written here.
- `claude_call` and `local_call` are not changed.

## Built in three parts, each usable when it lands

1. Service files, the two forms, `nobby-model list` and `ask`, `model.ask`. Built.
2. `sandbox --model` and the same in `nobby-run-agent`.
3. `nobby-model setup`.

## Proven, and not

Proven for part 1, by `tests/test_model.py`, against stand-ins for a model service started by
the tests on the machine's own address: what each form sends and reads, which service a call
means, every failure type, that a key is in no message and no telemetry record, that a redirect
is not followed, and that a new form is a new file.

Shown on one machine, from a checkout, 2026-11-24, against a model server running there that
speaks `openai-chat` and has no key: `nobby-model list` reported "answers"; `nobby-model ask`
printed a model's answer, with and without `--input -`; a model the server does not have was
answered with the server's own words and status 1; and `model.ask` gave an answer from inside
the sandbox, with only the folder of service files added back.

That run also found a fault, now fixed: `ask` read standard input whenever it was not a
terminal, and so waited for ever under a caller that left standard input open. It is read only
with `--input -`.

Not verified:

- A service with a key, on a real machine: every run with a key was against a stand-in.
- `anthropic-messages` against any real service.
- Either form against a hosted service. The example files for hosted services have not been
  tried.
- That the official clients read those four variables is taken from their documentation on
  2026-11-24. Nothing here has run against one.
- Whether a given local server gives a list of its models. Where a service gives none, `setup`
  asks for the model's id.
