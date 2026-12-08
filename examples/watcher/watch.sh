#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
# watcher: a machine health check with no model. It alerts only when a check CHANGES state.
#
# Each check computes a short state word (ok, low, hot, full, a list of failed units) and hands
# it to change(), which compares it with the last value stored in state/<key>:
#   - same value: silent
#   - different value: stores it and sends an alert (both directions, so a "back to ok" alert
#     follows every problem alert)
#   - no previous value (the first run for that key): stores it silently, as a baseline,
#     except "unreadable", which always alerts
# Every run also appends one summary line to watch.log.
#
# The owner sets every threshold: <etc>/watcher/config, lines of NAME=value. A check whose value
# is missing or empty does not run. The shipped config.default has the names.
# WATCH_STATE, WATCH_LOG, WATCH_NOTIFY, WATCH_CONFIG and CLAUDE_USAGE override locations, for tests.
W="${NOBBY_AGENTS_STATE:-/var/lib/nobby-agents}/watcher"
E="${NOBBY_AGENTS_ETC:-/etc/nobby-agents}/watcher"
S="${WATCH_STATE:-$W/state}"; LOG="${WATCH_LOG:-$W/watch.log}"
N="${WATCH_NOTIFY:-${NOBBY_HARNESS_LIBEXEC:-/usr/libexec/nobby-agents-harness}/notify.sh}"
CFG="${WATCH_CONFIG:-$E/config}"
mkdir -p "$S"
HOST=$(uname -n)

# The config is read, never executed: NAME=value lines only, the last one takes precedence.
cfg(){ [ -f "$CFG" ] && sed -n "s/^[[:space:]]*$1[[:space:]]*=[[:space:]]*//p" "$CFG" | tail -1 | sed 's/[[:space:]]*$//'; }
num(){ case "$1" in ''|*[!0-9]*) return 1;; esac; }

change(){ # key new_value title message priority
  local old; old=$(cat "$S/$1" 2>/dev/null)
  if [ "$old" != "$2" ]; then
    echo "$2" > "$S/$1"
    # A first value is a silent baseline, unless the check could not read its source: that is
    # a fault in the setup and would otherwise never be reported.
    if [ -n "$old" ] || [ "$2" = unreadable ]; then "$N" "$3" "$4" "${5:-3}"; fi
  fi; }

# 1. Memory: "low" under MEM_MIN_GB available.
m=off; min=$(cfg MEM_MIN_GB)
if num "$min"; then
  avail=$(awk '/MemAvailable/{print int($2/1048576)}' /proc/meminfo)
  [ "$avail" -lt "$min" ] && m=low || m=ok
  change mem "$m" "$HOST memory" "Memory available: ${avail}GB ($m, limit ${min}GB)" 5
fi

# 2. Temperature: "hot" when the hottest sensor is at TEMP_MAX_C or more. Reads every hwmon
#    temperature input the kernel exposes (CPU, GPU, drives); none found means no check.
t=off; max=$(cfg TEMP_MAX_C); hot=
if num "$max"; then
  hot=$(cat /sys/class/hwmon/hwmon*/temp*_input 2>/dev/null | sort -n | tail -1)
  if num "$hot"; then
    hot=$((hot / 1000)); [ "$hot" -ge "$max" ] && t=hot || t=ok
    change temp "$t" "$HOST temperature" "Hottest sensor at ${hot}C ($t, limit ${max}C)" 5
  fi
fi

# 3. Disks: "full" at DISK_MAX_PCT or more. The list is <etc>/watcher/disks, one per line: a
#    mount point, then an optional name for the alert. No file means the root disk only.
#    The path must be reachable inside the sandbox. A drive mounted under /home or /srv is
#    hidden there, and a device name does not help (the sandbox has its own /dev): give the
#    unit a path on that drive, for example with BindReadOnlyPaths= to a directory outside /home.
d=off; pct=$(cfg DISK_MAX_PCT)
if num "$pct"; then
  d=ok
  while read -r mnt label; do
    p=$(df --output=pcent "$mnt" 2>/dev/null | tail -1 | tr -dc 0-9)
    if [ -z "$p" ]; then s=unreadable; d=problem; elif [ "$p" -ge "$pct" ]; then s=full; d=problem; else s=ok; fi
    change "disk$(echo "$mnt" | tr / _)" "$s" "$HOST disk ${label:-$mnt}" "${label:-$mnt} is ${p:-?}% used ($s, limit ${pct}%)" 4
  done < <(if [ -f "$E/disks" ]; then grep -vE '^[[:space:]]*(#|$)' "$E/disks"; else printf '%s\n' /; fi)
fi

# 4. Failed units. The state is the sorted list of failed system units, so a new failure and a
#    recovery both alert. This is how a failed agent run reaches the owner when the agent's own
#    alert did not fire. IGNORE_UNITS (space separated) never alert.
#    Needs the system bus inside the sandbox. If systemd cannot be queried, the state is
#    "unreadable", not "none": a check that cannot read its source must not report that all is well.
f=off
if [ "$(cfg FAILED_UNITS)" = on ]; then
  if out=$(systemctl --failed --no-legend --plain 2>/dev/null); then
    f=$(awk '{print $1}' <<<"$out" | grep -vxF -f <(tr ' ' '\n' <<<"$(cfg IGNORE_UNITS) -") | sort | tr '\n' ' ' | sed 's/ $//')
    f=${f:-none}
  else f=unreadable; fi
  change failed "$f" "$HOST services" "Failed units: $f" 4
fi

# 5. Claude calls, from the harness's claude_usage.jsonl (written by nobby_harness.claude_call).
#    A sign-in for a headless model client can expire with no visible sign; every call then
#    fails fast. auth: the newest call failed with a sign-in error. failing: the newest three
#    calls all failed. ok: the newest call succeeded. A single failure holds the previous state.
c=off
if [ "$(cfg CLAUDE_CALLS)" = on ]; then
  c=hold; cmsg=
  CU="${CLAUDE_USAGE:-${NOBBY_HARNESS_STATE:-/var/lib/nobby-agents/harness}/claude_usage.jsonl}"
  if [ -f "$CU" ]; then
    IFS=$'\t' read -r r cmsg < <(tail -n 3 "$CU" | python3 -c 'import sys,json
recs=[json.loads(l) for l in sys.stdin if l.strip()]
if not recs: sys.exit()
last=recs[-1]; kind=str(last.get("error_type") or "")
who="%s at %s" % (last.get("agent"), last.get("t"))
if last.get("ok"): print("ok", who, sep="\t")
elif kind == "auth": print("auth", who, sep="\t")
elif len(recs) == 3 and not any(r.get("ok") for r in recs): print("failing", who + " (" + kind + ")", sep="\t")' 2>/dev/null)
    if [ -n "${r:-}" ]; then
      c=$r
      case $c in
        ok) msg="Claude calls working again (last: $cmsg)";;
        auth) msg="The agents' Claude sign-in is not accepted; no agent can call Claude. Last: $cmsg";;
        failing) msg="The last 3 Claude calls failed. Last: $cmsg";;
      esac
      change claude "$c" "$HOST Claude calls" "$msg" 4
    fi
  fi
fi
echo "$(date -Is) mem=$m${avail:+:${avail}G} temp=$t${hot:+:${hot}C} disks=$d failed=$f claude=$c" >> "$LOG"
