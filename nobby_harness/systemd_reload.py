# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""systemctl daemon-reload after a command changed an agent's unit, and what the command says
when it failed.

    reload() -> whether systemd reloaded its unit files
    failed(agent) -> the lines a command prints when it did not

A command that changed a unit file and could not have systemd read it keeps what it wrote, does
not restart the agent, prints failed(agent) and exits 1. It does not restart: systemd would
start the agent with the settings it had before, and the command would have reported the change
as applied. It does not undo what it wrote: nobby approvals and nobby telemetry change more than
the unit (directories, the rules file, the plugin), and the undo needs a reload too.
nobby paths and nobby user set change one file and put it back themselves (paths_cli.py,
user_set.py).

Python standard library only.
"""
import subprocess

SYSTEMCTL = 'systemctl'
WAIT = 120                         # seconds


def reload():
    """systemctl daemon-reload -> whether it exited 0. Never raises."""
    try: return subprocess.run([SYSTEMCTL, 'daemon-reload'], capture_output=True, timeout=WAIT).returncode == 0
    except (OSError, subprocess.SubprocessError): return False


def failed(agent):
    """The lines for a unit that was changed and that systemd has not read."""
    service = f'agent-{agent}.service'
    return [f'systemctl daemon-reload failed, so systemd has not loaded the change to {service}. The agent was not restarted.',
            f'Run:  sudo systemctl daemon-reload    then, when the agent is running:  sudo systemctl restart {service}']
