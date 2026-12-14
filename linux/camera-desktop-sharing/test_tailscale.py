"""Exercise the viewer with synthetic Tailscale state and a loopback TLS host."""
import json
import os
import socket
import subprocess
import tempfile
import threading
import types
import unittest
from unittest.mock import Mock, patch

from flask import Flask
from werkzeug.serving import make_server

import control_tailscale as ts
from control_host import ControlHost
from control_listener import Listener
from control_owner import owner_public
from control_protocol import PORT, make_certificate

IP = '100.98.76.54'
SECRET = 'disposable-test-owner-only-for-tailscale-fixtures'
PUBLIC = owner_public(SECRET)
PEER = dict(ID='device1', DNSName='studio.example.ts.net.', TailscaleIPs=['fd7a:115c:a1e0::1', IP], Online=True)
STATUS = dict(BackendState='Running', Peer={'key': PEER})


class DeviceTests(unittest.TestCase):
    def test_filtered_cli_output(self):
        peers = dict(STATUS['Peer'], retired=dict(PEER, ID='other', Online=False, TailscaleIPs=['100.64.0.1']),
                     lan=dict(PEER, TailscaleIPs=['192.168.1.1', '100.128.0.1', '100.63.255.255']),
                     empty={}, bad=dict(PEER, TailscaleIPs=None))
        result = Mock(stdout=json.dumps(dict(STATUS, Peer=peers)))
        with patch.object(ts, 'cli_path', return_value='/usr/bin/tailscale'), patch('subprocess.run', return_value=result) as run:
            items = ts.devices()
        self.assertEqual(run.call_args.args[0][1:], ['status', '--json'])
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0], dict(id='device1', ip=IP, name='studio', offline=False))
        self.assertTrue(items[1]['offline'])

    def test_unavailable_cli(self):
        for error in (FileNotFoundError(), subprocess.TimeoutExpired('tailscale', 5),
                      subprocess.CalledProcessError(1, 'tailscale')):
            with self.subTest(error=error), patch.object(ts, 'cli_path', return_value='/usr/bin/tailscale'), \
                    patch('subprocess.run', side_effect=error), self.assertRaisesRegex(ValueError, 'Tailscale'):
                ts.devices()

    def test_disconnected_and_empty_tailnets(self):
        with patch.object(ts, '_status', return_value=dict(STATUS, BackendState='Stopped')), self.assertRaises(ValueError):
            ts.devices()
        with patch.object(ts, '_status', return_value=dict(BackendState='Running', Peer=None)):
            self.assertEqual(ts.devices(), [])


class ViewerTests(unittest.TestCase):
    def setUp(self):
        self.listener = Listener()
        self.addCleanup(self.listener.package_directory.cleanup)
        self.client = self.listener.app.test_client()
        self.client.post('/bootstrap', json={'token': self.listener.launch_token})
        self.enterContext(patch('control_listener.OWNER_PUBLIC_KEY', PUBLIC))
        self.status = self.enterContext(patch.object(ts, '_status', return_value=STATUS))
        self.enterContext(patch('control_listener.find_internet', side_effect=AssertionError('internet fallback')))
        self.enterContext(patch('control_listener.find_lan', side_effect=AssertionError('broadcast discovery')))

    def connect(self, **kwargs):
        data = dict(mode='tailscale', device='device1', username='test', password=SECRET)
        data.update(kwargs)
        return self.client.post('/connect', json=data, headers={'X-RoomCam-CSRF': self.listener.csrf})

    def test_list_requires_viewer_cookie_and_returns_only_display_fields(self):
        self.assertEqual(self.listener.app.test_client().get('/tailscale/devices').status_code, 401)
        self.status.assert_not_called()
        response = self.client.get('/tailscale/devices')
        self.assertEqual(response.json['devices'], [dict(id='device1', ip=IP, name='studio', offline=False)])
        self.status.side_effect = ValueError('Tailscale unavailable')
        self.assertEqual(self.client.get('/tailscale/devices').status_code, 503)

    def test_invalid_or_stale_selection_cannot_specify_a_destination(self):
        with patch('control_listener.direct_candidate') as direct:
            for device in (None, '', 'unknown', IP, 'https://example.com', ['device1']):
                self.assertEqual(self.connect(device=device, address=IP).status_code, 400)
            self.status.return_value = dict(STATUS, Peer={'key': dict(PEER, ID='new')})
            self.assertEqual(self.connect().status_code, 400)
            direct.assert_not_called()

    def test_owner_login_required_before_device_lookup(self):
        self.assertEqual(self.connect(password='wrong-credential-for-test-only').status_code, 400)
        self.assertEqual(self.connect(code='A' * 26).status_code, 400)
        self.status.assert_not_called()

    def test_offline_device_never_uses_another_route(self):
        with patch('control_listener.direct_candidate', side_effect=OSError('offline')) as direct:
            response = self.connect(address='192.168.0.9')
            self.assertEqual(response.status_code, 503)
            self.assertIn('2220', response.json['hint'])
            direct.assert_called_once_with(IP, '', owner=PUBLIC, direct=True)
            self.assertIsNone(self.listener.remote)

    def test_real_tls_owner_login_and_dropped_connection(self):
        server = types.SimpleNamespace(app=Flask(__name__), session_id='test', PASSWORD=None,
            pair_lock=threading.Lock(), log=Mock(), stop_camera=Mock(), stop_mic=Mock(), mixer=Mock())
        server.is_authorized = lambda auth: bool(auth and auth.username == server.USERNAME
                                                 and auth.password == server.PASSWORD and server.PASSWORD)
        host = ControlHost(server, owner_public=PUBLIC)
        host.terminal = Mock()
        host.terminal.read.return_value = dict(running=False)
        with tempfile.TemporaryDirectory() as directory:
            context, host.certificate = make_certificate(directory)
        web = make_server('127.0.0.1', 0, server.app, ssl_context=context)
        thread = threading.Thread(target=web.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(web.server_close)
        self.addCleanup(thread.join, 3)
        self.addCleanup(web.shutdown)
        dial = socket.create_connection

        def loopback(destination, *args, **kwargs):
            self.assertEqual(destination, (IP, PORT))
            return dial(('127.0.0.1', web.server_port), *args, **kwargs)

        with patch.dict(os.environ, https_proxy='http://127.0.0.1:1', no_proxy=''), \
                patch('socket.create_connection', side_effect=loopback):
            response = self.connect()
            self.assertEqual(response.status_code, 200, response.json)
            self.assertEqual(response.json['route'], 'Tailscale')
            self.assertEqual(self.client.get('/remote/control/status').status_code, 200)
            with patch.object(self.listener.remote, 'open', side_effect=OSError('offline')):
                self.assertEqual(self.client.get('/remote/control/status').status_code, 502)
            self.assertEqual(self.client.get('/connection').json['route'], 'Tailscale')
            self.assertEqual(self.client.get('/remote/control/status').status_code, 200)
            self.assertEqual(server.stop_camera.call_count, 1)


if __name__ == '__main__':
    unittest.main()
