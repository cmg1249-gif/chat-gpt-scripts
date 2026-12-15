"""The host's one popup window. Edit this file to change how it looks or reads.

Preview it without starting RoomCam, a network listener or a camera:

    python host_popup.py            shown whenever a viewer is connected
    python host_popup.py waiting    shown when the tray icon is clicked while idle

Words are in TEXT, colors in COLORS, sizes in SIZES. The two layouts are
draw_sharing() and draw_waiting(). This file knows nothing about networking,
passwords or capture: it only reports which control was used. Keep the list in
TEXT['access'] truthful, and keep Stop Sharing visible while someone is connected.
"""
import gc
import sys
import tkinter as tk

TEXT = dict(
    window='RoomCam',

    # 1. While someone is connected
    sharing='{viewer} is connected to this computer',
    source='From {address} ({route})',
    access='They can see your screen and camera, hear your microphone and '
           'computer sound, and run commands in a terminal as you.',
    in_use='In use now: {items}',
    nothing='In use now: nothing',
    stop='STOP SHARING',
    stopping='Stopping…',
    refuse='Refuse the next connection',
    refuse_hint='Tick this before you stop to turn away the next attempt to connect. '
                'Otherwise they can reconnect with the master password.',
    hide='Hide (keeps sharing)',

    # 2. Nobody connected
    waiting='RoomCam is ready',
    waiting_hint='Nobody is connected. A viewer with the master password can connect, '
                 'and this window will open when they do.',
    waiting_refusing='Nobody is connected. The next attempt to connect will be refused.',
    quit='Quit RoomCam',
    hide_waiting='Hide',
)

COLORS = dict(
    background='#121a25', text='#f2f6fb', muted='#b4c1d1', line='#364258',
    button='#263449', button_text='#f2f6fb',
    stop='#ff9d95', stop_text='#2b0b08',
    focus='#ffffff',
)

SIZES = dict(width=400, padding=22, title=15, body=11, small=10, button=11, stop=20)


