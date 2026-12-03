# Model access

Decided by the maintainer 2026-11-24. All three parts are built: service files, the two forms,
`nobby-model list` and `ask`, and `model.ask`; the sandbox option that lets an agent's own
client work unchanged; and `nobby-model setup`. In 0.6.0.

How an agent reaches a model with no address and no key in its code, and how the person who runs
the machine sets that up. Written as what each person types and what they get.

Two people use it. The administrator sets up a model service once. An author writes an agent that
calls a model, with the client it already uses or with one line of the library.

## What the administrator types

    sudo nobby-model setup

    Which model service?
      1  the model server found on this machine at http://127.0.0.1:8080/v1
      2  anthropic: Anthropic's API
      3  openai: OpenAI's API
      4  another address
    Choice [1]:

It asks which service, a name for it, its address, its key if it has one, and which model to ask
when an agent names none, chosen from the list the service itself gives. A model server found
listening on this machine is offered first, so that pressing Enter sets it up. A key is tried at
once and asked for again when the service refuses it. Then it stores the key as a private item
only root can read, writes the service's file, sends one short request if allowed to, prints the
answer, and prints the two lines an agent's unit needs.

Nothing is written until every question about the service is answered. A service there is
already is replaced only on a yes. A request that fails leaves the service set up and says how
to try again.

The choices after the first are templates: one file each, in the format of a service's file, in
`/usr/share/nobby-agents-harness/models`. The package ships three, the ones in
`examples/models/`. A template for another service is a new file there. A file written by hand
in `/etc/nobby-agents/models` does all that `setup` does.

Then:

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
is sent.

Two optional sections, for a service or a client that differs from the usual:

    [headers]
    anthropic-version = 2023-06-01
    x-api-key = {key}

    [env]
    anthropic_auth_token = {key}

`[headers]` are sent with every request in place of the form's own of the same name. A form has
a version, and the version decides what a request may hold: `anthropic-messages` sends the
version that was current on 2026-11-24 and the key as a bearer token, which is what that form's
documentation and official client gave on that day. A service that is to stay on another
version, or a gateway that reads the key from the older header, says so here. `[env]` sets extra
variables for an agent whose client reads the usual ones differently; a name is written in lower
case and set in upper case. In both, `{key}` stands for the key, and in `[env]` `{url}` and
`{model}` stand for the service's own.

## What an agent's unit says

Two lines: the service named to the sandbox, and its key granted.

    ExecStart=/usr/libexec/nobby-agents-harness/sandbox --model hosted ... -- COMMAND
    LoadCredential=model-hosted:/etc/nobby-agents/private/model-hosted

The sandbox then does two things for the agent's command.

It adds that service's file back read-only, that one file and nothing else of the configuration
root, so `model.ask` and `nobby-model ask` find the service.

It sets the variables the official clients of the service's form already read: `OPENAI_BASE_URL`
and `OPENAI_API_KEY`, or `ANTHROPIC_BASE_URL` and `ANTHROPIC_API_KEY`. So an agent that has its
own client finds the service with no change to the agent. `--model` may be given more than once.
Every service also gets variables under its own name (`NOBBY_MODEL_HOSTED_URL`, `_KEY`, `_FORM`,
`_MODEL`); the usual variables of a form go to the first service of that form, and `NOBBY_MODEL`
names the first service. A service without a key gives the word `none` for the usual key
variable, because a client refuses to start without one. A variable the unit set itself is left
as the unit set it. What the file has under `[env]` is set last.

The key the agent gets is the one the unit granted, and only that: the sandbox never takes a key
from the store, whoever the unit runs as. The agent does not start when the service's file is
wrong or its key was not granted. The key is exported to the command and is on no command line.

`nobby-run-agent` passes `--model` on like every other sandbox option, so a manual run is the
same. A unit that does not name a service gets no file and no variable.

## What an author writes

An agent that has its own client changes nothing:

    from openai import OpenAI
    client = OpenAI()        # the address and the key come from the unit

A new agent can use one line:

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

- An agent can read the key it is granted: the key is in its environment, and in the environment
  of every command the agent starts. The key proxy keeps a key away from an agent (`key-proxy.md`,
  in 0.8.1): the agent is given a token of its own in place of the key.
- A call an agent makes with its own client is not recorded by the harness.
- No names of your own for models beyond each service's one `model`, no usage across agents, no
  fallback to another model, no budgets, no caching. Those are a gateway's work. One is to be
  adopted as a shared service later, not written here.
- `claude_call` and `local_call` are not changed.

## Built in three parts, each usable when it is built

1. Service files, the two forms, `nobby-model list` and `ask`, `model.ask`. Built.
2. `sandbox --model` and the same in `nobby-run-agent`. Built.
3. `nobby-model setup`. Built.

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

On the same machine, for part 2: the sandbox run with `--model` gave its command the variables
and that service's file alone; a request made with only the usual variables was answered by the
model server; and `nobby-model ask`, naming no service, was answered too. Run by systemd as a
transient user unit with a `LoadCredential` line, the command had the key the unit granted and
was answered; the same unit without that line did not start, and said which line it needs.

On the same machine, for part 3: `setup`, given Enter at every question but the model, found
the model server, listed the models it offers, wrote the file, sent one request and printed the
model's answer; `list` then showed the service answering. Its answers came on a pipe, in a
configuration folder made for the run.

Proven for part 3 by the tests, against stand-ins: each kind of choice, that a refused key is
asked for again, that a key is stored with a mode only its owner reads and is never shown, that
ending early writes nothing, that an existing service is replaced only on a yes, and that a
request which is declined is not sent.

On the same machine, with the 0.6.0 packages installed, as root: `setup`, typed at a terminal,
offered the model server found there first, wrote the service's file, and `list` showed it
answering. An agent made by `nobby-agent new`, whose unit names that service to the sandbox, was
run as a transient system unit with the unit's settings, as the service user, and printed the
model's answer. The probe run the same way showed, of the configuration root, the agent's own
settings folder and that one service's file, and no private item.

Shown apart from that machine, for part 2: the official Python clients, `openai` 3.59.0 and
`anthropic` 2.13.0, made with no arguments in an environment holding the variables
`model.environment` works out, sent their requests to a stand-in at the address in the service's
file, with the key from the private item. The same run showed what the `anthropic` client sends
today, a bearer token and version 2026-10-21, which is what the form here now sends. An earlier
draft of the form sent the older key header and version.

Proven by the tests, with the real sandbox where bwrap runs: what `--model` sets and adds back,
that nothing is given without it, that the agent does not start on a missing service or a key
that was not granted, that a key is never taken from the store for it, and that the key is on no
command line.

The first run on that machine also found a fault, now fixed: `ask` read standard input whenever
it was not a terminal, and so waited for ever under a caller that left standard input open. It
is read only with `--input -`.

Not verified:

- A service with a key, on a real machine: every run with a key was against a stand-in.
- `anthropic-messages` against any real service. What it sends follows that form's documentation
  and its official client as they were on 2026-11-24.
- Either form against a hosted service. The example files for hosted services have not been
  tried.
- A unit with `--model` started by systemd itself, by `systemctl start` or a timer: the run as a
  system unit was a transient one, made by `nobby-run-agent` from the unit's settings.
- What the sandbox says when the library is not installed: the one test of it is skipped on a
  machine that has the library.
- Clients in other languages, and other versions of the two Python clients.
- `setup` with a real key or against a hosted service, and so that a key is not shown as it is
  typed: the service set up at a terminal had no key.
- Which ports model servers other than the one tried listen on. `setup` looks at four, and a
  server on another is reached through "another address".
