# RoomCam · Tailscale enrollment preview

Use the **webcam_server** and **viewer** from this variant for new registrations. The v3.0.3 release has no enrollment endpoint. The viewer computer needs [Tailscale](https://tailscale.com/download) connected, with its CLI installed in the standard Windows location or available on the Linux PATH. Use the existing RoomCam owner login. No new RoomCam settings or registration keys are required.

## Already using Tailscale

Start **webcam_server** on the sharing computer. Automatic tries Tailscale, LAN, Cloudflare and Pinggy in order. It remembers the last successful Tailscale device. With multiple possible targets, select the intended computer in Connection options. Choose **Tailscale only** to prevent fallback to a different active host. A connected native Tailscale client takes priority. RoomCam doesn't create another device or change the native client's settings. If the existing client is stopped or unavailable, reconnect it and restart the host.

## Register a new host

1. Run **webcam_server** on a computer you own or are authorized to share. It stays in the system tray. The RoomCam owner can access the camera, desktop, audio and a terminal with the sharing user's permissions. These features start off.
2. Connect using your RoomCam owner login on the same private local network. Check that the connection badge reads **Local network** and verify the host name. If needed, choose **Local network only** and use the host's LAN IPv4 address.
3. In the viewer's **Overview**, select **Authorize Tailscale**. On the host, right-click the RoomCam tray icon and select **Allow Tailscale setup** for the expected viewer address within two minutes. This one-time consent is the only host interaction after launch. No host code, setup window or Tailscale account login appears.
4. Back in the viewer, click **Sign in to Tailscale**. Verify the displayed RoomCam device name against the host tray and the official login.tailscale.com page before approving. A tailnet administrator might also need to approve the device. Setup expires after ten minutes. Cancel from either end to stop pending setup.
5. When the viewer shows **Registered**, disconnect and choose **Connection options → Tailscale only**. Refresh devices if necessary and select the new RoomCam device. The **Tailscale** badge confirms the selected route. The initial LAN session stays on LAN until you reconnect.

## What changes on the computer

The bundled [tsnet](https://tailscale.com/docs/features/tsnet) component registers only RoomCam. It does not install a system VPN or an autostart service. Its per-user state is private. Never copy it to another machine or publish it. The state lives under %LOCALAPPDATA%/RoomCam/tailscale-host on Windows or ~/.local/share/RoomCam/tailscale-host on Linux.

**Stop sharing and close shell** stops the host and its embedded node. Relaunching resumes a completed registration. **Disable RoomCam Tailscale** stops the app-specific connection and turns off its automatic resume. To revoke membership, remove the device in the [Tailscale admin console](https://login.tailscale.com/admin/machines). A native Tailscale installation stays under its own management.

## Requirements and limits

- Enrollment needs an authenticated, direct HTTPS connection from a private LAN IPv4 address. Internet relays and Tailscale itself cannot initiate a new registration. Only the requesting viewer session receives the sign-in information.
- Tailnet rules and host network policy must permit TCP 2220. The original Automatic, LAN and internet routes remain. Selecting Tailscale only prevents viewer fallback. It does not turn off the host's existing internet routes.
- Linux builds target x86_64 Ubuntu 24.04 or compatible with X11 and a working system tray. Desktop capture on Wayland is unsupported.
- This preview has local tests and simulated registration coverage. A real two-computer Tailscale approval and media session still need testing.
