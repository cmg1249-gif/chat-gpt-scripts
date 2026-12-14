# RoomCam Control Center — 3.0.4 preview

This owner build restores the v2.0.2 setup experience with a browser dashboard, camera/desktop and audio controls, an interactive PowerShell or Bash terminal, and independent internet routes. Windows and Linux hosts and viewers can be mixed.

## Start

1. On a sharing computer you are authorized to administer, download and run **webcam_server.exe** (Windows) or **webcam_server.elf** (Linux). It shows a system tray icon with activity status and **Stop sharing and close shell**. No pairing window, code, approval click or viewer-generated host package is required. Camera, microphone, desktop sound and shell start off.
2. On the viewing computer, run **viewer.exe** or **viewer.elf**. Enter a username and your **private connection password**, then click **Connect to computer**. On the owner's configured viewer, leave the password blank to use the privately saved credential. This also works for a first-ever internet connection.
3. Use **Start viewing**, the audio buttons, or **Terminal → Open terminal**. Shell commands execute on the sharing computer with the sharing user's permissions.
4. Use **Disconnect** to stop capture and close the shell, or use **Stop** from the host's tray. Closing a browser tab alone does not stop the host. The shell closes after 15 minutes without keyboard input.

The public downloads contain the owner's **public verification key only**. The private credential is supplied separately to the owner and never published. These executables accept only that owner's credential; arbitrary newly chosen passwords do not work. An additional authorized viewer can enter the same private credential in its password field, or privately store it as `owner-password.txt` in `%LOCALAPPDATA%/RoomCam/listener` (Windows) or `~/.local/share/RoomCam/listener` (Linux). No credential file belongs on the sharing computer. Keep the private credential and backups private. Changing the owner key requires a matching host build.

Use matching **3.0.4 preview** applications. The host ignores adjacent 3.0.2 private-package settings in its normal control-center mode. Old code/package endpoints remain for legacy diagnostic fixtures; production owner hosts reject first-claim pairing.

## Tailscale viewer variant

For **new registrations**, use this branch's tray host and viewer. [Follow the enrollment guide](TAILSCALE.md). The [original v3.0.3 host](https://github.com/cmg1249-gif/chat-gpt-scripts/releases/tag/v3.0.3) remains compatible with the device picker on machines already connected to Tailscale.

### Build both applications

From the repository root use Python 3.12 with the platform requirements and Go 1.27.5. Place the official platform cloudflared binary in the corresponding camera-desktop-sharing directory. Use cloudflared.exe on Windows or cloudflared on Linux. Linux also needs Tk, X11, a system tray and libportaudio.so.2. The build includes the Go component and the browser dashboard.

```sh
python sync_control_center.py
python build_tailscale.py
```

The output is in the platform's dist directory. Use `--portaudio PATH` for a nonstandard Linux library path. The older build scripts omit the embedded Tailscale component. Run `python -m unittest test_control test_profiles test_owner test_tailscale test_enrollment` from the platform directory.

### Connect an existing device

