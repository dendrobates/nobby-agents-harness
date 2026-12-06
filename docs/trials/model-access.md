# Model access: trial record

The dated runs behind `model-access.md`: how it was built, what was tested, on what, and what
was not. The text below is as it was written at the time of each run. Decided by the
maintainer 2026-11-24; released in 0.6.0.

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
