"""Popup, Stop Sharing, refuse-next and Tailscale-first checks.

Real TLS, real viewer gateway and the real popup, with a throwaway owner key.
Nothing is captured: media devices are replaced by counters. Run this file in
its own process (python -m unittest test_host_access).
"""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from werkzeug.serving import make_server

import control_listener
import control_protocol
import host_popup
import tailnet
import webcam_server as server
from control_host import ControlHost, show_host
from control_listener import Listener, find_internet
from control_owner import owner_public
from control_protocol import direct_candidate, make_certificate, pinned_context

SECRET = 'synthetic-test-owner-credential-never-used-in-releases'
PUBLIC = owner_public(SECRET)
GUI = sys.platform == 'win32' or bool(os.environ.get('DISPLAY'))


def wait(check, seconds=10):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(.05)
    raise AssertionError('Timed out waiting for ' + getattr(check, '__name__', 'condition'))


class Viewer:
    """The browser dashboard's calls, through the real loopback gateway."""

    def __init__(self):
        self.listener = Listener()
        self.client = self.listener.app.test_client()
        csrf = self.client.post('/bootstrap', json=dict(token=self.listener.launch_token)).json['csrf']
        self.headers = {'X-RoomCam-CSRF': csrf}

    def post(self, path, **data):
        return self.client.post(path, json=data, headers=self.headers)

    def connect(self, secret=SECRET, **data):
        return self.post('/connect', username='tester', password=secret, **data)

    def close(self):
        self.listener.package_directory.cleanup()


