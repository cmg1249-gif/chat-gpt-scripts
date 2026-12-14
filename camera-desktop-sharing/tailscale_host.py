"""One pending registration per host, approved locally and completed in the viewer."""
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import threading
import time

from control_tailscale import NETWORK, cli_path, _status

CODE = re.compile(r'[A-Za-z0-9_-]{6,128}')
LAN = tuple(map(ipaddress.IPv4Network, ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')))


def local_address(address):
    try:
        ip = ipaddress.IPv4Address(address)
        return any(ip in block for block in LAN)
    except ValueError:
        return False


def state_directory():
    base = Path(os.environ.get('LOCALAPPDATA') or Path.home() / '.local/share')
    return base / 'RoomCam' / 'tailscale-host'


def lock_state(directory):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name != 'nt':
        directory.chmod(0o700)
    lock = (directory / 'instance.lock').open('a+b')
    try:
        if os.name == 'nt':
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return lock
    except OSError:
        lock.close()
        raise


def device_name(directory):
    path = directory / 'device-name'
    if not path.exists():
        path.write_text('roomcam-' + secrets.token_hex(4), encoding='ascii')
    name = path.read_text(encoding='ascii')
    if not re.fullmatch(r'roomcam-[0-9a-f]{8}', name):
        raise ValueError('Invalid device name')
    return name


def node_path():
    root = Path(getattr(sys, '_MEIPASS', Path(__file__).parent))
    return root / ('roomcam-node.exe' if os.name == 'nt' else 'roomcam-node')


def native_status():
    """An installed client owns its own registration, even when disconnected."""
    if not cli_path():
        return None
    try:
        info = _status()
        if info.get('BackendState') == 'Running':
            for value in info.get('TailscaleIPs') or []:
                if ipaddress.ip_address(value) in NETWORK:
                    return dict(state='native', ip=value)
        if info.get('BackendState') == 'NeedsLogin':
            return None
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return dict(state='paused')


class Enrollment:
    def __init__(self, port, directory=None):
        self.directory = directory or state_directory()
        self.port = port
        self.guard = threading.RLock()
        self.process = self.lock = self.session = self.code = None
        self.deadline = 0
        self.info = dict(state='idle')
        self.closed = False

    def resume(self):
        with self.guard:
            if self.closed:
                return
            native = native_status()
            if native:
                self.info = native
            elif (self.directory / 'enabled').is_file():
                self._start()

    def exchange(self, action, address, password):
        token = hashlib.sha256((address + ':' + password).encode()).digest()
        with self.guard:
            self.expire()
            if self.closed:
                return dict(state='unavailable')
            if action == 'request' and not self.session and not self.process:
                native = native_status()
                if native:
                    self.info = native
                else:
                    self.session = token
                    self.deadline = time.monotonic() + 120
                    self.info = dict(state='consent', address=address)
            if self.session and self.session != token:
                raise PermissionError
            if action == 'cancel' and self.session:
                self._stop()
            result = dict(self.info)
            if self.session and self.code:
                result['code'] = self.code
            return result

    def allow(self):
        with self.guard:
            self.expire()
            if self.info['state'] == 'consent':
                self._start()

    def _start(self):
        try:
            self.lock = lock_state(self.directory)
            name = device_name(self.directory)
            env = {k:v for k,v in os.environ.items() if not k.upper().startswith(('TS_', 'TSNET_'))}
            p = self.process = subprocess.Popen(
                [str(node_path()), str(self.directory), name, str(self.port)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), env=env)
            self.info = dict(state='starting', name=name)
            self.deadline = time.monotonic() + 600
            threading.Thread(target=self._read, args=(p, name), daemon=True).start()
        except (ValueError, OSError):
            self._stop('failed')

    def _read(self, process, name):
        try:
            for line in process.stdout:
                with self.guard:
                    if process is not self.process:
                        return
                    self._event(json.loads(line), name)
        except (OSError, ValueError, TypeError, AttributeError):
            pass
        finally:
            with self.guard:
                if self.process is process:
                    self._stop('failed')

    def _event(self, event, name):
        state = event.get('State')
        self.code = None
        if state == 'Running':
            ip = ipaddress.IPv4Address(event.get('IP'))
            if ip not in NETWORK:
                raise ValueError('IPv4 required')
            (self.directory / 'enabled').touch(mode=0o600)
            self.deadline = 0
            self.session = None
            self.info = dict(state='online', name=event.get('Name', name), ip=str(ip))
        elif state in ('NeedsLogin', 'NeedsMachineAuth'):
            if not self.session:
                (self.directory / 'enabled').unlink(missing_ok=True)
                self._stop('expired')
            elif state == 'NeedsMachineAuth':
                self.info = dict(state='admin', name=name)
            elif CODE.fullmatch(event.get('Code', '')):
                self.code = event['Code']
                self.info = dict(state='login', name=name)
            else:
                self.info = dict(state='starting', name=name)
        elif self.info['state'] == 'online':
            self.info = dict(state='reconnecting', name=name)

    def expire(self):
        with self.guard:
            if self.deadline and time.monotonic() >= self.deadline:
                self._stop('expired')

    def cancel_pending(self):
        with self.guard:
            if self.session:
                self._stop()

    def disable(self):
        with self.guard:
            self._stop()
            (self.directory / 'enabled').unlink(missing_ok=True)

    def _stop(self, state='idle'):
        process, self.process = self.process, None
        self.code = self.session = None
        self.deadline = 0
        self.info = dict(state=state)
        if process:
            process.stdin.close()
            try:
                process.wait(timeout=4)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            process.stdout.close()
        if self.lock:
            self.lock.close()
            self.lock = None

    def close(self):
        with self.guard:
            self.closed = True
            self._stop()


def tray_icon(pystray, image, close, enrollment):
    if enrollment:
        def options():
            info = enrollment.info
            if info['state'] == 'consent':
                return [('Allow Tailscale setup from ' + info['address'], enrollment.allow),
                        ('Decline Tailscale setup', enrollment.cancel_pending)]
            if info['state'] in ('online', 'reconnecting'):
                return [('Disable RoomCam Tailscale', enrollment.disable)]
            if info['state'] in ('starting', 'login', 'admin'):
                return [('Cancel Tailscale setup · ' + info['name'], enrollment.cancel_pending)]
            return []

        def items():
            for label, action in options():
                yield pystray.MenuItem(label, action)
            yield pystray.MenuItem('Stop sharing and close shell', close, default=True)

        if pystray.Icon.HAS_MENU is False:
            # pystray's Xorg backend only implements left-click. Keep that
            # action as Stop and provide a context menu on right-click.
            class XorgTray(pystray.Icon):
                def _on_button_press(self, event):
                    if event.detail != 3:
                        return super()._on_button_press(event)
                    import tkinter as tk
                    root = tk.Tk()
                    root.withdraw()
                    try:
                        menu = tk.Menu(root, tearoff=False)
                        for label, action in options():
                            menu.add_command(label=label, command=action)
                        menu.add_command(label='Stop sharing and close shell', command=lambda: close(self))
                        menu.bind('<Unmap>', lambda e: root.after_idle(root.quit))
                        menu.tk_popup(event.root_x, event.root_y)
                        root.mainloop()
                    finally:
                        root.destroy()
            return XorgTray('roomcam-control', image, 'RoomCam starting', menu=pystray.Menu(items))
        return pystray.Icon('roomcam-control', image, 'RoomCam starting', menu=pystray.Menu(items))
    return pystray.Icon('roomcam-control', image, 'RoomCam starting',
                        menu=pystray.Menu(pystray.MenuItem('Stop sharing and close shell', close, default=True)))
