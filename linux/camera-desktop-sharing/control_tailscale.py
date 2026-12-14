"""Local Tailscale client status and viewer device picker."""
import ipaddress
import json
import os
from pathlib import Path
import shutil
import subprocess

NETWORK = ipaddress.IPv4Network('100.64.0.0/10')
ROUTE = 'Tailscale'


def cli_path():
    if os.name == 'nt':
        # Do not search for executables beside a downloaded viewer.
        cli = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Tailscale' / 'tailscale.exe'
    else:
        cli = shutil.which('tailscale')
    return cli if cli and Path(cli).is_file() else None


def _status():
    cli = cli_path()
    try:
        if not cli:
            raise FileNotFoundError
        result = subprocess.run(
            [cli, 'status', '--json'], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, check=True, timeout=5,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return json.loads(result.stdout)
    except FileNotFoundError:
        raise ValueError('Install Tailscale on this viewer, then refresh the device list.') from None
    except (OSError, subprocess.SubprocessError, ValueError):
        raise ValueError('Cannot read Tailscale status. Open Tailscale, connect and refresh.') from None


def devices():
    status = _status()
    if not isinstance(status, dict) or status.get('BackendState') != 'Running':
        raise ValueError('Connect this viewer to Tailscale, then refresh the device list.')
    peers = status.get('Peer') or {}
    if not isinstance(peers, dict):
        raise ValueError('Unexpected Tailscale status. Update Tailscale and refresh.')
    items = []
    for peer in peers.values():
        if not isinstance(peer, dict) or not isinstance(peer.get('ID'), str) or not peer['ID']:
            continue
        addresses = peer.get('TailscaleIPs')
        if not isinstance(addresses, list):
            continue
        for address in addresses:
            if not isinstance(address, str):
                continue
            try:
                ip = ipaddress.IPv4Address(address)
            except ValueError:
                continue
            if ip in NETWORK:
                name = peer.get('DNSName') or peer.get('HostName') or ''
                label = name.split('.')[0] if isinstance(name, str) else ''
                items.append(dict(id=peer['ID'], name=label or 'Device', ip=str(ip),
                                  offline=peer.get('Online') is False))
                break
    return sorted(items, key=lambda d: (d['offline'], d['name'].casefold(), d['ip']))


def selected_ip(device_id):
    # Re-read local state so a stale selection cannot target a reassigned IP.
    if device_id:
        for device in devices():
            if device['id'] == device_id:
                return device['ip']
    raise ValueError('Refresh the list and select a Tailscale device.')


def preferred_peer(peers, preferred=None):
    """Choose one unambiguous target from local status, without probing peers."""
    if preferred:
        return next((d for d in peers if d['id'] == preferred), None)
    named = [d for d in peers if d['name'].casefold().startswith('roomcam-')]
    candidates = named or peers
    if len(candidates) == 1:
        return candidates[0]
    return None