1. Connect both computers to [Tailscale](https://tailscale.com/download). The sharing computer must be visible to the viewer and allow TCP 2220 from it. Start the usual **webcam_server** on that computer.
2. Open the Tailscale variant of the viewer. Use your existing RoomCam username and private owner password, or leave the password blank if already saved.
3. Open **Connection options** and choose **Tailscale only**. Under **Sharing computer**, choose the device by name and IPv4 address, then click **Connect to computer**. The connection badge should read **Tailscale**.

**Refresh devices** reads [`tailscale status --json`](https://tailscale.com/docs/reference/tailscale-cli#status) locally. Windows expects the standard installation at `%ProgramFiles%\Tailscale\tailscale.exe`. Linux needs `tailscale` on the viewer's PATH. The list includes visible peers with [Tailscale IPv4 addresses](https://tailscale.com/docs/concepts/tailscale-ip-addresses), including devices that may not be running RoomCam. It does not probe those computers. The viewer checks the selected device ID again before connecting. If the list is empty, check the Tailscale account, device visibility and IPv4 availability. If the device is listed but unreachable, check its online state, RoomCam, tailnet access rules and host firewall for TCP 2220.

The viewer uses the existing pinned TLS connection and owner login. Tailscale only makes no LAN broadcast or RoomCam internet discovery requests. It stays on the selected endpoint if a read fails. Automatic tries Tailscale first and falls back to LAN, Cloudflare and Pinggy. Reconnect after a host restart. The host's existing LAN and internet routes remain available.

### Run or build the dashboard viewer

Use Python 3.12 in `camera-desktop-sharing` on Windows or `linux/camera-desktop-sharing` on Linux. The browser-only build uses the same dashboard entry point as a normal launch of `viewer.py` and omits the optional legacy player. Use a fresh virtual environment.

```sh
python -m pip install Flask==3.1.3 cryptography==50.0.2 certifi==2026.7.22 pyinstaller==6.22.3
python control_listener.py
```

To create a standalone executable, stop the viewer and run the appropriate command in the same directory.

```powershell
python -m PyInstaller --onefile --name RoomCam-Tailscale-v3.0.4 --add-data "control.html;." --add-data "assets;assets" control_listener.py
```

```sh
python -m PyInstaller --onefile --name RoomCam-Tailscale-v3.0.4.elf --add-data "control.html:." --add-data "assets:assets" control_listener.py
```

For the eight Tailscale tests run `python -m unittest test_tailscale`. The tests use simulated Tailscale status and a loopback TLS server with a disposable owner credential. For a live check, connect to an authorized second device, verify the **Tailscale** badge, then disconnect and confirm the viewer returns to **Offline**.

## Connections

- **Automatic** tries a selected or remembered Tailscale device first, then LAN, Cloudflare and an independent Pinggy encrypted relay. Without a saved choice it can identify one RoomCam-named peer or a sole peer. [Selection and registration details](TAILSCALE.md)
- LAN uses encrypted TCP **2220** and UDP **2220** discovery. An optional host IPv4 address can be entered in the viewer if broadcast discovery is blocked. Firewall rules and school Wi-Fi isolation can still prevent LAN access.
- Cloudflare has QUIC/HTTP2 transport fallback over UDP/TCP **7844**. Pinggy uses the system's OpenSSH client (`ssh` and `ssh-keygen`) on TCP **443**, with a disposable SSH identity. The app does not install OpenSSH. The relay forwards host TLS; no browser certificate exception is needed. Networks allowing only browser HTTPS may still block SSH on 443.
- Both internet providers currently use **ntfy.sh** for discovery. This is a remaining shared dependency. If discovery or both relays are blocked, ordinary internet access alone does not guarantee a connection. Free Pinggy tunnels expire after an hour; the app reconnects and advertises a new address. Interrupted audio/video streams may need restarting.
- Read-only operations can recover through another route. An authenticated proof from the current host permits reuse of the current session without closing its shell. A host restart requires fresh authorization. Shell commands are never replayed automatically after a connection error.

## Authorization

The viewer signs a fresh, one-use host challenge with Ed25519. A separately generated session password is encrypted to that challenge's X25519 key using HKDF and AES-GCM, and the ciphertext is included in the signature. The signature binds the destination URL and host certificate. The host rejects public tunnel destinations that it does not own; the viewer checks that LAN/Pinggy terminate TLS at the same host supplying the challenge. The private owner credential never leaves the viewer. Wrong signatures, changed payloads, expired challenges and replays are rejected. Each new login rotates the host's API password and closes previous capture and shell activity.

Discovery records are public candidates, not proof of a host's identity. They can be spoofed or blocked. They contain neither the owner credential nor an API password. A spoofed discovery endpoint cannot relay a login proof to another host and obtain its encrypted API password. The local gateway uses a one-use launch token, HttpOnly SameSite cookie, CSRF token, loopback Host/Origin checks and a restricted proxy. The tray makes capture/shell activity visible and provides local Stop. There is no elevation or persistence installation.

Automatic discovery is intended for one active sharing host per owner build. With several hosts running under the same credential, it may choose another owned host; stop other hosts or use the explicit LAN IPv4 option. Named selection of multiple internet hosts is not implemented. Connecting a second viewer to the same host replaces its previous session and closes its old capture/shell.

## Linux and diagnostics

Linux binaries target x86_64 Ubuntu 24.04/WSL2, glibc 2.39. Desktop capture needs X11; native Wayland capture is unsupported. System audio requires PulseAudio/PipeWire-Pulse and `pactl` / `parec`. A VM with no audio device may return an explicit audio-backend error.

Extract the Linux bundle with executable permissions preserved. Normal host operation requires a working tray. `--headless` is an explicit command-line diagnostic option. `CheckConnection` exercises generated media without capturing a real camera, desktop or microphone; `--self-test` runs regression tests, `--internet` tests Cloudflare and `--relay` tests Pinggy. See **verification/OWNER-LOGIN.md** for this release's checks and limits, and **verification/REDUNDANCY.md** for the earlier transport checks.

Source requires Python 3.12 and the platform requirements. Build with `camera-desktop-sharing/build.ps1` or `linux/camera-desktop-sharing/build.sh`; synchronize common modules with `python sync_control_center.py`.
