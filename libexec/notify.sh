#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
# notify.sh "title" ["message"] [priority 1-5]
# notify.sh --check
# notify.sh --test [priority 1-5]
#
# Sends an alert. Used by every agent that alerts. The agent gives the title, the message and the priority
# (3 default, 4 high, 5 urgent); the owner's settings decide which channels it goes to.
#
# This file is only the entry point. Routing is nobby_harness/notify.py, each channel is a file in
# nobby_harness/channels/, and the design is docs/design/notifications.md.
#
# Settings: the systemd credential "notify", granted to each alerting agent by its unit
#     LoadCredential=notify:/etc/nobby-agents/private/notify
# A unit that still grants only the older credential "ntfy-url" works as before: every alert goes to
# that ntfy topic.
#
# --check  checks the settings and prints them with secrets masked.
# --test   sends one labeled message through every configured channel and prints each result.
# Run both in an agent's environment:  nobby run AGENT -- .../notify.sh --check
#
# Environment:
#   NOBBY_NOTIFY=off      send nothing and exit 0. Any of off, 0, false, no. NOBBY_NTFY=off is
#                         the older name and still works.
#   NOBBY_NTFY_URL=...    send everything to this ntfy topic, for a run from a checkout.
#
# Exit status: 0 sent (or nothing routed), 1 a channel failed or the settings are wrong, 2 usage.
# A failed send is one line on standard error: the channel, the title, the reason. Never a secret.
# -P: do not look for modules in the agent's working directory, where a file such as email.py
# would be picked up in place of Python's own.
exec /usr/bin/python3 -P -s -c 'import sys
from nobby_harness import notify_cli
sys.exit(notify_cli.main(sys.argv[1:]))' "$@"
