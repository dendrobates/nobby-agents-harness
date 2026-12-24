"""A mock of what systemd holds for the agent units of a test directory, for nobby_harness/agent_config.py.

    systemd_mock.install(test, units)      replaces agent_config.show and agent_config.commands until the test ends

It answers from the files of `units` alone, so a test that writes a unit file gets the answer systemd would give
after `systemctl daemon-reload`. It is not systemd: of [Service] it reads ExecStart= (split as a shell splits it,
a line that ends in a backslash continued), Restart=, User=, Group= and Environment=, in the unit file and then
its drop-ins; a unit is started by agent-NAME.timer and agent-NAME.path when those files exist. Every other
property is as `given` states it. No program is started.

    systemd_mock.commands_of(text)         the commands of an ExecStart property written as `systemctl show` prints it
"""
import os, shlex
from nobby_harness import agent_config, unit_file


def _service(agent, units):
    """{key: [value, ...]} of [Service] in the unit file and its drop-ins, an empty assignment clearing the key. None: no unit file."""
    file = unit_file.find(agent, units)
    if file is None or not os.path.isfile(file): return None
    got = {}
    for path in [file, *unit_file.dropins(agent, units)]:
        with open(path) as f: text = f.read().replace('\\\n', ' ')
        inside = False
        for line in text.splitlines():
            line = line.strip()
            if line.startswith('['): inside = line == '[Service]'; continue
            if not inside or not line or line[0] in '#;' or '=' not in line: continue
            key, value = (part.strip() for part in line.split('=', 1))
            if value: got.setdefault(key, []).append(value)
            else: got.pop(key, None)
    return got


def _agent(unit): return unit[len('agent-'):-len('.service')]


def install(test, units, **given):
    """Replace agent_config.show and agent_config.commands for the test. given: properties that every unit
    reports as stated, such as ActiveState='active'. -> the dictionary of them, which the test may change."""
    def show(unit, properties):
        service = _service(_agent(unit), units)
        if service is None: return {'LoadState': 'not-found'}
        started = [f'agent-{_agent(unit)}{suffix}' for suffix in ('.timer', '.path')
                   if any(os.path.exists(os.path.join(d, f'agent-{_agent(unit)}{suffix}')) for d in unit_file.dirs(units))]
        got = {'LoadState': 'loaded', 'ActiveState': 'inactive', 'TriggeredBy': ' '.join(started), 'Restart': (service.get('Restart') or ['no'])[-1],
               'NeedDaemonReload': 'no', 'ExecMainStartTimestamp': '', 'User': (service.get('User') or [''])[-1], 'Group': (service.get('Group') or [''])[-1],
               'MemoryMax': 'infinity', 'IPAddressDeny': '', 'Environment': ' '.join(service.get('Environment') or [])}
        got.update(given)
        return {k: v for k, v in got.items() if k in properties and v is not None}
    def commands(unit):
        service = _service(_agent(unit), units)
        return None if service is None else [shlex.split(value.lstrip('-@:+!')) for value in service.get('ExecStart') or []]
    for name, to in (('show', show), ('commands', commands)):
        test.addCleanup(setattr, agent_config, name, getattr(agent_config, name)); setattr(agent_config, name, to)
    return given


def commands_of(execstart):
    """The ExecStart property as `systemctl show` prints it -> what agent_config.commands() returns for the same
    unit, for a test that states a unit's command in that form. Each argv[] is split at spaces, so it serves
    only a command with no space inside an argument. None for None."""
    import re
    return None if execstart is None else [argv.split(' ') for argv in re.findall(r'argv\[\]=(.*?) ; ignore_errors=', execstart)]
