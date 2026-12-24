# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The command line of nobby, the one command for the person who owns the machine
(docs/design/commands.md). An agent's own code has another, nobby-agent (agent_command.py).

    nobby VERB AGENT ...           the agent itself
    nobby GROUP VERB [AGENT] ...   one feature
    nobby check                    check the setup of every part
    nobby help [GROUP]             every command, or one group's
    nobby --version                the version of the harness

This file implements no command. It finds the module a command belongs to and passes it the
remaining arguments: the agent itself is agent_cli.py, and each group is a file of its own (GROUPS). A verb
here is the one a person types; where a module still uses an earlier name for it, the table gives
it. So a new group is a line in GROUPS and a file, and no other command changes.

Every command answers --help, and so does every group: the usage goes to standard output and
the status is 0. A command line that is wrong gets the usage of its own part on standard
error and status 2. Exit status otherwise: 0 done, 1 not done.
"""
import os, subprocess, sys
from . import __version__, agent_cli, agents, approve_cli, config, notify, hosts_cli, keys_cli, model_cli, notify_cli, paths_cli, service_cli, telemetry_cli, telemetry_read, unit_file, user_cli

# The agent itself: the verb typed -> the name agent_cli uses for it.
AGENT = {'new': 'new', 'adopt': 'adopt', 'run': 'run', 'show': 'show', 'exec': 'exec', 'remove': 'remove'}
# A group: its name -> (its file, the verb typed -> the name the file uses for it, a one-line summary).
GROUPS = {
    'network': (hosts_cli, {'limit': 'limit', 'open': 'open', 'allow': 'allow', 'deny': 'deny', 'watch': 'watch', 'list': 'list', 'show': 'list'},
                'the hosts an agent can reach'),
    'keys': (keys_cli, {'add': 'add', 'grant': 'grant', 'revoke': 'revoke', 'list': 'list'}, 'keeping a model service\'s key out of an agent'),
    'model': (model_cli, {'add': 'add', 'list': 'list', 'ask': 'ask'}, 'model services'),
    'approvals': (approve_cli, {'list': 'list', 'show': 'show', 'approve': 'approve', 'deny': 'deny', 'on': 'on', 'off': 'off'}, 'requests agents file before they act'),
    'services': (service_cli, {'list': 'list', 'add': 'add'}, 'shared services'),
    'paths': (paths_cli, {'add': 'add', 'remove': 'remove'}, 'the directories and files an agent may read and write'),
    'user': (user_cli, {'list': 'list', 'set': 'set'}, 'the Unix user each agent runs as'),
    'telemetry': (telemetry_cli, {'list': 'list', 'show': 'show', 'on': 'on', 'off': 'off', 'export': 'export'},
                  'what agents sent, telemetry from inside an adopted agent, and where telemetry is exported'),
}
NOTIFY = '    nobby notify test [PRIORITY]                             send a labeled test to every notification channel'
WHOLE = ('    nobby check                                              check the setup of every part\n'
         '    nobby help [GROUP]                                       every command, or one group\'s\n'
         '    nobby --version                                          the version of the harness')
HELP = ('-h', '--help')
# The commands that change an agent's unit file or delete it. For an agent whose unit file a package installed they
# change nothing and say why (docs/design/unit-location.md). The test in main() is of the first word after the verb,
# which an option can be (nobby telemetry on --kind KIND AGENT): a command that takes one before the agent makes the
# test itself (telemetry_cli, paths_cli, user_set, agent_cli._remove).
CHANGES = (('remove',), ('user', 'set'), ('paths', 'add'), ('paths', 'remove'), ('approvals', 'on'), ('approvals', 'off'), ('telemetry', 'on'), ('telemetry', 'off'))


def overview():
    """Every command, a group at a time."""
    parts = ['Agents', agent_cli.USAGE]
    for name, (module, verbs, what) in GROUPS.items():
        parts += [f'\n{name}: {what}', module.USAGE]
    parts += ['\nnotify: notifications to the owner', NOTIFY, '\nThe whole machine', WHOLE]
    return '\n'.join(parts)


def usage_of(group):
    """The usage of one group, or of the agent's own verbs; None when there is no such group."""
    if group in ('agent', 'agents'): return agent_cli.USAGE
    if group in GROUPS: return GROUPS[group][0].USAGE
    if group == 'notify': return NOTIFY
    return None


def kind_of(agent):
    """The kind of an agent: from its unit, or, for one limited before the kind was stored there,
    from its list of hosts. '' when the harness knows none for it."""
    kind = agents.kind_of(agent)
    if kind or not agent_cli.NAME.match(agent or ''): return kind
    try: return (hosts_cli.state(agent) or {}).get('kind') or ''
    except Exception: return ''


