#!/usr/bin/python3 -P
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The example agent that calls the example service: one call to each operation, printed.

It names no socket and does not say who it is. Inside its sandbox it sees one socket directory for
the service, its own, because that is the one its unit adds back. A service that is stopped,
absent or not granted to it answers `unavailable`, and nothing is raised.
Exit status: 0 when both calls were answered, 1 otherwise.
"""
import sys
from nobby_harness import service

answered = True
for op, args in (('echo', {'text': 'is anyone there'}), ('hello', {})):
    r = service.call('echo', op, args)
    print(f'{op}: {r.result}' if r.ok else f'{op}: NOT ANSWERED: {r.error}')
    answered = answered and r.ok
sys.exit(0 if answered else 1)
