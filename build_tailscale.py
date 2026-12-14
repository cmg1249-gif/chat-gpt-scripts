"""Build RoomCam's tray host and browser viewer for the current platform."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

root = Path(__file__).resolve().parent
win = sys.platform == 'win32'
source = root / ('camera-desktop-sharing' if win else 'linux/camera-desktop-sharing')
ext = '' if win else '.elf'
helper = 'roomcam-node.exe' if win else 'roomcam-node'


def build():
    args = argparse.ArgumentParser()
    args.add_argument('--artifacts', type=Path, default=source,
                      help='Location of cloudflared and optional prebuilt roomcam-node')
    args.add_argument('--prebuilt-node', action='store_true')
    args.add_argument('--output', type=Path, default=source / 'dist')
    args.add_argument('--portaudio', type=Path, default=Path('/usr/lib/x86_64-linux-gnu/libportaudio.so.2'))
    args.add_argument('--target', choices=['both', 'viewer', 'host'], default='both')
    opts = args.parse_args()
    out, artifacts = opts.output.resolve(), opts.artifacts.resolve()
    temp = out.parent / ('.build-' + out.name)
    temp.mkdir(exist_ok=True, parents=True)
    os.environ['PYINSTALLER_CONFIG_DIR'] = str(temp / 'cache')

    def freeze(name, entry, *flags):
        subprocess.run([sys.executable, '-m', 'PyInstaller', '--onefile', '--noconfirm',
                        '--distpath', str(out), '--specpath', str(temp), '--workpath', str(temp),
                        '--name', name + ext, *flags, entry], check=True, cwd=source)

    if opts.target != 'viewer':
        node = artifacts / helper if opts.prebuilt_node else temp / helper
        if not opts.prebuilt_node:
            subprocess.run(['go', 'build', '-trimpath', '-buildvcs=false', '-ldflags', '-s -w',
                            '-o', str(node), '.'], cwd=root / 'tailscale-node', check=True,
                           env=dict(os.environ, CGO_ENABLED='0'))
        cloud = artifacts / ('cloudflared.exe' if win else 'cloudflared')
        flags = ['--add-binary', f'{node}:.', '--add-binary', f'{cloud}:.',
                 '--add-data', f'{source / "page.html"}:.']
        if win:
            import winpty
            flags += ['--windowed', '--hidden-import', 'pystray._win32']
            for dll in ('OpenConsole.exe', 'winpty-agent.exe', 'conpty.dll', 'winpty.dll'):
                binary = Path(winpty.__file__).parent / dll
                if binary.is_file():
                    flags += ['--add-binary', f'{binary}:winpty']
        else:
            flags += ['--hidden-import', 'pystray._xorg', '--runtime-hook', str(source/'linux_audio_runtime.py'),
                      '--add-binary', f'{opts.portaudio}:.']
        freeze('webcam_server', 'webcam_server.py', *flags)
    if opts.target != 'host':
        freeze('viewer', 'control_listener.py', '--add-data', f'{source / "control.html"}:.',
               '--add-data', f'{source / "assets"}:assets')


if __name__ == '__main__':
    build()