def check(out, err):
    """Every module's own check, in sequence -> 0 when none found a problem, else 1."""
    worst = 0
    for title, module, argv in (('agents\' users', user_cli, ['check']), ('approvals', approve_cli, ['check']), ('shared services', service_cli, ['check']),
                                ('notifications', notify_cli, ['--check'])):
        print(f'== {title}', file=out)
        if module is notify_cli:
            # A feature the owner never set up is not a problem.
            try: notify.settings()
            except config.Missing:
                print('not set up: there are no notification settings, so nothing is sent' if os.geteuid() == 0 else
                      'no notification settings that this user can read; sudo nobby check reads the owner\'s', file=out); continue
            except config.ConfigError: pass             # settings that exist and cannot be parsed: its own check reports the error
        worst = max(worst, 1 if module.main(argv, out, err) else 0)
    print('== agents\' units', file=out)
    agent_cli.check_units(out)
    from . import agent_config, removal, unit_file, users
    print('== agents\' configuration', file=out)
    try: agent_config.check(out, unit_file.names(agent_cli._dirs()), agent_cli._dirs())
    except OSError: print('note   the directory of the agents\' units cannot be listed by this user, so this is not checked', file=out)
    print('== what a removed agent left, and agents\' code', file=out)
    def group(agent):
        try: return users.resolve(users.of(agent, agent_cli._dirs()))[2]
        except Exception: return None
    try: names = unit_file.names(agent_cli._dirs())
    except OSError: names = None
    if names is None: print('note   the directory of the agents\' units cannot be listed by this user, so this is not checked', file=out)
    else: removal.check(out, names, agent_cli.CODE, group)
    print('== key proxy', file=out)
    worst = max(worst, 1 if keys_cli.check(out) else 0)
    print('== telemetry', file=out)
    worst = max(worst, 1 if telemetry_read.check(out) else 0)
    return worst


def main(argv, out=None, err=None, stdin=None):
    out, err, stdin = out or sys.stdout, err or sys.stderr, stdin or sys.stdin
    def wrong(text):
        print(text, file=err); return 2
    if not argv: return wrong(overview())
    cmd, rest = argv[0], list(argv[1:])
    if cmd in ('--version', 'version') and not rest:
        print(f'nobby {__version__}', file=out); return 0
    if cmd in HELP or cmd == 'help':
        text = overview() if not rest else usage_of(rest[0]) if len(rest) == 1 else None
        if text is None: return wrong(overview())
        print(text, file=out); return 0
    # --help after a command or a group: its own usage. Not after "--": that is the agent's command.
    mine = rest[:rest.index('--')] if '--' in rest else rest
    if any(w in HELP for w in mine):
        text = usage_of(cmd) if cmd in GROUPS or cmd == 'notify' else agent_cli.USAGE if cmd in AGENT or cmd == 'list' else WHOLE if cmd == 'check' else None
        if text is None: return wrong(overview())
        print(text, file=out); return 0
    if cmd == 'check':
        return check(out, err) if not rest else wrong(WHOLE)
    for words in CHANGES:
        named = rest[len(words) - 1:]
        if [cmd, *rest][:len(words)] == list(words) and named and agent_cli.NAME.match(named[0]) and unit_file.packaged(named[0], agent_cli._dirs()):
            said = agent_cli.PACKAGED.format(name=named[0], unit=unit_file.packaged(named[0], agent_cli._dirs()))
            if '--json' in rest:
                from . import json_document
                return json_document.write(out, json_document.error(' '.join(words), 'refused', f'nobby {" ".join(words)}: {said}'), err)
            print('nobby: ' + said, file=err); return 1
    if cmd == 'notify':
        if not rest or rest[0] != 'test' or len(rest) > 2: return wrong(NOTIFY)
        return notify_cli.main(['--test', *rest[1:]], out, err)
    if cmd == 'list':
        return agent_cli.listing(out, err, as_json=bool(rest)) if rest in ([], ['--json']) else wrong(agent_cli.USAGE)
    if cmd in AGENT:
        if cmd == 'run' and '--' in rest:
            # Another command, run the way the agent's unit runs its own: the helper does it.
            if rest.index('--') != 1 or len(rest) < 3 or not agent_cli.NAME.match(rest[0]): return wrong(agent_cli.USAGE)
            try: return subprocess.call([agent_cli.RUN_AGENT, *rest])
            except OSError as e:
                print(f'nobby: {agent_cli.RUN_AGENT} could not be run ({e.strerror})', file=err); return 1
        return agent_cli.main([AGENT[cmd], *rest], out, err, stdin)
    if cmd in GROUPS:
        module, verbs, what = GROUPS[cmd]
        if not rest or rest[0] not in verbs: return wrong(module.USAGE)
        verb, words = rest[0], rest[1:]
        if cmd == 'network':
            # list is every limited agent; show is one. The module handles both as list.
            # show takes --json and --since WHEN besides its agent; the module checks them.
            named = [w for i, w in enumerate(words) if w != '--json' and w != '--since' and (i == 0 or words[i - 1] != '--since')]
            if (verb == 'list' and words) or (verb == 'show' and len(named) != 1): return wrong(module.USAGE)
        if cmd == 'keys' and verb == 'grant':
            # Into the agent itself when the harness knows its kind; shown once with --show, and for any other agent.
            known = 'grant'
            if '--show' in words or '--kind' in words: pass
            elif '--like' not in words and kind_of(words[0] if words else ''): words = [*words, '--kind', kind_of(words[0])]
            else: words = [*words, '--show']
        else:
            known = verbs[verb]
        if module in (model_cli, paths_cli, user_cli): return module.main([known, *words], out, err, stdin)
        return module.main([known, *words], out, err)
    return wrong(overview())
