#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
# notify.sh "title" "message" [priority 1-5]
#
# Pushes a notification to Rick's phone through ntfy.sh. Used by every agent that alerts.
# The topic URL is a secret (anyone who knows it can read and send). It is the private item
# "ntfy-url", granted to each alerting agent by its unit (see _lib/settings.py), so this script
# reads it from that run's credentials directory. Priority: 3 default, 4 high, 5 urgent.
# Output is discarded; failures are silent, except a missing grant, which is reported.
f="${CREDENTIALS_DIRECTORY:-}/ntfy-url"
if [ -z "${CREDENTIALS_DIRECTORY:-}" ] || [ ! -r "$f" ]; then
  echo "notify.sh: ntfy-url not granted to this run" >&2; exit 1
fi
curl -s -m 20 -H "Title: $1" -H "Priority: ${3:-3}" -d "$2" "$(cat "$f")" >/dev/null
