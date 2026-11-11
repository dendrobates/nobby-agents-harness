#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
# notify.sh "title" "message" [priority 1-5]
#
# Pushes a notification through ntfy.sh. Used by every agent that alerts.
#
# Configuration (environment, like NOBBY_OTEL in otel.py):
#   NOBBY_NTFY=off        send nothing and exit 0. Any of off, 0, false, no disables it.
#   NOBBY_NTFY_URL=...    the topic URL to post to. Unset, the URL comes from the private item
#                         "ntfy-url", granted to each alerting agent by its unit (see
#                         nobby_harness/settings.py). The topic is a secret: anyone who knows it can
#                         read and send, so keep it out of the repo.
# Priority: 3 default, 4 high, 5 urgent. Output is discarded; failures are silent, except a missing
# grant or URL, which is reported.
case "${NOBBY_NTFY:-on}" in off|0|false|no) exit 0 ;; esac
if [ -n "${NOBBY_NTFY_URL:-}" ]; then
  url="$NOBBY_NTFY_URL"
else
  f="${CREDENTIALS_DIRECTORY:-}/ntfy-url"
  if [ -z "${CREDENTIALS_DIRECTORY:-}" ] || [ ! -r "$f" ]; then
    echo "notify.sh: ntfy-url not granted to this run (set NOBBY_NTFY_URL or NOBBY_NTFY=off)" >&2; exit 1
  fi
  url="$(cat "$f")"
fi
curl -s -m 20 -H "Title: $1" -H "Priority: ${3:-3}" -d "$2" "$url" >/dev/null
