# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""nobby-desktop: the window and its three views (docs/design/desktop.md).

The program runs as the signed-in user. It runs /usr/bin/nobby with --json through client.py
and displays the result. It installs no unit, opens no socket, and has no process after its
window closes. It changes an agent only by running a nobby command that polkit authorizes
(docs/design/desktop-operations.md): in this version, nobby adopt.

    Agents view     nobby list --json: one row for each agent, with its kind and mode, its state,
                    the result of its last run, its network and its telemetry
    Permissions     nobby show AGENT --json and nobby network show AGENT --json: what the unit file
                    and the allowlist file state. Nothing in it is measured in a running sandbox
    Activity        nobby show AGENT --json, nobby telemetry show AGENT --json and nobby network show
                    AGENT --json: the unit's last invocation, the tokens with each model call counted
                    once, the traces, the proxies' single spans by run ID, the egress proxy's counts
    Selection       activating an agent's row opens its page with Permissions and Activity. Going back,
                    or selecting another agent, ends the commands still running for the one left
    Refresh         when the window opens, on selection and on the Refresh action (Ctrl+R, F5). No timer
    Copy command    copies the text form of each command the visible view ran, one on each line
    Failed refresh  the last result stays, with the time it was read, and a banner states the failure
    Adopt           the dialog AdoptDialog (Ctrl+N): a name and a command, the preview nobby gives
                    for them, and the apply through pkexec with the SHA-256 of that preview

