# RoomCam Control Center — 3.0.6 preview

Built on v3.0.3. The browser dashboard and master-password login are unchanged. This version tries Tailscale first, moves every setting to the viewer, and gives the sharing computer one clear window with a Stop button.

**This is an owner build. Only run `webcam_server` on a computer whose users know about it, and only if you want this build's owner to be able to see its screen and camera, hear its audio and use a terminal on it.** The correct master password connects without asking for approval.

## Start

1. On the sharing computer, run **webcam_server.exe** (Windows) or **webcam_server.elf** (Linux). There is nothing to set up: no settings file, options or password. It waits in the system tray. If the desktop has no tray, its window stays available instead.
2. On the viewing computer, run **viewer.exe** or **viewer.elf**. Enter a username and the master password, then click **Connect to computer**. If the viewer already has the password saved, leave the field blank.
3. Use **Start viewing**, the audio buttons, or **Terminal → Open terminal**. Terminal commands run with the sharing user's permissions. Camera, microphone, desktop sound and terminal all start off.
4. Click **Disconnect** when finished.

Use the 3.0.6 host and viewer together.

## On the sharing computer

A window opens every time someone connects. It shows who connected, where from, what they can do, and what is in use.

- **STOP SHARING** ends the connection, all capture and the terminal.
- **Refuse the next connection**: tick it before clicking Stop, and the next login is turned away once, even with the correct password. The one after that is accepted. Without the tick, the viewer can reconnect straight away.
- **Hide** closes the window while sharing continues. Click the tray icon to bring it back.
- The tray menu has **Open RoomCam**, **Stop Sharing** and **Quit RoomCam**. Quit to block all connections.

RoomCam does not start itself with the computer. A connection with no viewer activity ends after 15 minutes.

## Change the window

Everything about it is in `host_popup.py`: words in `TEXT`, colors in `COLORS`, sizes in `SIZES`. Preview it without starting RoomCam:

```
python host_popup.py
python host_popup.py waiting
```

## Connections

**Automatic** tries these in order:

1. **Tailscale**, if it is signed in on both computers. The viewer checks the online computers on your tailnet for RoomCam. It only reads Tailscale's status; it never signs in or changes settings.
2. **Local network**, over encrypted TCP **2220** with UDP **2220** discovery. Enter the host's IPv4 address in the viewer if discovery is blocked.
3. **Internet**, through Cloudflare and then Pinggy. Both use **ntfy.sh** for discovery. Pinggy needs the OpenSSH client on the sharing computer.

Windows may ask about firewall access the first time the host runs. Tailscale and local connections need it allowed for the network in use. A refused login is final for that attempt: the viewer does not retry it on another route.

If several of your computers are running RoomCam, the viewer asks for the IPv4 address of the one you want.

## Login security

The downloads contain only the owner's **public verification key**. The private credential is never published, and passwords you make up will not work. Another authorized viewer can enter it, or keep it as `owner-password.txt` in `%LOCALAPPDATA%\RoomCam\listener` (Windows) or `~/.local/share/RoomCam/listener` (Linux). Never put it on the sharing computer.

Each login signs a fresh one-use challenge bound to the destination and the host's certificate. Wrong, changed, expired or replayed logins are rejected. A new login replaces the previous one. Discovery records are public hints, not proof of identity.

## Linux

The binaries target x86_64 with glibc 2.39 or newer. Desktop capture needs X11; Wayland is unsupported. System sound needs PulseAudio or PipeWire-Pulse. Run `chmod +x` on each downloaded file.

## Build from source

Use Python 3.12, the platform's `requirements.txt`, PyInstaller and the official `cloudflared` binary:

```
python build_roomcam.py --cloudflared PATH
```

Edit shared files in `camera-desktop-sharing/`, then run `python sync_control_center.py` to copy them to the Linux folder. `webcam_server.py` and `test_combined.py` are kept separately for each platform.

See [release verification and limits](verification/RELEASE-v3.0.6.md).
