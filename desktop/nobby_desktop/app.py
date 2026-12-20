# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""nobby-desktop: the window and its three views (docs/design/desktop.md).

The program runs as the signed-in user. It runs /usr/bin/nobby with --json through client.py
and displays the result. It changes nothing, installs no unit, opens no socket, and has no
process after its window closes.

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

Every status is text; color is additional. Every control has an accessible name. A value of a
document is set as text, never as markup. The minimum width is WIDTH logical pixels.
"""
import sys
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
        self.set_default_size(760, 560); self.set_size_request(WIDTH, 294)
        self.runner, self.request, self.read = client.Runner(), client.request('list'), False
        self.columns = {}                    # a cell's title -> the size group that gives it one width in every row

        header = Adw.HeaderBar(title_widget=Adw.WindowTitle(title='Nobby', subtitle='Agents'))
        self.refresh = _named(Gtk.Button(icon_name='view-refresh-symbolic', tooltip_text='Refresh (Ctrl+R)', action_name='win.refresh'), 'Refresh')
        header.pack_start(self.refresh)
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

        for name, run in (('refresh', self.on_refresh), ("copy-command", self.on_copy)):
            action = Gio.SimpleAction.new(name, None)
            action.connect('activate', lambda *a, run=run: run())
            self.add_action(action)
        self.on_refresh()

    def on_refresh(self):
        if self.agent: return self.read_agent()
        self.refresh.set_sensitive(False)
        self.runner.run("agents", self.request, self.display)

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
        if not rows: return self.say('computer-symbolic', 'There is no agent on this machine', 'Make one: sudo nobby new NAME')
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

class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        Gtk.Window.set_default_icon_name(ID)
        self.set_accels_for_action('win.refresh', ['<Control>r', 'F5'])
        self.set_accels_for_action('window.close', ['<Control>w', '<Control>q'])

    def do_activate(self):
        (self.get_active_window() or Window(self)).present()

def main(argv=None):
    return App().run(sys.argv if argv is None else argv)