class HostPopup:
    """One window, two views. Call every method from the window's thread."""

    def __init__(self, on_stop, on_refuse, on_quit):
        self.on_stop = on_stop          # on_stop(refuse_next)
        self.on_refuse = on_refuse      # on_refuse(refuse_next), while idle
        self.on_quit = on_quit
        self.can_hide = True            # False when there is no tray icon
        self.view = None
        self.live = {}
        if sys.platform == 'win32':
            # Sharp text on scaled displays. Screen capture asks for the same mode.
            import ctypes
            try:
                ctypes.windll.shcore.SetProcessDpiAwareness(2)
            except (AttributeError, OSError):
                pass
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title(TEXT['window'])
        self.root.configure(bg=COLORS['background'])
        self.root.resizable(False, False)
        self.root.protocol('WM_DELETE_WINDOW', self.hide)
        self.root.bind('<Escape>', lambda event: self.hide())
        self.scale = max(1.0, self.root.winfo_fpixels('1i') / 96)
        self.font = 'Segoe UI' if sys.platform == 'win32' else 'DejaVu Sans'
        self.icon = tk.PhotoImage(master=self.root, width=32, height=32)
        self.icon.put('#172b3a', to=(0, 0, 32, 32))
        self.icon.put('#65e3a0', to=(4, 6, 28, 24))
        self.icon.put('#172b3a', to=(6, 8, 26, 22))
        self.icon.put('#65e3a0', to=(12, 11, 20, 19))
        self.root.iconphoto(True, self.icon)
        self.box = None
        self.refuse = tk.BooleanVar(self.root, False)

    # ---- The two layouts ------------------------------------------------------

    def draw_sharing(self, viewer, address, route, activity):
        self.label(TEXT['sharing'].format(viewer=viewer), SIZES['title'], bold=True)
        self.label(TEXT['source'].format(address=address, route=route), color='muted', gap=2)
        self.label(TEXT['access'], gap=12)
        self.live['activity'] = self.label(self.activity(activity), bold=True, gap=12)
        self.live['stop'] = self.button(TEXT['stop'], self.stop, 'stop', size=SIZES['stop'], tall=18)
        self.checkbox()
        self.label(TEXT['refuse_hint'], SIZES['small'], color='muted', gap=2)
        if self.can_hide:
            self.button(TEXT['hide'], self.hide)
        self.live['stop'].focus_set()

    def draw_waiting(self, refusing):
        self.label(TEXT['waiting'], SIZES['title'], bold=True)
        self.live['hint'] = self.label(TEXT['waiting_refusing' if refusing else 'waiting_hint'], gap=8)
        self.checkbox(command=lambda: self.on_refuse(self.refuse.get()))
        if self.can_hide:
            self.button(TEXT['hide_waiting'], self.hide)
        self.button(TEXT['quit'], self.on_quit)

    # ---- Called by the host ---------------------------------------------------

    def show_sharing(self, session_id, viewer, address, route, activity):
        if self.view != session_id:     # A new connection always opens the window
            self.clear(session_id)
            self.refuse.set(False)
            self.draw_sharing(viewer, address, route, activity)
            self.present()
        elif self.live['activity'].cget('text') != self.activity(activity):
            self.live['activity'].configure(text=self.activity(activity))

    def show_waiting(self, refusing):
        """Nobody is connected. Stay out of the way unless there is no tray."""
        if self.view != 'waiting':
            self.clear('waiting')
            self.draw_waiting(refusing)
            self.hide() if self.can_hide else self.present()
        self.refuse.set(refusing)
        text = TEXT['waiting_refusing' if refusing else 'waiting_hint']
        if self.live['hint'].cget('text') != text:
            self.live['hint'].configure(text=text)

    def tray_changed(self, available):
        if available != self.can_hide:
            self.can_hide = available
            self.view = None           # Redrawn by the host's next update

    def open(self):
        """Bring the current view back, for example from the tray icon."""
        self.present()
        self.root.focus_force()

    def close(self):
        """Tk must be freed on this thread. Anywhere else it aborts the program."""
        self.root.destroy()
        self.root = self.box = self.refuse = self.icon = None
        self.live = {}
        gc.collect()

    # ---- Buttons --------------------------------------------------------------

    def stop(self):
        if 'stop' in self.live:
            self.live['stop'].configure(text=TEXT['stopping'], state='disabled')
            self.on_stop(self.refuse.get())

    def hide(self):
        if self.can_hide:
            self.root.withdraw()
        else:
            self.root.iconify()

    # ---- Building blocks ------------------------------------------------------

    def px(self, value):
        return int(value * self.scale)

    @staticmethod
    def activity(items):
        return TEXT['in_use'].format(items=', '.join(items)) if items else TEXT['nothing']

    def clear(self, view):
        if self.box is not None:
            self.box.destroy()
        self.view, self.live = view, {}
        self.box = tk.Frame(self.root, bg=COLORS['background'], padx=self.px(SIZES['padding']), pady=self.px(SIZES['padding'] - 4))
        self.box.pack(fill='both', expand=True)

    def label(self, text, size=None, color='text', bold=False, gap=0):
        widget = tk.Label(self.box, text=text, bg=COLORS['background'], fg=COLORS[color], justify='left', anchor='w',
                          font=(self.font, size or SIZES['body'], 'bold' if bold else 'normal'),
                          wraplength=self.px(SIZES['width']))
        widget.pack(fill='x', pady=(self.px(gap), 0))
        return widget

    def checkbox(self, command=None):
        widget = tk.Checkbutton(self.box, text=TEXT['refuse'], variable=self.refuse, command=command,
                                bg=COLORS['background'], fg=COLORS['text'], selectcolor=COLORS['button'],
                                activebackground=COLORS['background'], activeforeground=COLORS['text'],
                                font=(self.font, SIZES['body'], 'bold'), anchor='w', cursor='hand2', borderwidth=0,
                                highlightthickness=self.px(2), highlightbackground=COLORS['background'],
                                highlightcolor=COLORS['focus'], takefocus=True)
        widget.pack(fill='x', pady=(self.px(12), 0))
        self.live['refuse'] = widget

    def button(self, text, command, kind='button', size=None, tall=6):
        widget = tk.Button(self.box, text=text, command=command, bg=COLORS[kind], fg=COLORS[kind + '_text'],
                           activebackground=COLORS[kind], activeforeground=COLORS[kind + '_text'],
                           disabledforeground=COLORS[kind + '_text'], relief='flat', borderwidth=0, cursor='hand2',
                           font=(self.font, size or SIZES['button'], 'bold'), pady=self.px(tall),
                           highlightthickness=self.px(3), highlightbackground=COLORS['background'],
                           highlightcolor=COLORS['focus'], takefocus=True)
        widget.bind('<Return>', lambda event: widget.invoke())
        widget.pack(fill='x', pady=(self.px(14), 0))
        return widget

    def present(self):
        """Bottom right, above other windows, without taking the keyboard."""
        self.root.update_idletasks()
        x = self.root.winfo_screenwidth() - self.root.winfo_reqwidth() - self.px(24)
        y = self.root.winfo_screenheight() - self.root.winfo_reqheight() - self.px(88)
        self.root.geometry(f'+{max(0, x)}+{max(0, y)}')
        self.root.deiconify()
        self.root.attributes('-topmost', True)
        self.root.lift()


def preview(view='sharing'):
    """Show a layout with made-up details. Nothing is shared."""
    popup = HostPopup(lambda refuse: popup.root.destroy(), lambda refuse: popup.show_waiting(refuse), lambda: popup.root.destroy())
    if view == 'waiting':
        popup.can_hide = False
        popup.show_waiting(False)
    else:
        popup.show_sharing('preview', 'sample-viewer', '100.64.0.10', 'Tailscale', ['Screen', 'Terminal'])
    return popup


if __name__ == '__main__':
    preview(*sys.argv[1:2]).root.mainloop()
