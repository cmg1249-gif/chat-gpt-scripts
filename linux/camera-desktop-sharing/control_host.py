"""Zero-configuration host: the viewer sets everything up, this computer can always stop it."""
import atexit
import hmac
import ipaddress
import json
import os
from pathlib import Path
import platform
import queue
import re
import secrets
import sys
import tempfile
import threading
import time
import urllib.parse

from flask import g, jsonify, request
from werkzeug.serving import make_server
from connection import Tunnel
from control_protocol import APP, PORT, Discovery, make_certificate, new_code, sign, topic_for, relay_url, connection_details
from control_terminal import Terminal
from control_profiles import VERSION
from control_owner import OwnerAuth, owner_topic, session_proof
from control_owner_public import OWNER_PUBLIC_KEY
import host_lifetime
from tailnet import is_tailscale

# With no contact for this long the viewer is gone, even if it lost power and
# never said goodbye. End the session so the popup stays truthful.
SESSION_IDLE_SECONDS = 900


class Session:
    def __init__(self, username, password, address, route):
        self.id = secrets.token_hex(8)
        self.username, self.password = username, password
        self.address, self.route = address, route

    def matches(self, auth):
        return bool(auth and hmac.compare_digest((auth.username or '').encode(), self.username.encode())
                    and hmac.compare_digest((auth.password or '').encode(), self.password.encode()))