class HostCase(unittest.TestCase):
    """One real host on loopback; discovery is pointed at it."""

    control = None

    @classmethod
    def setUpClass(cls):
        # Flask accepts the routes once per process, so every class shares one.
        if HostCase.control is None:
            HostCase.start()
            unittest.addModuleCleanup(HostCase.finish)

    @classmethod
    def start(cls):
        cls.scratch = tempfile.TemporaryDirectory()
        cls.control = ControlHost(server, owner_public=PUBLIC)
        context, cls.control.certificate = make_certificate(cls.scratch.name)
        cls.web = make_server('127.0.0.1', 0, server.app, threaded=True, ssl_context=context)
        cls.control.port = cls.web.server_port
        threading.Thread(target=cls.web.serve_forever, daemon=True).start()
        cls.route = (f'https://127.0.0.1:{cls.web.server_port}', pinned_context(cls.control.certificate))

    @classmethod
    def finish(cls):
        cls.control.close()
        cls.web.shutdown()
        cls.web.server_close()
        cls.scratch.cleanup()

    def setUp(self):
        self.control.end_session('test reset')
        self.control.refuse_next = False
        self.control.ended = None
        self.tailscale = [(*self.route, 'Tailscale')]
        self.lan = [(*self.route, 'Local network')]
        for target, value in (('OWNER_PUBLIC_KEY', PUBLIC),
                              ('find_tailscale', lambda owner: self.tailscale),
                              ('find_lan', lambda code, owner=None: self.lan),
                              ('find_internet', lambda *args, **kwargs: [])):
            patcher = patch.object(control_listener, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.viewer = Viewer()
        self.addCleanup(self.viewer.close)


class SessionTests(HostCase):
    # ---- Connecting

    def test_master_password_connects_without_host_input(self):
        result = self.viewer.connect()
        self.assertEqual((result.status_code, result.json['route']), (200, 'Tailscale'), result.json)
        self.assertEqual(self.control.session.username, 'tester')
        self.assertEqual(self.control.activity(), [])
        self.assertEqual(self.viewer.client.get('/remote/status').status_code, 200)

    def test_wrong_master_password_never_reaches_the_host(self):
        self.assertEqual(self.viewer.connect('wrong-but-long-enough-password-for-the-check').status_code, 400)
        self.assertIsNone(self.control.session)

    def test_lan_is_used_when_tailscale_is_unavailable(self):
        with patch.object(control_listener, 'find_tailscale', side_effect=ValueError('not connected on this viewer')):
            result = self.viewer.connect()
        self.assertEqual((result.status_code, result.json['route']), (200, 'Local network'), result.json)

    def test_lan_is_used_when_the_tailscale_route_fails(self):
        self.tailscale = [('https://127.0.0.1:1', self.route[1], 'Tailscale')]
        with patch('control_listener.time.sleep'):
            result = self.viewer.connect()
        self.assertEqual((result.status_code, result.json['route']), (200, 'Local network'), result.json)

    def test_local_only_never_tries_tailscale_or_internet(self):
        with patch.object(control_listener, 'find_tailscale') as tailscale, patch.object(control_listener, 'find_internet') as internet:
            self.assertEqual(self.viewer.connect(mode='lan').json['route'], 'Local network')
            tailscale.assert_not_called()
            internet.assert_not_called()

    def test_several_hosts_ask_for_an_address_and_open_nothing(self):
        self.tailscale = [(*self.route, 'Tailscale'), ('https://100.64.0.9:2220', self.route[1], 'Tailscale')]
        result = self.viewer.connect()
        self.assertEqual(result.status_code, 409)
        self.assertIn('100.64.0.9', result.json['error'])
        self.assertIsNone(self.control.session)

    # ---- Stopping

    def test_stop_revokes_access_and_the_dashboard_is_told(self):
        self.viewer.connect()
        server.desktop_wanted = True
        self.control.stop_sharing(False)
        self.assertEqual(self.control.activity(), [])
        result = self.viewer.client.get('/remote/status')
        self.assertTrue(result.json['ended'])
        self.assertIn('stopped', result.json['error'])
        self.assertFalse(self.viewer.client.get('/connection').json['connected'])

    def test_unticked_stop_lets_the_next_connection_in(self):
        self.viewer.connect()
        self.control.stop_sharing(False)
        self.viewer.client.get('/remote/status')
        self.assertEqual(self.viewer.connect().status_code, 200)

    def test_ticked_stop_refuses_exactly_one_connection_on_every_route(self):
        self.viewer.connect()
        self.control.stop_sharing(True)
        self.viewer.client.get('/remote/status')
        refused = self.viewer.connect()
        # LAN was available too. A refusal must not be retried there.
        self.assertEqual(refused.status_code, 403, refused.json)
        self.assertIn('refused', refused.json['error'])
        self.assertIsNone(self.control.session)
        self.assertFalse(self.control.refuse_next)
        self.assertEqual(self.viewer.connect().status_code, 200)

    def test_failed_logins_do_not_use_up_the_refusal(self):
        self.control.refuse_next = True
        self.viewer.connect('wrong-but-long-enough-password-for-the-check')
        client = server.app.test_client()
        client.post('/owner-auth', json=dict(bad=True), headers={'X-RoomCam-Control': '1'})
        self.assertTrue(self.control.refuse_next)

    def test_automatic_recovery_cannot_reopen_a_stopped_session(self):
        self.viewer.connect()
        old = self.viewer.listener.remote
        self.control.stop_sharing(False)
        old.base = 'https://127.0.0.1:1'
        self.assertIsNone(self.viewer.listener.recover(old))
        self.assertIsNone(self.control.session)

    def test_recovery_moves_the_same_session_to_lan(self):
        self.viewer.connect()
        session, old = self.control.session, self.viewer.listener.remote
        old.base = 'https://100.64.0.9:2220'
        self.viewer.listener.candidates, self.tailscale = [], []
        self.assertEqual(self.viewer.listener.recover(old).route, 'Local network')
        self.assertIs(self.control.session, session)

    def test_streams_end_with_their_session(self):
        self.viewer.connect()
        stream = self.viewer.listener.remote.open('/audio')
        self.assertTrue(stream.read(14))
        self.control.stop_sharing(False)
        ended = threading.Event()
        threading.Thread(target=lambda: (stream.read(), ended.set()), daemon=True).start()
        self.assertTrue(ended.wait(5), 'Audio continued after Stop Sharing')
        stream.close()

    def test_a_request_caught_by_stop_cannot_leave_capture_on(self):
        self.viewer.connect()
        remote = self.viewer.listener.remote

        def monitors():
            self.control.stop_sharing(False)    # Stop lands mid-request
            return [dict(id=1, name='Test', width=1, height=1)]

        with patch.object(server, 'list_monitors', monitors):
            with self.assertRaises(OSError):
                remote.json('/source/select?source=desktop&monitor=1', 'POST')
        self.assertFalse(server.desktop_wanted)

    def test_disconnect_and_silence_both_end_the_session(self):
        self.viewer.connect()
        self.viewer.post('/disconnect')
        self.assertIsNone(self.control.session)
        self.viewer.connect()
        self.control.last_contact -= 901
        self.control.expire_session()
        self.assertIsNone(self.control.session)

    def test_shell_closes_on_stop(self):
        self.viewer.connect()
        self.assertEqual(self.viewer.post('/remote/terminal').status_code, 200)
        self.assertEqual(self.control.activity(), ['Terminal'])
        process = self.control.terminal.process
        self.control.stop_sharing(False)
        self.assertFalse(process.isalive())


@unittest.skipUnless(GUI, 'Needs a desktop')
class PopupTests(HostCase):
    """Drive show_host's real window. The popup runs on this, the main thread."""

    def run_host(self, steps):
        stop, popups, failure = threading.Event(), [], []
        original = host_popup.HostPopup.__init__

        def capture(popup, *args, **kwargs):
            original(popup, *args, **kwargs)
            popups.append(popup)

        def script():
            try:
                steps(wait(lambda: popups and popups[0].view and popups[0]))
            except BaseException as exc:  # noqa: BLE001 - reported on the main thread
                failure.append(exc)
            finally:
                stop.set()

        with patch.object(host_popup.HostPopup, '__init__', capture):
            thread = threading.Thread(target=script, daemon=True)
            thread.start()
            show_host(self.control, stop)
            thread.join(10)
            self.assertIsNone(popups[0].root)
        if failure:
            raise failure[0]

    def on_window(self, popup, action):
        done = []
        popup.root.after(0, lambda: done.append(action()))
        wait(lambda: done)
        return done[0]

    def test_popup_opens_stops_and_refuses_the_next_connection(self):
        def steps(popup):
            self.assertEqual(self.viewer.connect().status_code, 200)
            wait(lambda: popup.view == self.control.session.id)
            self.assertTrue(wait(lambda: self.on_window(popup, popup.root.winfo_viewable)))
            words = self.on_window(popup, lambda: ' '.join(w.cget('text') for w in popup.box.winfo_children()))
            for phrase in ('tester is connected', 'screen and camera', 'microphone', 'terminal', 'STOP SHARING', 'Refuse the next connection'):
                self.assertIn(phrase, words)
            server.desktop_wanted = True
            wait(lambda: 'Screen' in self.on_window(popup, lambda: popup.live['activity'].cget('text')))
            self.on_window(popup, popup.live['refuse'].invoke)
            self.on_window(popup, popup.live['stop'].invoke)
            wait(lambda: popup.view == 'waiting')
            self.assertFalse(server.desktop_wanted)
            self.assertTrue(self.control.refuse_next)
            self.viewer.client.get('/remote/status')
            self.assertEqual(self.viewer.connect().status_code, 403)
            self.assertEqual(self.viewer.connect().status_code, 200)
            wait(lambda: self.control.session and popup.view == self.control.session.id)
            self.assertFalse(self.on_window(popup, popup.refuse.get), 'The tick must not carry over')
        self.run_host(steps)

    def test_without_a_tray_the_window_stays_reachable(self):
        with patch('host_tray.Tray.available', False):
            def steps(popup):
                wait(lambda: not popup.can_hide)
                wait(lambda: self.on_window(popup, popup.root.winfo_viewable))
            self.run_host(steps)

    def test_hidden_panel_reopens_for_a_new_connection(self):
        def steps(popup):
            self.viewer.connect()
            first = self.control.session.id
            wait(lambda: popup.view == first)
            popup.can_hide = True
            self.on_window(popup, popup.hide)
            Viewer().connect()
            wait(lambda: popup.view not in (first, 'waiting', None))
            wait(lambda: self.on_window(popup, popup.root.winfo_viewable))
        with patch('host_tray.Tray.available', True), patch('host_tray.Tray.update'):
            self.run_host(steps)


class ClockTests(unittest.TestCase):
    """VMs often run hours off. That must never look like a wrong computer."""

    def test_host_with_a_wrong_clock_is_still_found_and_trusted(self):
        import datetime
        import types
        from flask import Flask, jsonify, request
        for hours in (-26, -2, 2, 26):
            skew = datetime.timedelta(hours=hours)

            class Wrong(datetime.datetime):
                @classmethod
                def now(cls, tz=None):
                    return datetime.datetime.now(tz) + skew

            fake = types.SimpleNamespace(datetime=Wrong, timedelta=datetime.timedelta, timezone=datetime.timezone)
            with self.subTest(hours=hours), tempfile.TemporaryDirectory() as scratch:
                with patch.object(control_protocol, 'datetime', fake):
                    context, pem = make_certificate(scratch)
                app = Flask(__name__)
                identity = lambda: jsonify(app=control_protocol.APP, owner=PUBLIC, nonce=request.args['nonce'],
                                           created=int(time.time() + skew.total_seconds()), certificate=pem, port=web.server_port)
                app.add_url_rule('/control/identity', view_func=identity)
                web = make_server('127.0.0.1', 0, app, threaded=True, ssl_context=context)
                threading.Thread(target=web.serve_forever, daemon=True).start()
                try:
                    with patch.object(control_protocol, 'PORT', web.server_port):
                        url, pinned, _ = direct_candidate('127.0.0.1', '', PUBLIC)
                    control_protocol.viewer_opener(pinned, url).open(url + '/control/identity?nonce=x', timeout=5).close()
                finally:
                    web.shutdown()
                    web.server_close()


class TailnetTests(unittest.TestCase):
    def status(self, **changes):
        peers = dict(a=dict(Online=True, TailscaleIPs=['100.64.0.5', 'fd7a::5']), b=dict(Online=False, TailscaleIPs=['100.64.0.6']),
                     c=dict(Online=True, DNSName='us-nyc.mullvad.ts.net.', TailscaleIPs=['100.64.0.7']), d=dict(Online=True, TailscaleIPs=['192.0.2.1']))
        return Mock(stdout=json.dumps(dict(dict(BackendState='Running', Peer=peers), **changes)).encode())

    def test_only_online_tailnet_computers_are_asked(self):
        with patch.object(tailnet, 'client', return_value='tailscale'), patch.object(tailnet.subprocess, 'run', return_value=self.status()):
            self.assertEqual(tailnet.online_computers(), ['100.64.0.5'])

    def test_missing_signed_out_or_broken_client_is_a_plain_fallback(self):
        with patch.object(tailnet, 'client', return_value=None), self.assertRaisesRegex(ValueError, 'not installed'):
            tailnet.online_computers()
        for result in (self.status(BackendState='NeedsLogin'), Mock(stdout=b'nonsense'), Mock(stdout=b'[]')):
            with patch.object(tailnet, 'client', return_value='tailscale'), patch.object(tailnet.subprocess, 'run', return_value=result):
                with self.assertRaisesRegex(ValueError, 'not connected'):
                    tailnet.online_computers()

    def test_tailscale_addresses(self):
        self.assertTrue(tailnet.is_tailscale('100.64.0.1') and tailnet.is_tailscale('100.127.255.254'))
        self.assertFalse(tailnet.is_tailscale('100.128.0.1') or tailnet.is_tailscale('192.168.0.1') or tailnet.is_tailscale(''))


class HostHasNoConfigurationTests(unittest.TestCase):
    def test_no_settings_files_switches_or_environment(self):
        here = Path(server.__file__).parent
        for name in ('webcam_server.py', 'control_host.py'):
            text = (here / name).read_text(encoding='utf-8')
            for word in ('argparse', 'configparser', 'ROOMCAM_', '--headless', '--legacy', 'sys.argv'):
                self.assertNotIn(word, text, name)


if __name__ == '__main__':
    unittest.main()
