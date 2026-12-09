# Approvals: trial record

The dated runs behind `approvals.md`: what was tested, on what, and what was not. The text
below is as it was written at the time of each run.

## What an agent writes into its own requests directory: proven, and not (2026-12-03)

In a virtual machine, from a built package of each change, with two mock agents that wrote
their request files by hand as the agents' user. Each was shown to go wrong on the build before
the change.

Answered as root:

- A file that showed one summary and carried the hash of another request was not listed and
  could not be answered. On the build before, a yes to "Say hello to the team" left "Wire the
  money" approved.
- A file whose id was a path into another agent's decisions directory was not listed, and no
  decision was written there. On the build before, a yes to it left the other agent's request
  approved.
- With a file that had a part of the wrong kind, and with a pipe in place of a file, `nobby-approve
  list` answered and showed the other agent's request. On the build before, the first ended it
  in a traceback and the second left it without an answer.

Answered by an approver who is not root, a member of `nobby-approvers` as the approval service's
own user is:

- With a file nested deeper than the reader goes, and with a requests directory its agent had
  closed, `nobby-approve list` showed the other agent's request, and it was answered.
  `nobby-approve check` named the closed directory. On the build before, each stopped the list for
  every agent; root, who lists a closed directory, had not shown the second.
- A request whose closing time the machine cannot show was not a request. On the build before,
  `nobby-approve show` broke off at it.
- A summary and a detail with characters that steer a terminal were printed with those
  characters written out.
- Someone who is no approver was told "you may not read the requests", as before.

After the changes: a request filed the usual way was listed, shown, approved, taken once and
refused the second time; a no with its reason reached the agent; and a changed detail was a new
question.

Not proven: the approval service answering from its surface with any of these files in place.
It reads requests through the same function, and its offline tests pass. Not built: the surface
does not write out characters that steer a terminal; only `nobby-approve` does.
