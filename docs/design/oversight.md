# Oversight: a record of each agent's activity (proposal)

Status: a design proposal, first drafted 2026-11-10. Only the part marked "built" exists.
Everything else here is direction, open to change.

Since this was written: the per-agent manifest and the model broker were removed from the
project's direction on 2026-11-24. Where the text names them, read "not planned". The key proxy
(`key-proxy.md`) now keeps a model key out of an agent.

## Problem statement

An agent's behavior is not fixed by its code or its prompt. The same agent on the same input can
take a different path tomorrow. Its owner still has to answer three questions:

1. What is it doing in production?
2. Has its behavior changed?
3. When an outcome is wrong, what happened and what do I do now?

The inputs and outputs that would answer these often hold private data, and that data must not
leave the machine because someone wanted a trace.

Forcing every agent back to deterministic behavior is not the answer. It does not scale, and it
gives up the reason for using an agent. Some things must be deterministic in the end, and those
belong in code. For the rest, every run is recorded, totals are checked when it ends, and
behavior that departs from the agent's usual is reported.

## Design rule

The harness supplies mechanism. The owner supplies policy.

- The harness never refuses to run an agent and never judges a configuration.
- Every capability beyond basic telemetry is off until the owner's policy turns it on.
- No thresholds, retention periods, sample rates or access rules are built in. Where a default
  cannot be avoided, the default is off.
- An agent author writes no oversight code. Capabilities are switched on in policy, not in the
  agent.
- Oversight is modular, and its complexity stays hidden from an owner who does not need it.

## Layers: core, modules, policy

### 1. Core: telemetry, always on

Built (`nobby_harness.otel`, `claude_call`, `local_call`):

- one trace per run, one span per model call, following the OpenTelemetry GenAI conventions
- agent name, conversation id, operation, provider, requested and responding model
- token counts, duration, turns, finish reasons, outcome, and an enumerated error type
- no content: no prompt text, no model output, no tool arguments, no tool results, and no free
  text copied from a child process. An error is an enumerated type (`timeout`, `auth`, `bad_output`), never
  a message. The message stays in the local usage log.
- the export endpoint and service name follow the standard `OTEL_*` environment variables, so any OTLP
  backend works
- for Claude Code children, its own telemetry is switched on and joined to the run's trace;
  what content a child may export is set per unit and defaults to structure only

Proposed:

- tool name and accept or reject for each tool call, for model runtimes that report them
- which oversight modules and which policy version were active for the run, as a fact in
  telemetry and not a warning
- one way for an agent to add its own facts to the run (a decision, a category, a count, an
  amount, a reference to an input). Values are typed: enum, number, boolean, or a reference.
  This is the evidence stream every module reads.

### 2. Modules: mechanisms, each off by default

Proposed. Each module reads the evidence stream. Agent code never calls a module. A module can
be used alone unless a dependency is stated.

| Module | What it does | Needs |
|---|---|---|
| recorder | Keeps each run's full inputs, outputs and tool calls in a local store with restricted, logged access. The trace holds a reference, not the content. Private data stays private through access control, not through absence. | |
| invariants | Checks rules over the evidence on every run. Hard rules may never be broken. Soft rules may be broken if the run recovers within a stated window. | |
| reconciliation | The run declares what should be true at close (totals, counts). The harness computes the same figures from recorded actions and reports any difference. Balancing is arithmetic; it does not need the agent to be deterministic. | |
| drift | Builds a baseline of an agent's behavior (decision mix, tool use, turns, tokens) and reports sustained movement from it. Records input features so a change in inputs can be distinguished from a change in the agent. | |
| probe | Runs the agent on fixed inputs on a schedule, labeled synthetic, so a change in behavior cannot be a change in traffic. | |
| review | Sends a sample of runs, or runs above a stated bound, to an independent reviewer (another model, a judge the owner supplies, or a person) that does not see the first agent's reasoning. Only the verdict enters telemetry. | recorder, when the reviewer needs content |
| replay | Re-runs recorded inputs on a fresh instance and reports divergence. It catches the agent that works only because of accumulated state. | recorder |
| containment | Graded actions the owner or a policy can take on a running agent: watch more closely, stop new work, restrict tools, isolate. | |
| briefing | On a failed check, gathers scope, affected runs, likely causes and the owner's runbook into one message for the person on call, with scoped, logged, expiring access to the recordings it names. | recorder, for content |

Modules ship as separate packages. The core depends on none of them.

### 3. Policy: the owner's file

Proposed. One policy per agent, with site-wide defaults the owner also owns. It states which
modules are on and every value they use. The harness would ship example policies (for
instance: reversible work, consequential work, irreversible work) as starting points. They are
examples. The core does not know their names.

Illustrative only; the format will follow the per-agent manifest:

```toml
[oversight]
content = "none"                 # none | local | export

[oversight.recorder]
enabled = true
retention_days = 30
readers = ["oncall"]

[oversight.reconciliation]
enabled = true
totals = ["amount_granted", "records_written"]

[oversight.invariants]
hard = ["no grant when applicant.denied"]
soft = [{ rule = "turns <= 12", recover_within = 3 }]
```

## Questions telemetry answers, and questions it does not

- From telemetry alone: whether declared rules held, whether totals balance, whether behavior
  moved, which tools were used, what a run cost.
- Only where the content is: whether a free-text answer was good, and why a model chose as it
  did. That is the review module and the recorder, run on the owner's machine under the owner's
  access rules. An agent's own explanation is more model output, not a record; it can only be
  checked against recorded inputs and actions.
- A check exists only if someone declared it. An undeclared rule alerts on nothing. The recorder
  and replay exist for the failures nobody predicted.

## Prior work

- MI9 (arXiv 2508.03858): agent telemetry schema, temporal conformance rules, drift detection,
  four-level containment. Evaluated on synthetic scenarios. Read as a summary; its figures were
  not checked against the paper.
- Agent Behavioral Contracts (arXiv 2602.22302): hard and soft constraints, recovery windows,
  escalation when recovery is undefined. Only the first part was read. The paper is CC BY-NC-ND
  4.0 and states "Patent pending", so nothing here takes code from it.
- Commercial guardrail products check single inputs, outputs and tool calls at the boundary.
  None was found that reconciles outcomes, tracks behavior against a per-agent baseline, or
  briefs the person on call. This was a search, not a survey.

## Open questions

- The typed interface for agent-supplied evidence: names, types, how references are formed.
- The policy file format and where it sits relative to the per-agent manifest.
- Where the recorder's store lives and how reader access is granted and logged.
- Which modules run inside the agent's process and which run as their own services.
- How tool-call telemetry is produced for model runtimes other than Claude Code.