class ControlHost:
    def __init__(self, server, profile=None, owner_public=None):
        self.server = server
        self.profile = profile
        self.code = profile['code'] if profile else new_code()
        self.owner_auth = OwnerAuth(owner_public, server.session_id) if owner_public else None
        if profile:
            server.PASSWORD = profile['password']
        self.terminal = Terminal()
        self.certificate = ''
        self.port = PORT
        self.lan_status = 'Starting'
        self.internet_status = 'Starting'
        self.tunnel = None
        self.started = time.monotonic()
        self.session = None             # The connected viewer
        self.ended = None               # (session, why) for the last one
        self.refuse_next = False        # Set by the checkbox in the popup
        self.epoch = 0                  # Changes whenever a session starts or ends
        self.last_contact = 0
        self.session_lock = threading.RLock()
        self.install_routes()

    # ---- Sessions -------------------------------------------------------------

    def begin_session(self, session):
        """Open access for a verified login, or return False to refuse it once."""
        with self.session_lock:
            if self.refuse_next:
                self.refuse_next = False
                self.server.log(f'Refused one connection from {session.username} ({session.address}, {session.route}).')
                return False
            self.end_session('A newer connection replaced this one.')
            self.epoch += 1
            self.session, self.last_contact = session, time.monotonic()
            self.server.USERNAME, self.server.PASSWORD = session.username, session.password
        self.server.log(f'{session.username} connected ({session.address}, {session.route}).')
        return True

    def stop_sharing(self, refuse_next):
        with self.session_lock:
            # Decide before revoking, so an instant reconnect cannot slip in.
            self.refuse_next = refuse_next
            self.end_session('Sharing was stopped on the other computer.')

    def end_session(self, why):
        """Revoke first, then switch everything off."""
        with self.session_lock:
            session, self.session = self.session, None
            if session:
                self.epoch += 1
                self.server.PASSWORD = None
                self.ended = (session, why)
            self.halt(why)
        if session:
            self.server.log('Sharing ended. ' + why)

    def halt(self, why):
        server = self.server
        server.desktop_wanted = False
        server.camera_wanted = False
        server.mic_wanted = False
        for action in (server.stop_camera, server.stop_mic, lambda: server.mixer.set_desktop(False), lambda: self.terminal.close(why)):
            try:
                action()
            except Exception as exc:  # noqa: BLE001 - one failure must not keep the rest on
                server.log(f'While stopping: {exc}')

    def expire_session(self):
        if self.session and time.monotonic() - self.last_contact > SESSION_IDLE_SECONDS:
            self.end_session('The viewer stopped responding.')

    def activity(self):
        """What the viewer is using now, for the host's own display."""
        server = self.server
        return [name for name, on in (
            ('Camera', server.camera is not None), ('Screen', server.desktop_wanted),
            ('Microphone', server.mic_stream is not None),
            ('Computer sound', server.mixer.desktop_subscription is not None),
            ('Terminal', self.terminal.read()['running'])) if on]

    def origin(self, endpoint):
        """Where a login came from, in words for the popup."""
        address = request.remote_addr or ''
        if self.tunnel and endpoint in self.tunnel.urls:
            return 'the internet', 'relay'
        if is_tailscale(address):
            return address, 'Tailscale'
        if address.startswith('127.'):
            return address, 'this computer'
        return address, 'local network'

    def fenced(self, chunks, epoch):
        """A stream belongs to the session that opened it."""
        try:
            for chunk in chunks:
                if epoch != self.epoch:
                    return
                self.last_contact = time.monotonic()
                yield chunk
        finally:
            if hasattr(chunks, 'close'):
                chunks.close()

    def identity(self, nonce=''):
        return sign(dict(app=APP, version=VERSION, owner=self.owner_auth.public if self.owner_auth else None, host=platform.node(), platform=platform.system(),
                         port=self.port, certificate=self.certificate, nonce=nonce,
                         created=int(time.time())), self.code)

    def advert(self, url):
        data = dict(app=APP, version=VERSION, url=url, created=int(time.time()), session=self.server.session_id)
        if self.owner_auth:
            data['owner'] = self.owner_auth.public
        if relay_url(url):
            data['certificate'] = self.certificate
        return sign(data, self.code)

    def connection_details(self):
        urls = getattr(self.tunnel, 'urls', [])
        if not urls:
            return None
        return connection_details(self.code, [self.advert(url) for url in urls])

    def endpoint_allowed(self, endpoint):
        if not isinstance(endpoint, str):
            return False
        if self.tunnel and endpoint in self.tunnel.urls:
            return True
        try:
            url = urllib.parse.urlsplit(endpoint)
            if url.scheme != 'https' or url.path or url.query or url.fragment or url.username or url.password or url.port != self.port:
                return False
            ipaddress.IPv4Address(url.hostname)
            # LAN endpoints are bound to this port and this host's TLS key.
            # The viewer checks the pinned certificate before signing a login.
            # Hostname DNS is not an interface inventory (notably on Linux/WSL).
            return True
        except (ValueError, OSError, TypeError):
            return False

    def install_routes(self):
        app, server = self.server.app, self.server

        def protect():
            if request.path == '/control/identity':
                return None
            if self.owner_auth and request.path in ('/pair-info', '/pair'):
                return jsonify(error='Use your private viewer password.'), 403
            if request.path in ('/pair-info', '/pair'):
                code = request.headers.get('X-RoomCam-Code', '')
                if not hmac.compare_digest(code.encode(), self.code.encode()):
                    return jsonify(error='Pairing code rejected. Use the code on this host.'), 403
            # Browsers talk only to the listener's loopback gateway. All host
            # changes require a custom header and refuse cross-origin requests.
            if request.method != 'GET':
                if request.headers.get('X-RoomCam-Control') != '1' or request.headers.get('Origin'):
                    return jsonify(error='Use the RoomCam listener to control this host.'), 403
            public = ('/pair-info', '/pair') if not self.owner_auth else ('/owner-challenge', '/owner-auth')
            if request.path in public:
                return None
            epoch = self.epoch
            if not server.is_authorized(request.authorization):
                session, why = self.ended or (None, '')
                if session and session.matches(request.authorization):
                    return jsonify(error=why), 401
                return jsonify(error='Connect from the viewer first.'), 401
            g.epoch = epoch
            self.last_contact = time.monotonic()
            return None

        def settle(response):
            epoch = g.get('epoch')
            if epoch is None:
                return response
            if epoch != self.epoch:
                # Stop Sharing landed while this request was running. Undo
                # anything it may have switched on.
                response.close()
                self.halt('Sharing stopped')
                return jsonify(error='Sharing has stopped.'), 401
            if request.path in ('/video', '/audio') and response.is_streamed:
                response.response = self.fenced(response.response, epoch)
            return response

        # Replace the legacy first-claim pairing gate for this new entry point.
        app.before_request_funcs[None] = [protect]
        app.after_request_funcs[None] = [settle]

        @app.get('/owner-challenge')
        def owner_challenge():
            if not self.owner_auth:
                return jsonify(error='Owner login unavailable'), 404
            try:
                endpoint = request.args.get('endpoint', '')
                if not self.endpoint_allowed(endpoint):
                    return jsonify(error='This address is not a route to this host.'), 403
                challenge = self.owner_auth.challenge(endpoint, self.certificate)
                challenge['version'] = VERSION
                if server.PASSWORD:
                    challenge['connection_proof'] = session_proof(challenge, server.PASSWORD)
                return jsonify(challenge)
            except RuntimeError as exc:
                return jsonify(error=str(exc)), 429

        @app.post('/owner-auth')
        def owner_auth():
            if not self.owner_auth:
                return jsonify(error='Owner login unavailable'), 404
            try:
                payload = request.get_json(silent=True)
                if not isinstance(payload, dict) or not self.endpoint_allowed(payload.get('endpoint')) or payload.get('certificate') != self.certificate:
                    raise ValueError('Login destination does not match this host.')
                username, password = self.owner_auth.accept(payload)
            except ValueError as exc:
                return jsonify(error=str(exc)), 403
            address, route = self.origin(payload['endpoint'])
            if not self.begin_session(Session(username, password, address, route)):
                return jsonify(error='The sharing computer refused this connection.'), 423
            return jsonify(ok=True, code=self.code)

        @app.post('/control/end')
        def end():
            self.end_session('The viewer disconnected.')
            g.epoch = None
            return jsonify(ok=True)

        @app.get('/control/identity')
        def identity():
            nonce = request.args.get('nonce', '')
            if not re.fullmatch('[a-f0-9]{32}', nonce):
                return jsonify(error='Invalid identity challenge'), 400
            return jsonify(self.identity(nonce))

        @app.get('/control/status', endpoint='control_status')
        def status():
            return jsonify(version=VERSION, host=platform.node(), platform=platform.system(),
                           lan=self.lan_status,
                           internet=self.tunnel.status if self.tunnel else self.internet_status,
                           uptime=int(time.monotonic() - self.started),
                           terminal=self.terminal.read(0)['running'])

        @app.route('/terminal', methods=['GET', 'POST', 'DELETE'])
        def terminal():
            try:
                if request.method == 'POST':
                    self.terminal.start()
                    server.log('Listener opened the interactive shell.')
                elif request.method == 'DELETE':
                    self.terminal.close()
                    server.log('Listener closed the interactive shell.')
                return jsonify(self.terminal.read(int(request.args.get('cursor', 0)), int(request.args.get('generation', 0))))
            except (OSError, RuntimeError, ValueError) as exc:
                return jsonify(error=str(exc)), 400

        @app.post('/terminal/input')
        def terminal_input():
            try:
                self.terminal.write((request.get_json(silent=True) or {}).get('data'))
                return jsonify(ok=True)
            except (ValueError, OSError) as exc:
                return jsonify(error=str(exc)), 400

        @app.post('/terminal/resize')
        def terminal_resize():
            try:
                body = request.get_json(silent=True) or {}
                self.terminal.resize(body.get('rows'), body.get('cols'))
                return jsonify(ok=True)
            except (ValueError, OSError) as exc:
                return jsonify(error=str(exc)), 400

    def close(self):
        self.end_session('RoomCam was closed on the sharing computer.')


