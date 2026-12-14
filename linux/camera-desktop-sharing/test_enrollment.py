"""Tray enrollment tests with synthetic identity and no external connections."""
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from flask import Flask
from control_host import ControlHost, show_host
from control_listener import Listener
from control_owner import owner_public
from tailscale_host import Enrollment, native_status, tray_icon

ADDRESS = '192.168.1.45'
SECRET = 'disposable-test-credential-1234567890'
NAME = 'roomcam-12345678'


class EnrollmentTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.node = Enrollment(2220, self.folder)
        self.addCleanup(self.node.close)
        self.start = self.enterContext(patch('tailscale_host.subprocess.Popen'))
        self.cli = self.enterContext(patch('tailscale_host.cli_path', return_value=None))

    def exchange(self, action='request', ip=ADDRESS, password='one'):
        return self.node.exchange(action, ip, password)

    def test_native_reuse_including_existing_embedded_state(self):
        (self.folder / 'enabled').touch()
        self.cli.return_value = 'tailscale'
        status = dict(BackendState='Running', TailscaleIPs=['fd7a:115c:a1e0::1', '100.77.1.2'])
        with patch('tailscale_host._status', return_value=status):
            self.node.resume()
            self.assertEqual(self.exchange(), dict(state='native', ip='100.77.1.2'))
        self.start.assert_not_called()

    def test_paused_client_not_replaced(self):
        self.cli.return_value = 'tailscale'
        with patch('tailscale_host._status', return_value=dict(BackendState='Stopped')):
            self.assertEqual(self.exchange()['state'], 'paused')
        with patch('tailscale_host._status', side_effect=ValueError):
            self.assertEqual(native_status()['state'], 'paused')
        self.start.assert_not_called()

    def test_only_tray_allows_setup_and_code_bound_to_requester(self):
        self.assertEqual(self.exchange()['state'], 'consent')
        self.assertEqual(self.exchange('status')['state'], 'consent')
        self.start.assert_not_called()
        with patch('tailscale_host.threading.Thread'):
            self.node.allow()
        self.start.assert_called_once()
        self.node._event(dict(State='NeedsLogin', Code='synthetic123'), NAME)
        self.assertNotIn('code', self.node.info)
        self.assertEqual(self.exchange('status')['code'], 'synthetic123')
        for alternate in [dict(password='two'), dict(ip='192.168.1.11')]:
            with self.assertRaises(PermissionError):
                self.exchange('status', **alternate)
        self.node._event(dict(State='NeedsMachineAuth'), NAME)
        self.assertEqual(self.exchange('status'), dict(state='admin', name=NAME))
        self.node._event(dict(State='Running', IP='100.80.1.2'), NAME)
        self.assertEqual(self.exchange('status')['state'], 'online')
        self.assertTrue((self.folder / 'enabled').is_file())
        self.node.disable()
        self.assertFalse((self.folder / 'enabled').exists())
        self.start.return_value.stdin.close.assert_called_once()

    def test_tray_menu_requires_explicit_action_and_keeps_stop(self):
        ui = SimpleNamespace(Icon=Mock(), Menu=lambda options: options,
                             MenuItem=lambda label, fn, **kw:(label,fn,kw))
        self.exchange()
        close = Mock()
        tray_icon(ui, None, close, self.node)
        menu = list(ui.Icon.call_args.kwargs['menu']())
        self.assertIn(ADDRESS, menu[0][0])
        self.assertIs(menu[-1][1], close)
        self.assertTrue(menu[-1][2]['default'])
        menu[1][1]()
        self.assertEqual(self.node.info['state'], 'idle')
        self.start.assert_not_called()

    def test_xorg_without_tray_shuts_down_before_enrollment(self):
        tray = Mock(_systray_manager=None)
        tray.run.side_effect = lambda setup: setup(tray)
        stop = threading.Event()
        control = SimpleNamespace(enrollment=Mock())
        with patch.dict('sys.modules', {'pystray': Mock()}), patch('control_host.tray_icon', return_value=tray):
            with self.assertRaises(RuntimeError):
                show_host(control, stop)
        self.assertTrue(stop.is_set())
        control.enrollment.resume.assert_not_called()
        tray.stop.assert_called()

    def test_expiry_cancel_and_malformed_link(self):
        self.exchange()
        self.node.deadline = 1
        self.node.allow()
        self.assertEqual(self.node.info['state'], 'expired')
        self.start.assert_not_called()
        self.exchange()
        self.node._event(dict(State='NeedsLogin', Code='https://example.org'), NAME)
        self.assertNotIn('code', self.exchange('status'))
        self.assertEqual(self.exchange('cancel')['state'], 'idle')
        self.node.allow()
        self.start.assert_not_called()

    def test_only_saved_registration_resumes(self):
        self.node.resume()
        self.start.assert_not_called()
        (self.folder / 'enabled').touch()
        with patch('tailscale_host.threading.Thread'):
            self.node.resume()
        self.start.assert_called_once()
        self.node._event(dict(State='NeedsLogin', Code='example123'), NAME)
        self.assertEqual(self.node.info['state'], 'expired')
        self.assertIsNone(self.node.code)

    def test_host_requires_private_lan_tls_and_owner(self):
        server = SimpleNamespace(app=Flask(__name__), session_id='synthetic', pair_lock=threading.Lock(),
            PASSWORD='one', is_authorized=lambda a: bool(a and a.password == 'one'))
        host = ControlHost(server, owner_public=owner_public(SECRET))
        host.enrollment = self.node
        client = server.app.test_client()
        def post(ip=ADDRESS, scheme='https', password='one'):
            return client.post('/control/tailscale', json=dict(action='request'), auth=('test',password),
                headers={'X-RoomCam-Control':'1'}, base_url=scheme+'://192.168.1.44:2220',
                environ_overrides={'REMOTE_ADDR':ip})
        for address in ['127.0.0.1', '100.80.1.1', '203.0.113.2', '::1', 'invalid']:
            self.assertEqual(post(ip=address).status_code, 403)
        self.assertEqual(post(scheme='http').status_code, 403)
        self.assertEqual(post(password='wrong').status_code, 401)
        response = post()
        self.assertEqual(response.json['state'], 'consent')
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        self.assertIsNone(self.node.code)
        self.start.assert_not_called()

    def test_viewer_requires_csrf_and_owner_lan_without_route_recovery(self):
        viewer = Listener()
        self.addCleanup(viewer.package_directory.cleanup)
        client = viewer.app.test_client()
        path = '/tailscale/authorize'
        body = dict(action='request')
        self.assertEqual(client.post(path, json=body).status_code, 401)
        client.post('/bootstrap', json=dict(token=viewer.launch_token))
        self.assertEqual(client.post(path, json=body).status_code, 403)
        headers = {'X-RoomCam-CSRF':viewer.csrf}
        remote = viewer.remote = Mock(owner_secret=SECRET, route='Cloudflare')
        self.assertEqual(client.post(path, json=body, headers=headers).status_code, 403)
        remote.route = 'Local network'
        remote.owner_secret = None
        self.assertEqual(client.post(path, json=body, headers=headers).status_code, 403)
        remote.json.assert_not_called()
        remote.owner_secret = SECRET
        remote.json.return_value = dict(state='consent')
        self.assertEqual(client.post(path, json=body, headers=headers).json['state'], 'consent')
        remote.json.assert_called_once_with('/control/tailscale', 'POST', body)
        client.post('/disconnect', headers=headers)
        remote.json.assert_called_with('/control/tailscale', 'POST', dict(action='cancel'))


if __name__ == '__main__':
    unittest.main()
