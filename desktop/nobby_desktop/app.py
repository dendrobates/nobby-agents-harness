# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""nobby-desktop: the window and the Agents view (docs/design/desktop.md).

The program runs as the signed-in user. It runs /usr/bin/nobby with --json through client.py
and displays the result. It changes nothing, installs no unit, opens no socket, and has no
process after its window closes.

    Agents view     nobby list --json: one row for each agent, with its kind and mode, its state,
                    the result of its last run, its network and its telemetry
    Refresh         when the window opens and on the Refresh action (Ctrl+R, F5). No timer
    Copy command    copies the text form of the command the view ran: nobby list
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
        self.toasts = Adw.ToastOverlay(child=view)
        self.set_content(self.toasts)

        for name, run in (('refresh', self.on_refresh), ("copy-command", self.on_copy)):
            action = Gio.SimpleAction.new(name, None)
            action.connect('activate', lambda *a, run=run: run())
            self.add_action(action)
        self.on_refresh()

    def on_refresh(self):
        self.refresh.set_sensitive(False)
        self.runner.run("agents", self.request, self.display)

    def on_copy(self):
        text = client.text_form(self.request)
        self.get_clipboard().set(text)
        self.toasts.add_toast(Adw.Toast(title=f'Copied: {text}', use_markup=False))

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
        return _named(Gtk.ListBoxRow(child=box, activatable=False), agent.sentence)

class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.set_accels_for_action('win.refresh', ['<Control>r', 'F5'])
        self.set_accels_for_action('window.close', ['<Control>w', '<Control>q'])

    def do_activate(self):
        (self.get_active_window() or Window(self)).present()

def main(argv=None):
    return App().run(sys.argv if argv is None else argv)