def show_host(control, stop):
    """Run the popup and tray until someone quits."""
    from host_popup import HostPopup
    from host_tray import Tray
    clicks = queue.SimpleQueue()        # Tray clicks arrive on another thread

    def stop_sharing(refuse_next):
        # Closing a shell can take a moment. Keep the window responsive.
        threading.Thread(target=control.stop_sharing, args=(refuse_next,), daemon=True).start()

    popup = HostPopup(on_stop=stop_sharing, on_refuse=lambda value: setattr(control, 'refuse_next', value), on_quit=stop.set)
    tray = Tray(on_open=lambda: clicks.put(popup.open), on_stop=lambda: clicks.put(popup.stop), on_quit=stop.set)
    tray.ready.wait(5)

    def refresh():
        if stop.is_set():
            popup.root.quit()
            return
        control.expire_session()
        popup.tray_changed(tray.available)
        session = control.session
        if session:
            using = control.activity()
            popup.show_sharing(session.id, session.username, session.address, session.route, using)
            tray.update(f'RoomCam - {session.username} connected - ' + (', '.join(using) or 'capture off'), True)
        else:
            popup.show_waiting(control.refuse_next)
            tray.update('RoomCam - Next connection will be refused' if control.refuse_next else 'RoomCam - Nobody connected', False)
        while not clicks.empty():
            clicks.get()()
        popup.root.after(200, refresh)

    try:
        refresh()
        popup.root.mainloop()
    finally:
        stop.set()
        popup.close()
        tray.close()


