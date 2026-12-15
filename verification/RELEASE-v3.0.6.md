# RoomCam 3.0.6 preview — verification

Built on v3.0.3. Nothing from v3.0.4 is included.

## Automated checks

Run from source on Windows 11 and Ubuntu 24.04 with a throwaway owner key:

| Suite | Windows | Linux |
|---|---|---|
| Login, gateway, profiles | 60 passed | 60 passed |
| Popup, Stop, refuse-next, Tailscale order, clock differences | 24 passed | 24 passed |
| Nothing left running after a forced close | 1 passed | 1 passed |
| Media, cursor and platform | 33 passed | 32 passed |

## Packaged programs

Run with the same source and a throwaway owner key, on a Windows 11 VM, a Kali VM and a physical Windows PC:

- Windows viewer to Windows host, and Windows viewer to Linux host: automatic local connection in about half a second, live desktop video and a terminal command. Real mouse clicks ticked the box and pressed Stop. The next login was refused and the one after it was accepted.
- Linux viewer to Windows host, using the dashboard in Chromium: login, live desktop, and return to the login form when Stop was pressed on the host.
- Windows viewer to Windows host over Cloudflare: login and a terminal command.
- A forced close ended the internet tunnels on both platforms.

All four published programs were also started and answered correctly. They differ from the tested programs only in the owner's public key.

## Fixed during testing

- A host whose clock was more than two minutes off could not be found. One VM was two hours off. Clock differences no longer matter.
- A forced close could leave the internet tunnels running.

## Not tested

- **A live Tailscale connection.** No test computer was signed in to Tailscale. The order, peer selection and fallback were tested with simulated Tailscale status.
- A real camera, microphone or desktop sound in this version. That code is unchanged from v3.0.3.
- Pinggy logins, Wayland, and Linux distributions other than Ubuntu 24.04 and Kali.
