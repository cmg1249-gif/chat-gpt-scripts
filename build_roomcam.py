"""Build webcam_server and viewer for the current platform.

Run from a Python 3.12 environment holding that platform's requirements.txt:

    python build_roomcam.py --cloudflared PATH [--portaudio PATH] [--output DIR]
"""
import argparse
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
WINDOWS = sys.platform == 'win32'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--cloudflared', type=Path, required=True, help='Official cloudflared binary for this platform')
    parser.add_argument('--portaudio', type=Path, default=Path('/usr/lib/x86_64-linux-gnu/libportaudio.so.2'))
    parser.add_argument('--source', type=Path, default=ROOT / ('camera-desktop-sharing' if WINDOWS else 'linux/camera-desktop-sharing'))
    parser.add_argument('--output', type=Path, default=ROOT / 'dist')
    parser.add_argument('--work', type=Path, default=ROOT / '.build')
    options = parser.parse_args()
    source, output, work = options.source.resolve(), options.output.resolve(), options.work.resolve()
    work.mkdir(parents=True, exist_ok=True)

    def freeze(name, entry, *flags):
        subprocess.run([sys.executable, '-m', 'PyInstaller', '--onefile', '--noconfirm', '--clean',
                        '--distpath', str(output), '--workpath', str(work), '--specpath', str(work),
                        '--name', name if WINDOWS else name + '.elf', *flags, entry], check=True, cwd=source,
                       env=dict(os.environ, PYINSTALLER_CONFIG_DIR=str(work / 'cache')))

    host = ['--add-binary', f'{options.cloudflared.resolve()}:.', '--add-data', f'{source / "page.html"}:.']
    if WINDOWS:
        import winpty
        host += ['--windowed', '--hidden-import', 'pystray._win32']
        for name in ('OpenConsole.exe', 'winpty-agent.exe', 'conpty.dll', 'winpty.dll'):
            binary = Path(winpty.__file__).parent / name
            if binary.is_file():
                host += ['--add-binary', f'{binary}:winpty']
    else:
        host += ['--hidden-import', 'pystray._xorg', '--runtime-hook', str(source / 'linux_audio_runtime.py'),
                 '--add-binary', f'{options.portaudio.resolve()}:.']
    freeze('webcam_server', 'webcam_server.py', *host)
    freeze('viewer', 'control_listener.py', '--add-data', f'{source / "control.html"}:.', '--add-data', f'{source / "assets"}:assets')


if __name__ == '__main__':
    main()
