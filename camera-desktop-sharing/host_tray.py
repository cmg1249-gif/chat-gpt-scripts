"""The host's tray icon: shows the state and always offers Stop Sharing."""
import os
import sys
import threading


class Tray:
    def __init__(self, on_open, on_stop, on_quit):
        if sys.platform.startswith('linux'):
            os.environ.setdefault('PYSTRAY_BACKEND', 'xorg')
        import pystray
        self.sharing = False
        self.failed = False
        self.ready = threading.Event()
        # Clicking the icon opens the panel with its Stop Sharing button. X11
        # trays support only that click; Windows also shows this menu.
        self.icon = pystray.Icon('roomcam-control', self.image(False), 'RoomCam', menu=pystray.Menu(
            pystray.MenuItem('Open RoomCam', lambda: on_open(), default=True),
            pystray.MenuItem('Stop Sharing', lambda: on_stop(), enabled=lambda item: self.sharing),
            pystray.MenuItem('Quit RoomCam', lambda: on_quit())))
        threading.Thread(target=self._run, daemon=True).start()

    @staticmethod
    def image(sharing):
        from PIL import Image, ImageDraw
        color = '#ff9d95' if sharing else '#65e3a0'
        image = Image.new('RGB', (64, 64), '#172b3a')
        draw = ImageDraw.Draw(image)
        draw.rectangle((10, 12, 54, 45), outline=color, width=4)
        draw.ellipse((24, 22, 40, 38), fill=color)
        return image

    def _run(self):
        try:
            self.icon.run(setup=self._setup)
        except Exception:  # noqa: BLE001 - the panel stays visible instead
            self.failed = True
        finally:
            self.ready.set()

    def _setup(self, icon):
        try:
            icon.visible = True
        except Exception:  # noqa: BLE001
            self.failed = True
        self.ready.set()

    @property
    def available(self):
        # pystray's X11 backend accepts a missing tray without an error.
        return self.ready.is_set() and not self.failed and getattr(self.icon, '_systray_manager', True) is not None

    def update(self, title, sharing):
        if not self.available:
            return
        if sharing != self.sharing:
            self.sharing = sharing
            self.icon.icon = self.image(sharing)
            self.icon.update_menu()
        if self.icon.title != title[:127]:
            self.icon.title = title[:127]

    def close(self):
        if self.ready.wait(3) and not self.failed:
            self.icon.stop()