Every status is text; color is additional. Every control has an accessible name. A value of a
document is set as text, never as markup. The minimum width is WIDTH logical pixels.
"""
import shlex, sys
import gi
gi.require_version('Gtk', '4.0'); gi.require_version('Adw', '1')
from gi.repository import Adw, Gdk, Gio, GLib, Gtk
from . import client, documents

ID = 'dev.nobbyagents.Desktop'
AGENT = ('show', 'network show', 'telemetry show')          # the commands run for a selected agent
PERMISSIONS = ('show', 'network show')                       # the commands the Permissions view shows
ACTIVITY = ('show', 'telemetry show', 'network show')       # the commands the Activity view shows
WIDTH = 360                        # the minimum width, logical pixels

def _named(widget, name):
    """Give a control its accessible name."""
    widget.update_property([Gtk.AccessibleProperty.LABEL], [name])
    return widget

def _label(text, *classes, wrap=True):
    label = Gtk.Label(label=text, xalign=0, wrap=wrap, use_markup=False)
    if wrap: label.set_wrap_mode(2)                                  # Pango.WrapMode.WORD_CHAR
    for c in classes: label.add_css_class(c)
    return label

class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title='Nobby')
        self.set_default_size(820, 680); self.set_size_request(WIDTH, 294)
        self.runner, self.request, self.read = client.Runner(), client.request('list'), False
        self.columns = {}                    # a cell's title -> the size group that gives it one width in every row

        header = Adw.HeaderBar(title_widget=Adw.WindowTitle(title='Nobby', subtitle='Agents'))
        self.refresh = _named(Gtk.Button(icon_name='view-refresh-symbolic', tooltip_text='Refresh (Ctrl+R)', action_name='win.refresh'), 'Refresh')
        header.pack_start(self.refresh)
        header.pack_start(_named(Gtk.Button(icon_name='list-add-symbolic', tooltip_text='Adopt an agent (Ctrl+N)', action_name='win.adopt'), 'Adopt an agent'))
        header.pack_end(_named(Gtk.Button(icon_name='edit-copy-symbolic', tooltip_text='Copy command', action_name='win.copy-command'), 'Copy command'))

        self.banner = Adw.Banner(revealed=False, use_markup=False)
        self.status = Adw.StatusPage(title='Reading the agents', description=client.text_form(self.request))
        self.rows = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.rows.add_css_class('boxed-list')
        _named(self.rows, 'Agents')
        self.rows.connect('row-activated', lambda box, row: self.select(row.agent))
        self.read_line = _label('', 'dim-label', 'caption')
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=18, margin_bottom=18, margin_start=12, margin_end=12)
        column.append(self.rows); column.append(self.read_line)
        listing = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, child=Adw.Clamp(maximum_size=900, child=column), vexpand=True)

        self.stack = Gtk.Stack(vexpand=True)
        self.stack.add_named(self.status, 'status'); self.stack.add_named(listing, 'agents')
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        body.append(self.banner); body.append(self.stack)
        view = Adw.ToolbarView(content=body)
        view.add_top_bar(header)
        self.pages = Adw.NavigationView()
        self.pages.add(Adw.NavigationPage(child=view, title='Agents', tag='agents'))
        self.pages.connect('popped', lambda *a: self.leave())
        self.agent, self.requests, self.results, self.kept = None, {}, {}, {}      # the agent selected; for each command its request, its latest result, its last document
        self.toasts = Adw.ToastOverlay(child=self.pages)
        self.set_content(self.toasts)

        for name, run in (('refresh', self.on_refresh), ("copy-command", self.on_copy), ('adopt', self.on_adopt)):
            action = Gio.SimpleAction.new(name, None)
            action.connect('activate', lambda *a, run=run: run())
            self.add_action(action)
        self.on_refresh()

    def on_refresh(self):
        if self.agent: return self.read_agent()
        self.refresh.set_sensitive(False)
        self.runner.run("agents", self.request, self.display)

    def reread(self):
        """Read the agents again, whichever page is shown."""
        self.runner.run("agents", self.request, self.display)

    def on_adopt(self):
        AdoptDialog(self).present(self)

    def adopted(self, name, opens):
        """An adopt was applied: read the agents again, and open the agent's page when it finished."""
        self.toasts.add_toast(Adw.Toast(title=f'{name} is adopted' if opens else f'The adopt of {name} did not finish', use_markup=False))
        self.reread()
        if opens and self.agent is None: self.select(name)

    def commands(self):
        """The text form of each command the visible view ran."""
        if not self.agent: return [client.text_form(self.request)]
        ran = PERMISSIONS if self.views.get_visible_child_name() == 'permissions' else ACTIVITY
        return [client.text_form(self.requests[c]) for c in ran]

    def on_copy(self):
        ran = self.commands()
        self.get_clipboard().set('\n'.join(ran))
        self.toasts.add_toast(Adw.Toast(title=f'Copied: {ran[0]}' if len(ran) == 1 else f'Copied {len(ran)} commands: {", ".join(ran)}', use_markup=False))

    def select(self, name):
        """Open the page of one agent and run its three commands."""
        try: self.requests = {c: client.request(c, name) for c in AGENT}
        except ValueError:
            return self.toasts.add_toast(Adw.Toast(title='That name is not one nobby-desktop gives to nobby.', use_markup=False))
        self.agent, self.results, self.kept = name, {}, {}
        self.views = Adw.ViewStack(vexpand=True)
        self.sheets = {}
        for tag, title, icon in (('permissions', 'Permissions', 'channel-secure-symbolic'), ('activity', 'Activity', 'view-list-symbolic')):
            sheet = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_top=18, margin_bottom=18, margin_start=12, margin_end=12)
            self.sheets[tag] = sheet
            self.views.add_titled_with_icon(Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, child=Adw.Clamp(maximum_size=900, child=sheet)), tag, title, icon)
        header = Adw.HeaderBar(title_widget=Adw.WindowTitle(title=name, subtitle='Agent'))
        header.pack_start(_named(Gtk.Button(icon_name='view-refresh-symbolic', tooltip_text='Refresh (Ctrl+R)', action_name='win.refresh'), 'Refresh'))
        header.pack_end(_named(Gtk.Button(icon_name='edit-copy-symbolic', tooltip_text='Copy command', action_name='win.copy-command'), 'Copy command'))
        switcher = _named(Adw.ViewSwitcher(stack=self.views, policy=Adw.ViewSwitcherPolicy.WIDE, halign=Gtk.Align.CENTER, margin_bottom=6), 'View')
        self.agent_banner = Adw.Banner(revealed=False, use_markup=False)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        body.append(self.agent_banner); body.append(self.views)
        view = Adw.ToolbarView(content=body)
        view.add_top_bar(header); view.add_top_bar(switcher)
        self.pages.push(Adw.NavigationPage(child=view, title=name, tag='agent'))
        self.read_agent()

    def read_agent(self):
        for command in AGENT:
            self.results.pop(command, None)
            self.runner.run(command, self.requests[command], lambda result, agent=self.agent: self.arrived(agent, result))
        self.draw()

    def leave(self):
        """The agent's page was closed: end its commands."""
        for command in AGENT: self.runner.cancel(command)
        self.agent = None

    def arrived(self, agent, result):
        if agent != self.agent: return
        self.results[result.request.command] = result
        if result.document is not None: self.kept[result.request.command] = result.document
        self.draw()

    def draw(self):
        """Draw Permissions and Activity from the results that have arrived. A command that failed after
        it once gave a document leaves that document shown, and the banner states the failure."""
        shown, failed = {}, []
        for command in AGENT:
            result = self.results.get(command)
            if result is None: shown[command] = self.kept.get(command)
            elif result.failure and command in self.kept: shown[command] = self.kept[command]; failed.append(result.failure.message)
            elif result.failure: shown[command] = result.failure.message
            else: shown[command] = result.document
        self.agent_banner.set_title('Not refreshed. ' + ' '.join(failed)); self.agent_banner.set_revealed(bool(failed))
        self.fill('permissions', self.permissions(shown), [shown[c] for c in PERMISSIONS])
        self.fill('activity', self.activity(shown), [shown[c] for c in ACTIVITY])

    def fill(self, tag, widgets, read):
        sheet = self.sheets[tag]
        while sheet.get_first_child(): sheet.remove(sheet.get_first_child())
        for w in widgets: sheet.append(w)
        made = [documents.read_line(d) for d in read if isinstance(d, dict)]
        if made: sheet.append(_label(made[0], 'dim-label', 'caption'))

    def permissions(self, shown):
        out = [_label('Configured in the unit', 'title-3'),
               _label('What the unit file and the allowlist file state. Not measured in a running sandbox.', 'dim-label')]
        return out + [self.group(g) for g in documents.permissions(shown['show'], shown['network show'])]

    def activity(self, shown):
        a = documents.activity(shown['show'], shown['telemetry show'], shown['network show'])
        out = [self.group(a.last), self.titled('Tokens', [_label(a.tokens)])]
        traces = [_label(a.traces.problem, 'dim-label')] if a.traces.problem else [self.trace(t, n == 0) for n, t in enumerate(a.traces.rows)] or [_label('None', 'dim-label')]
        out.append(self.titled(a.traces.title, traces, a.traces.note))
        if a.proxy or a.proxy_note:
            inner = [self.lines(g.title, g.rows) for g in a.proxy] or []
            out.append(self.titled('Requests through the key proxy and the egress proxy, each a trace of one span', inner, a.proxy_note))
        out.append(self.group(a.connections))
        return out

    def titled(self, title, children, note=None):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.append(_label(title, 'heading'))
        for child in children: box.append(child)
        if note: box.append(_label(note, 'dim-label', 'caption'))
        return box

    def group(self, group):
        """One titled list: its cells as rows, or the sentence that says why there is none."""
        if group.problem: return self.titled(group.title, [_label(group.problem, 'dim-label')], group.note)
        if not group.rows: return self.titled(group.title, [_label('None', 'dim-label')], group.note)
        rows = _named(Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE), group.title)
        rows.add_css_class('boxed-list')
        for cell in group.rows:
            pair = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_top=8, margin_bottom=8, margin_start=12, margin_end=12)
            if cell.title: pair.append(_label(cell.title, 'dim-label', 'caption'))
            value = _label(cell.value)
            value.set_selectable(True)
            if cell.tone: value.add_css_class(cell.tone)
            pair.append(value)
            rows.append(_named(Gtk.ListBoxRow(child=pair, activatable=False), f'{cell.title}: {cell.value}' if cell.title else cell.value))
        return self.titled(group.title, [rows], group.note)

    def lines(self, title, lines):
        """Spans as lines under one title, each indented by its depth."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        if title: box.append(_label(title, 'caption-heading'))
        for line in lines:
            label = _label(line.text)
            label.set_margin_start(12 + 16 * line.depth)
            if line.tone: label.add_css_class(line.tone)
            box.append(label)
        return box

    def trace(self, trace, opened):
        """One trace: a row that opens to its spans. The spans are built when it is first opened."""
        head = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        title = _label(trace.title)
        if trace.tone: title.add_css_class(trace.tone)
        head.append(title); head.append(_label(trace.about, 'dim-label', 'caption'))
        expander = _named(Gtk.Expander(label_widget=head, margin_top=4, margin_bottom=4), f'Trace of {trace.title}, {trace.about}')
        def build(*a):
            if expander.get_expanded() and expander.get_child() is None: expander.set_child(self.lines(None, trace.lines))
        expander.connect('notify::expanded', build)
        expander.set_expanded(opened)
        return expander

    def display(self, result):
        """Display the result of nobby list --json. A failure leaves the rows of the last result."""
        self.refresh.set_sensitive(True)
        if result.failure:
            if self.read:
                self.banner.set_title(f'Not refreshed. {result.failure.message}'); self.banner.set_revealed(True)
            else: self.say('dialog-warning-symbolic', 'The agents were not read', result.failure.message)
            return
        self.read = True
        self.banner.set_revealed(False)
        rows, problem = documents.agents(result.document)
        self.read_line.set_label(documents.read_line(result.document))
        if problem: return self.say('dialog-warning-symbolic', 'The agents were not read', problem)
        if not rows: return self.say('computer-symbolic', 'There is no agent on this machine', 'Adopt one that exists with the + button (Ctrl+N), or make one: sudo nobby new NAME')
        self.rows.remove_all(); self.columns = {}
        for agent in rows: self.rows.append(self.row(agent))
        self.stack.set_visible_child_name('agents')

    def say(self, icon, title, description):
        self.status.set_icon_name(icon); self.status.set_title(title); self.status.set_description(GLib.markup_escape_text(description))
        self.stack.set_visible_child_name('status')

    def row(self, agent):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        box.append(_label(agent.name, 'heading')); box.append(_label(agent.about, 'dim-label'))
        cells = Adw.WrapBox(child_spacing=24, line_spacing=6, margin_top=6)
        for cell in agent.cells:
            pair = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            pair.append(_label(cell.title, 'dim-label', 'caption', wrap=False))
            value = _label(cell.value)
            if cell.tone: value.add_css_class(cell.tone)
            pair.append(value)
            self.columns.setdefault(cell.title, Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)).add_widget(pair)
            cells.append(pair)
        box.append(cells)
        row = _named(Gtk.ListBoxRow(child=box, activatable=True), agent.sentence + ' Opens its permissions and activity.')
        row.agent = agent.name
        return row

NAME_FORM = 'A name is lower-case letters, digits and "-", and begins with a letter or a digit.'
DELAY = 400                        # milliseconds after the last key before the preview is read
PRINTED = 60                       # the lines shown of what an apply printed on standard error

class AdoptDialog(Adw.Dialog):
    """Adopt an agent (docs/design/desktop-operations.md, "Adopt").

    The form has a name and a command. For them the dialog runs nobby adopt --preview --json as
    the signed-in user and shows what nobby resolved: each value in Advanced, the unit, and what
    adopting does. It computes no default and checks only the form of the name and that the
    command has a word. A value the owner changes in Advanced is sent as its option on the next
    preview; one not changed is not sent. Adopt runs the same command through pkexec with
    --expect and the SHA-256 of the preview shown, so that only what was shown is written.
    """
    def __init__(self, window):
        super().__init__(title='Adopt an agent', content_width=640, content_height=780)
        self.window, self.runner = window, window.runner
        self.edited, self.rows, self.keys, self.filling = {}, {}, (), False     # the values changed; the Advanced rows by key
        self.current, self.pending, self.done = None, 0, None                   # (name, words, edited, sha256) of the preview shown
        self.changed = None                  # the sentence to show with the next preview, after an apply that found another unit

        self.cancel = Gtk.Button(label='Cancel')
        self.cancel.connect('clicked', lambda *a: self.close())
        self.adopt = Gtk.Button(label='Adopt', sensitive=False, tooltip_text='Adopt (Ctrl+Enter)')
        self.adopt.add_css_class('suggested-action')
        self.adopt.connect('clicked', lambda *a: self.on_adopt())
        self.finish = Gtk.Button(label='Close', visible=False)
        self.finish.add_css_class('suggested-action')
        self.finish.connect('clicked', lambda *a: self.close())
        header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
        header.pack_start(self.cancel); header.pack_end(self.adopt); header.pack_end(self.finish)

        self.name = Adw.EntryRow(title='Name', activates_default=True)
        self.command = Adw.EntryRow(title='Command', activates_default=True)
        browse = _named(Gtk.Button(icon_name='document-open-symbolic', valign=Gtk.Align.CENTER, tooltip_text='Choose a file'), 'Choose a file for the command')
        browse.add_css_class('flat')
        browse.connect('clicked', lambda *a: self.browse())
        self.command.add_suffix(browse)
        first = Adw.PreferencesGroup(description='The command is the one that starts the agent today, with full paths. For example: /usr/bin/python3 /home/me/bot/run.py')
        first.add(self.name); first.add(self.command)
        for row in (self.name, self.command): row.connect('changed', lambda *a: self.schedule())

        self.advanced = Adw.ExpanderRow(title='Advanced', subtitle='Each value nobby will use. Change any of them')
        self.reset = Adw.ButtonRow(title="Use nobby's values again", sensitive=False)
        self.reset.connect('activated', lambda *a: self.forget())
        second = Adw.PreferencesGroup()
        second.add(self.advanced)

        self.note = _label('Enter a name and a command.', 'dim-label')
        self.plan = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, visible=False)
        form = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_top=18, margin_bottom=18, margin_start=12, margin_end=12)
        for w in (first, second, self.note, self.plan): form.append(w)

        self.working = Adw.StatusPage(title='Adopting', child=Adw.Spinner(width_request=32, height_request=32, halign=Gtk.Align.CENTER))
        self.result = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_top=18, margin_bottom=18, margin_start=12, margin_end=12)
        self.stack = Gtk.Stack(vexpand=True)
        def scrolled(child): return Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, child=Adw.Clamp(maximum_size=700, child=child), vexpand=True)
        self.stack.add_named(scrolled(form), 'form'); self.stack.add_named(self.working, 'working'); self.stack.add_named(scrolled(self.result), 'result')
        self.banner = Adw.Banner(revealed=False, use_markup=False)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        body.append(self.banner); body.append(self.stack)
        view = Adw.ToolbarView(content=body)
        view.add_top_bar(header)
        self.set_child(view)
        self.set_default_widget(self.adopt)
        self.set_focus(self.name)
        self.connect('closed', lambda *a: self.left())
        keys = Gtk.ShortcutController(scope=Gtk.ShortcutScope.MANAGED)
        keys.add_shortcut(Gtk.Shortcut(trigger=Gtk.ShortcutTrigger.parse_string('<Control>Return'), action=Gtk.CallbackAction.new(lambda *a: self.on_adopt() or True)))
        self.add_controller(keys)

    # The form and its preview.
    def say(self, text, error=False):
        """One sentence about the form: a failure in the banner above it, which stays in view when
        the form is scrolled; anything else in the line under Advanced."""
        self.banner.set_title(text if error else ''); self.banner.set_revealed(error)
        self.note.set_label('' if error else text); self.note.set_visible(bool(text) and not error)

    def schedule(self, delay=DELAY):
        """A value changed: the preview shown is of other values. Read it again after `delay` ms."""
        self.current = None; self.adopt.set_sensitive(False)
        if self.pending: GLib.source_remove(self.pending)
        self.pending = GLib.timeout_add(delay, self.preview)

    def typed(self):
        """What the form holds -> (name, the words of the command), or (None, the sentence that says what is missing)."""
        name = self.name.get_text().strip()
        try: words = client.words(self.command.get_text())
        except ValueError: return None, 'A quote in the command is not closed.'
        if not name or not words: return None, 'Enter a name and a command.'
        if not client.AGENT.match(name): return None, NAME_FORM
        return name, words

    def preview(self):
        self.pending = 0
        name, words = self.typed()
        if name is None:
            self.runner.cancel('adopt'); self.plan.set_visible(False); self.say(words)
            return False
        try: req = client.adopt(name, words, self.edited)
        except ValueError as e:
            self.runner.cancel('adopt'); self.plan.set_visible(False); self.say(f'Not given to nobby: {client.clean(e)}', True)
            return False
        asked = (name, words, dict(self.edited))
        self.say(f'Reading what nobby would do: {client.text_form(req)}')
        self.runner.run('adopt', req, lambda result: self.previewed(asked, result))
        return False

    def previewed(self, asked, result):
        if self.stack.get_visible_child_name() != 'form': return
        if result.failure:
            self.plan.set_visible(False)
            return self.say(result.failure.message, True)
        fields, problem = documents.adopt_form(result.document)
        plan, missing = documents.adopt_plan(result.document)
        if problem or missing:
            self.plan.set_visible(False)
            return self.say(problem or missing, True)
        self.fill(fields)
        self.draw(plan)
        self.say(self.changed or '', bool(self.changed))
        self.changed = None
        self.current = (*asked, plan.sha256)
        self.adopt.set_sensitive(True)

    def fill(self, fields):
        """Show the values nobby resolved in Advanced. The rows are made again only when nobby gives
        other keys; otherwise each row is set to its value, so that focus stays where it is."""
        self.filling = True
        keys = tuple(f.key for f in fields)
        if keys != self.keys:
            for row in self.rows.values(): self.advanced.remove(row)
            if self.keys: self.advanced.remove(self.reset)
            self.rows, self.keys = {}, keys
            for f in fields:
                self.rows[f.key] = row = self.row(f)
                self.advanced.add_row(row)
            self.advanced.add_row(self.reset)
        for f in fields:
            row = self.rows[f.key]
            if f.kind == 'switch': row.set_active(f.value)
            elif f.kind == 'choice':
                row.words = list(f.choices)
                row.set_model(Gtk.StringList.new(row.words)); row.set_selected(row.words.index(f.value))
            else:
                text = ' '.join(shlex.quote(p) for p in f.value) if f.kind == 'paths' else f.value
                if row.get_text() != text: row.set_text(text)
        changed = [f.title for f in fields if f.key in self.edited]
        self.reset.set_sensitive(bool(self.edited))
        self.advanced.set_subtitle(f'Changed: {", ".join(changed)}' if changed else 'Each value nobby will use. Change any of them')
        self.filling = False

    def row(self, f):
        if f.kind == 'switch':
            row = Adw.SwitchRow(title=f.title, subtitle=f.about)
            row.connect('notify::active', lambda r, p: self.edit(f.key, r.get_active()))
        elif f.kind == 'choice':
            row = Adw.ComboRow(title=f.title, subtitle=f.about)
            row.words = []
            def chosen(r, p):
                if 0 <= r.get_selected() < len(r.words): self.edit(f.key, r.words[r.get_selected()])
            row.connect('notify::selected', chosen)
        else:
            row = Adw.EntryRow(title=f.title, show_apply_button=True, tooltip_text=f.about)
            row.connect('apply', lambda r: self.edit(f.key, r.get_text()))
        return row

    def edit(self, key, value):
        """The owner changed a value in Advanced: it is sent as its option from the next preview on."""
        if self.filling: return
        kind = next(k for name, title, k, about in documents._FIELDS if name == key)
        if kind == 'paths':
            try: value = client.words(value)
            except ValueError: return self.say('A quote in the paths is not closed.', True)
        elif kind == 'text': value = value.strip()
        if key == 'model' and value == documents.NONE: value = None
        if value == '' or (key == 'kind' and value == documents.NONE): self.edited.pop(key, None)       # empty: nobby's value again
        else: self.edited[key] = value
        self.schedule(0)

    def forget(self):
        self.edited = {}
        self.schedule(0)

    def draw(self, plan):
        while self.plan.get_first_child(): self.plan.remove(self.plan.get_first_child())
        def boxed(title, lines):
            rows = _named(Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE), title)
            rows.add_css_class('boxed-list')
            for line in lines:
                rows.append(_named(Gtk.ListBoxRow(child=Gtk.Box(margin_top=8, margin_bottom=8, margin_start=12, margin_end=12), activatable=False), line))
                rows.get_last_child().get_child().append(_label(line))
            return self.window.titled(title, [rows])
        self.plan.append(boxed('What adopting does, in order', plan.effects))
        self.plan.append(self.window.titled('Its network', [_label(plan.network)]))
        if plan.mounts: self.plan.append(boxed('Directories of another user', plan.mounts))
        self.plan.append(self.window.titled('The unit it will have', [self.file(plan.unit_path, plan.unit_text)], plan.unit_path))
        if plan.timer_text: self.plan.append(self.window.titled('Its timer', [self.file(plan.timer_path, plan.timer_text)], f'{plan.timer_path}. Adopting does not enable it.'))
        self.plan.set_visible(True)

    def file(self, name, text):
        """The text of a file as nobby would write it: monospace, selectable, not editable."""
        view = _named(Gtk.TextView(editable=False, cursor_visible=False, monospace=True, top_margin=8, bottom_margin=8, left_margin=12, right_margin=12), name)
        view.get_buffer().set_text(text)
        frame = Gtk.ScrolledWindow(child=view, min_content_height=min(260, 22 * (text.count('\n') + 2)), vscrollbar_policy=Gtk.PolicyType.AUTOMATIC)
        frame.add_css_class('card')
        return frame

    def browse(self):
        chooser = Gtk.FileDialog(title='Choose the program or the script it runs')
        def chosen(dialog, task):
            try: path = dialog.open_finish(task).get_path()
            except GLib.Error: return
            if not path: return
            self.command.set_text((self.command.get_text().rstrip() + ' ' + shlex.quote(path)).strip())
        chooser.open(self.window, None, chosen)

    # The apply.
    def on_adopt(self):
        if self.current is None or self.stack.get_visible_child_name() != 'form': return
        name, words, edited, sha = self.current
        try: req = client.adopt(name, words, edited, sha)
        except ValueError as e: return self.say(f'Not given to nobby: {client.clean(e)}', True)
        if not self.runner.apply(req, lambda result: self.applied(name, result)):
            return self.say('Another change is in progress. Adopt when it has finished.', True)
        self.set_can_close(False)
        for button in (self.cancel, self.adopt): button.set_sensitive(False)
        self.banner.set_revealed(False)
        self.working.set_title(f'Adopting {name}')
        self.working.set_description(GLib.markup_escape_text('Authenticate in the dialog that opens. nobby then writes the unit shown and nothing else. '
                                                             'When it runs the agent once, this takes as long as the agent takes.'))
        self.stack.set_visible_child_name('working')

    def applied(self, name, result):
        self.set_can_close(True)
        self.cancel.set_sensitive(True)
        if result.failure:
            # Nothing was written: back to the form with the sentence. A unit that changed is previewed again.
            self.stack.set_visible_child_name('form')
            self.say(result.failure.message, True)
            if result.failure.code == 'preview_changed':
                self.changed = 'What nobby would write changed after it was shown here. Nothing was written. This is what it would write now: read it, then choose Adopt again.'
                self.schedule(0)
            elif self.current: self.adopt.set_sensitive(True)
            return
        done = documents.adopt_result(result.document)
        self.done = (name, done.ok)
        while self.result.get_first_child(): self.result.remove(self.result.get_first_child())
        title = _label(done.title, 'title-2')
        title.add_css_class('success' if done.ok else 'error')
        self.result.append(title)
        self.result.append(self.window.lines(None, done.steps))
        printed = result.stderr.strip('\n').split('\n')[-PRINTED:] if result.stderr.strip() else []
        if printed:
            self.result.append(self.window.titled('What the command printed on standard error, the agent\'s first run included',
                                                  [self.file('Standard error', '\n'.join(client.clean(line, 400) for line in printed))],
                                                  f'Its last {PRINTED} lines. The whole log: journalctl -u agent-{name}.service'))
        self.cancel.set_visible(False); self.adopt.set_visible(False); self.finish.set_visible(True)
        self.banner.set_revealed(False)
        self.set_default_widget(self.finish)
        self.stack.set_visible_child_name('result')
        self.finish.grab_focus()
        self.window.reread()

    def left(self):
        """The dialog closed: end its preview, and show the agent when one was adopted."""
        if self.pending: GLib.source_remove(self.pending)
        self.pending = 0
        self.runner.cancel('adopt')
        if self.done: self.window.adopted(*self.done)

class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        Gtk.Window.set_default_icon_name(ID)
        self.set_accels_for_action('win.refresh', ['<Control>r', 'F5'])
        self.set_accels_for_action('win.adopt', ['<Control>n'])
        self.set_accels_for_action('window.close', ['<Control>w', '<Control>q'])

    def do_activate(self):
        (self.get_active_window() or Window(self)).present()

def main(argv=None):
    return App().run(sys.argv if argv is None else argv)