def run(server):
    """Start the host. No options: every setting lives on the viewer."""
    control = ControlHost(server, owner_public=OWNER_PUBLIC_KEY)
    stop = server.shutdown
    atexit.register(control.close)
    host_lifetime.bind(stop, server.log)
    web = lan = relay_web = discovery = None
    with tempfile.TemporaryDirectory(prefix='roomcam-session-') as scratch:
        try:
            tls_context, control.certificate = make_certificate(scratch)
            web = make_server('127.0.0.1', 0, server.app, threaded=True)
            threading.Thread(target=web.serve_forever, daemon=True).start()
            try:
                lan = make_server('0.0.0.0', PORT,
                                  server.app, threaded=True, ssl_context=tls_context)
                control.port = lan.server_port
                threading.Thread(target=lan.serve_forever, daemon=True).start()
                control.lan_status = f'Ready on {control.port}'
            except (OSError, SystemExit) as exc:
                control.lan_status = f'Unavailable (port {PORT} in use)'
                server.log(f'LAN could not start: {exc}')
            if lan:
                try:
                    discovery = Discovery(control.code, control.identity, topic=owner_topic(OWNER_PUBLIC_KEY))
                except OSError as exc:
                    server.log(f'Automatic LAN discovery unavailable: {exc}. Enter the host IP in the viewer.')
                relay_port = lan.server_port
            else:
                relay_web = make_server('127.0.0.1', 0, server.app, threaded=True, ssl_context=tls_context)
                threading.Thread(target=relay_web.serve_forever, daemon=True).start()
                relay_port = relay_web.server_port
            from control_relay import InternetRoutes
            control.tunnel = InternetRoutes(web.server_port, relay_port, owner_topic(OWNER_PUBLIC_KEY), server.log, control.advert, server.session_id)
            server.tunnel = control.tunnel
            threading.Thread(target=control.tunnel.run, daemon=True).start()
            server.mixer.start()
            show_host(control, stop)
        finally:
            stop.set()
            control.close()
            server.stop_camera()
            server.stop_mic()
            server.mixer.close()
            if control.tunnel:
                control.tunnel.close()
                control.tunnel.close_process()
            if discovery:
                discovery.close()
            for listener in (lan, relay_web, web):
                if listener:
                    listener.shutdown()
                    listener.server_close()
