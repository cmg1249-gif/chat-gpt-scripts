"""Find RoomCam hosts over the viewer's existing Tailscale connection.

Read-only: it asks the installed client which computers are online, then asks
each one's RoomCam port for its public identity. It never signs in to
Tailscale, changes its settings, or sends the master password.
"""
from concurrent.futures import ThreadPoolExecutor
import ipaddress
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ADDRESSES = ipaddress.IPv4Network('100.64.0.0/10')
ROUTE = 'Tailscale'
MOST_COMPUTERS = 64


def is_tailscale(address):
    try:
        return ipaddress.IPv4Address(address) in ADDRESSES
    except ValueError:
        return False


def client():
    if sys.platform == 'win32':
        # A fixed location, so a file beside the viewer is never run instead.
        path = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Tailscale' / 'tailscale.exe'
        return str(path) if path.is_file() else None
    return shutil.which('tailscale')


def online_computers():
    """IPv4 addresses of the other computers that are online on the tailnet."""
    program = client()
    if not program:
        raise ValueError('not installed on this viewer')
    env = os.environ.copy()
    if getattr(sys, 'frozen', False):
        # Run the system's program with the system's libraries.
        original = env.pop('LD_LIBRARY_PATH_ORIG', None)
        env.pop('LD_LIBRARY_PATH', None)
        if original:
            env['LD_LIBRARY_PATH'] = original
    try:
        result = subprocess.run([program, 'status', '--json'], stdin=subprocess.DEVNULL, capture_output=True,
                                timeout=5, env=env, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        status = json.loads(result.stdout)
        if status.get('BackendState') != 'Running':
            raise ValueError
        found = []
        for peer in (status.get('Peer') or {}).values():
            # Commercial exit nodes are listed as peers but are not computers of yours.
            if not peer.get('Online') or str(peer.get('DNSName', '')).rstrip('.').endswith('.mullvad.ts.net'):
                continue
            found.extend([ip for ip in peer.get('TailscaleIPs') or [] if is_tailscale(ip)][:1])
        return found[:MOST_COMPUTERS]
    except (OSError, subprocess.SubprocessError, ValueError, AttributeError, TypeError) as exc:
        raise ValueError('not connected on this viewer') from exc


def find_tailscale(owner):
    """Every online computer that is running this owner's RoomCam host."""
    from control_protocol import direct_candidate, distinct_hosts

    def probe(address):
        try:
            return direct_candidate(address, '', owner=owner)
        except (OSError, ValueError):
            return None

    addresses = online_computers()
    if not addresses:
        return []
    with ThreadPoolExecutor(max_workers=min(32, len(addresses))) as pool:
        return distinct_hosts(item for item in pool.map(probe, addresses) if item)
