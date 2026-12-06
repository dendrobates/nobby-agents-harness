# Telemetry

Every run of an agent is one trace. The harness sends spans in OpenTelemetry format, with
the GenAI attribute names, so any OTLP backend can show what an agent did, which models
it called, how many tokens it used and what failed.

## You need a collector

Spans are sent to an OpenTelemetry Collector on this machine, at
`http://127.0.0.1:4318/v1/traces`. The harness does not install one. With no collector,
spans are dropped and the agent runs normally.

The harness sends no API key, so it cannot send straight to a hosted backend that needs
one. Run a collector on the machine and let it forward to your backend with the key. The
key then stays outside every agent (issue #23).

## What is recorded without any code

- A model call made through the library: `model.ask`, and the older `claude_call` and
  `local_call`. One span each, with the agent, model, provider, token counts, duration
  and outcome.
- A root span for the run, sent when the process exits normally.

A call an agent makes with its own client is not recorded.

## Record your own steps

In Python:

    from nobby_harness import otel

    with otel.step('triage', messages=14) as s:    # duration, and whether it raised
        ...
        s.set(kept=3)
    otel.note('skipped', reason='nothing-new')     # one event

In a shell script, or any other language:

    nobby-telemetry step triage messages=14 -- ./triage.sh
    nobby-telemetry note skipped reason=nothing-new

`step` runs the command and records its duration and exit status. Anything the command
records itself is nested under that step. `step` exits with the command's own status.
`note` always exits 0: telemetry never stops an agent.

## Say what kind of work a step is

A step is a plain span. It is in the run's trace. A backend's view of an agent's run, such as
a GenAI timeline, shows the run and its model calls and leaves a plain step out.

To have a step shown there, name its operation:

    with otel.step('mailbox', operation='retrieval'):
        ...

    nobby-telemetry step mailbox operation=retrieval -- ./fetch.sh

The step is then sent with `gen_ai.operation.name`, and the span is named
`retrieval mailbox`. The OpenTelemetry GenAI conventions name these operations: `chat`,
`create_agent`, `embeddings`, `execute_tool`, `generate_content`, `invoke_agent`,
`invoke_workflow`, `retrieval`, `text_completion`. Another name is sent as you gave it. A value
that is not lower-case letters, `_` and `.`, or is longer than 64 characters, is not used, and
the step stays a plain span.

The harness never chooses an operation for a step. A note has none.

## One run, one trace

systemd gives every process of a run the same invocation id, and the harness uses it as
the trace id. A Python agent and every `nobby-telemetry` command in the same run land in
one trace, with nothing to set up. The same id finds the run's log:

    journalctl _SYSTEMD_INVOCATION_ID=<trace id>

Outside systemd, each process starts its own trace.

## What is never sent

- No prompt, no model reply and no free text from the harness.
- A failure is a fixed class in `error.type`, such as `timeout`, `auth` or `http_429`.
  Never a message.
- A step that raises sends the exception's class name, never its text.
- The model a service says answered is sent only when it reads as a model's name. A model
  server can report the path of the file it loaded; a path is left out.

The values you pass to `step` and `note` are sent as you gave them. What goes in them is
your choice. Text longer than 256 characters is cut.

## Settings

Set these in the agent's unit with `Environment=`.

| Variable | What it does |
|---|---|
| `NOBBY_AGENT` | The agent's name on every span. `nobby-agent` sets it. |
| `NOBBY_OTEL=off` | Send nothing. |
| `NOBBY_OTEL_ENDPOINT` | A full URL to send spans to. |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | The standard variable. `/v1/traces` is added. |
| `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` | The standard variable, used as given. |
| `NOBBY_OTEL_SERVICE`, `OTEL_SERVICE_NAME` | The service name. Default `agents`. |

Only OTLP over HTTP with JSON is spoken. A gRPC endpoint is skipped.

## Limits

- Sending never raises and waits at most two seconds.
- If the process is killed by a signal, the root span is lost. The other spans still
  share the trace id.
- The spans come from the agent's own process, so they are the agent's word. Records
  made outside the agent are the key proxy's and the egress proxy's logs
  (`key-proxy.md`, `private-network.md`). Spans from both proxies are proposed (issue #13).

## Tested

Offline tests: `tests/test_telemetry.py`. On one machine, run from a checkout as a user
unit: one run of an agent was one trace, and the trace id found the run's journal.

Not tested: a system unit, a run through the sandbox, and Ubuntu 24.04.
