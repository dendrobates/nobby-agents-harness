# `nobby-agent adopt`: trial record

The dated runs behind `existing-agent.md`: what was tested, on what, and what was not. The text
below is as it was written at the time of each run.

## Test results and gaps

Proven by `tests/test_agent_cli.py`, with mocks for systemd, in directories the tests made: the
unit each way writes, that the first directory is not touched, the order of the grants, the
questions and that nothing is written without a yes, the model service and its key, the command
lines that are refused, and what is said when the first run fails.

Shown on one machine from a checkout, 2026-11-25, in directories made for the run and not as root:
an agent that makes its own request, with an address and a key taken from the usual variables,
and keeps a file between runs, was adopted in place. `systemd-analyze verify` accepted the unit
and the timer. The unit's own command, run by hand as the person the unit names, in the
installed sandbox, was answered by a model server on that machine through the model service the
unit names; the file it keeps was there on the second run; and of `/home` it saw only the way to
its own directory.

Shown on the same machine by the release of 0.7.0, as root from the installed package: an agent
under the home directory was adopted in place, ran as its owner, was started by systemd from its
own unit, and kept its file between the two runs; adopted as a copy, it ran as the service user
from the copy, and the copy belonged to its owner; both were removed, and the directory the agent
was in to begin with was not touched. Every release repeats this.

Not verified:

- An agent with a real Python virtual environment, and one whose client is an official one.
- `adopt` answered by questions at a terminal as root: the release gives it its facts as
  options.
- An adopted agent with a model service: the release adopts one that asks no model.
