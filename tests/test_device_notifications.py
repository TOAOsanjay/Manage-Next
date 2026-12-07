import io
import json
import shutil
import tempfile
import unittest
from contextlib import contextmanager, redirect_stdout
from pathlib import Path
from socketserver import StreamRequestHandler, UnixStreamServer
from stat import S_IMODE
from threading import Thread
from unittest.mock import patch
from wsgiref.validate import validator

from account_preferences import create_app
from device_notification_receiver import Receiver
from test_account_preferences import CONFIG, EXAMPLES, STORE, SettingsForm
from test_personal_profile import request


OWNER = 'workshop-member'
PEER = 'workshop-guest'
PHONE = 'workshop-phone'
TABLET = 'workshop-tablet'


class RejectReceipt(StreamRequestHandler):
    def handle(self):
        self.server.requests.append(self.rfile.read())
        self.wfile.write(b'NO\n')


class DeviceNotifications(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.workshop = self._fixture('workshop')
        self.library = self._fixture('library')
        self.app = validator(create_app(self.workshop))
        self.state = self.workshop.with_name('device-settings.json')

    def _fixture(self, solution):
        folder = self.root / solution
        folder.mkdir()
        for name in (CONFIG, STORE):
            shutil.copyfile(EXAMPLES / solution / name, folder / name)
        return folder / CONFIG

    def _page(self, user=OWNER, lang='en', app=None):
        status, page, headers = request(app or self.app, user, f'/devices?lang={lang}')
        self.assertEqual(status, 200)
        self.assertEqual(headers['Cache-Control'], 'no-store')
        return page

    def _fields(self, user=OWNER, lang='en', app=None):
        fields = SettingsForm(self._page(user, lang, app)).fields
        return {key: fields[key] for key in ('csrf', 'revision')}

    def _post(self, action, changes=None, *, user=OWNER, lang='en', fields=None, app=None):
        if fields is None:
            fields = self._fields(user, lang, app)
        return request(app or self.app, user, f'/devices?lang={lang}',
                       form=fields | {'action': action} | (changes or {}))

    def _register(self, device=PHONE, **kwargs):
        return self._post('register', {'device': device, 'consent': 'yes'}, **kwargs)

    @contextmanager
    def _receiver(self, device, handler=Receiver, config=None):
        endpoint = (config or self.workshop).with_name(f'device-{device}.sock')
        with UnixStreamServer(str(endpoint), handler) as server:
            server.device = device
            server.requests = []
            thread = Thread(target=server.serve_forever, kwargs={'poll_interval': .01})
            thread.start()
            try:
                yield server.requests, endpoint
            finally:
                server.shutdown()
                thread.join()
                endpoint.unlink()

    def test_explicit_consent_mandatory_policy_preference_and_revoke(self):
        account_before = self.workshop.with_name(STORE).read_bytes()
        self.assertIn('Manage device notifications', request(self.app, OWNER)[1])
        page = self._page()
        self.assertNotIn('Run local test', page)
        self.assertNotIn('consent" value="yes" checked', page)
        self.assertFalse(self.state.exists())
        receipts = io.StringIO()
        with self._receiver(PHONE), redirect_stdout(receipts):
            self.assertEqual(self._post('register', {'device': PHONE})[0], 400)
            self.assertEqual(self._post('register', {'device': PHONE, 'consent': 'no'})[0], 400)
            self.assertEqual(self._post('test', {'severity': 'mandatory'})[0], 409)
            self.assertEqual(receipts.getvalue(), '')
            self.assertIn('Device registered.', self._register()[1])
            self.assertEqual(S_IMODE(self.state.stat().st_mode), 0o600)
            self.assertIn('Mandatory notifications stay on.', self._page())
            status, body, _ = self._post('test', {'severity': 'critical'})
            self.assertEqual(status, 200)
            self.assertIn('skipped by your severity preference', body)
            self.assertEqual(receipts.getvalue(), '')
            self.assertIn('acknowledged by the local receiver.', self._post('test', {'severity': 'mandatory'})[1])
            self.assertIn('Severity preference saved.',
                          self._post('save', {'device': PHONE, 'minimum': 'warning'})[1])
            restarted = validator(create_app(self.workshop))
            self.assertIn('value="warning" required checked', self._page(app=restarted))
            self.assertIn('skipped by your severity preference',
                          self._post('test', {'severity': 'info'}, app=restarted)[1])
            self.assertIn('acknowledged by the local receiver.', self._post('test', {'severity': 'warning'})[1])
            self.assertIn('acknowledged by the local receiver.', self._post('test', {'severity': 'critical'})[1])
            stale = self._fields()
            self.assertIn('Device revoked.', self._post('revoke', {'device': PHONE})[1])
            self.assertNotIn('Run local test', self._page())
            self.assertEqual(self._post('test', {'severity': 'mandatory'})[0], 409)
            self.assertEqual(self._post('save', {'device': PHONE, 'minimum': 'info'})[0], 409)
            self.assertIn('Device registered.', self._register()[1])
            self.assertEqual(self._post('test', {'severity': 'mandatory'}, fields=stale)[0], 409)
            self.assertIn('skipped by your severity preference', self._post('test', {'severity': 'critical'})[1])
        self.assertEqual([json.loads(line) for line in receipts.getvalue().splitlines()], [
            {'version': 1, 'kind': 'device-notification-test', 'device': PHONE, 'language': 'en', 'severity': severity}
            for severity in ('mandatory', 'warning', 'critical')])
        self.assertEqual(self.workshop.with_name(STORE).read_bytes(), account_before)

    def test_dutch_partial_failure_and_revocation_with_other_device_active(self):
        lang = 'nl'
        self.assertIn('Apparaatmeldingen beheren', request(self.app, OWNER, '/?lang=nl')[1])
        self.assertIn('<html lang="nl">', self._page(lang=lang))
        for device in (PHONE, TABLET):
            self.assertIn('Apparaat geregistreerd.', self._register(device, lang=lang)[1])
        with self._receiver(PHONE), self._receiver(TABLET, RejectReceipt) as (rejected, _):
            receipts = io.StringIO()
            with redirect_stdout(receipts):
                _, body, _ = self._post('test', {'severity': 'mandatory'}, lang=lang)
                self.assertIn(f'<bdi>{PHONE}</bdi>: bevestigd door de lokale ontvanger.', body)
                self.assertIn(f'<bdi>{TABLET}</bdi>: niet bevestigd.', body)
                self.assertIn('Registratie ingetrokken.', self._post('revoke', {'device': PHONE}, lang=lang)[1])
                _, body, _ = self._post('test', {'severity': 'mandatory'}, lang=lang)
                self.assertNotIn(f'<bdi>{PHONE}</bdi>:', body)
                self.assertIn(f'<bdi>{TABLET}</bdi>: niet bevestigd.', body)
            receipt, = (json.loads(line) for line in receipts.getvalue().splitlines())
            self.assertEqual((receipt['device'], receipt['language']), (PHONE, 'nl'))
            self.assertEqual([json.loads(raw)['device'] for raw in rejected], [TABLET, TABLET])

    def test_cross_account_and_solution_and_unapproved_inputs_never_handoff(self):
        library = validator(create_app(self.library))
        owner_fields, peer_fields = self._fields(), self._fields(PEER)
        self.assertNotIn(PHONE, self._page(PEER))
        self.assertNotIn('guest-phone', self._page())
        self.assertIn('No synthetic devices are approved', self._page('catalog-guest', app=library))
        with patch('device_notifications.deliver_local') as handoff:
            self.assertEqual(request(self.app, None, '/devices', HTTP_REMOTE_USER=OWNER)[0], 403)
            self.assertEqual(request(library, OWNER, '/devices')[0], 403)
            self.assertEqual(self._register(user=PEER, fields=owner_fields)[0], 403)
            self.assertEqual(self._register(user='catalog-member', fields=owner_fields, app=library)[0], 403)
            for action, extra in (('register', {'consent': 'yes'}), ('save', {'minimum': 'info'}), ('revoke', {})):
                self.assertEqual(self._post(action, {'device': PHONE} | extra, user=PEER, fields=peer_fields)[0], 404)
            for device in ('not-approved', '../workshop-phone', 'https://unapproved.invalid/device'):
                self.assertEqual(self._register(device, fields=owner_fields)[0], 404)
            for change in ({'endpoint': 'https://unapproved.invalid/private-token'},
                           {'subscription': 'private-token'}, {'p256dh': 'private-token'},
                           {'auth': 'private-token'}, {'account': PEER}, {'mandatory': 'off'}):
                status, body, _ = self._post('register', {'device': PHONE, 'consent': 'yes'} | change,
                                             fields=owner_fields)
                self.assertEqual(status, 400)
                self.assertNotIn('private-token', body)
            for invalid in ({'severity': 'mandatory', 'device': PHONE}, {'severity': 'off'}):
                self.assertEqual(self._post('test', invalid, fields=owner_fields)[0], 400)
            handoff.assert_not_called()
        self.assertFalse(self.state.exists())
        self.assertFalse(self.library.with_name(self.state.name).exists())

    def test_linked_or_unapproved_local_receivers_are_not_contacted(self):
        self._register()
        self._register(TABLET)
        path = self.workshop.with_name(f'device-{PHONE}.sock')
        other = self.library.with_name(f'device-{TABLET}.sock')
        with (self._receiver('guest-phone', RejectReceipt) as (local, local_socket),
              self._receiver(TABLET, RejectReceipt, self.library) as (foreign, _)):
            for link in (path.symlink_to, path.hardlink_to):
                link(local_socket)
                other_path = self.workshop.with_name(f'device-{TABLET}.sock')
                other_path.symlink_to(other)
                try:
                    _, body, _ = self._post('test', {'severity': 'mandatory'})
                    for device in (PHONE, TABLET):
                        self.assertIn(f'<bdi>{device}</bdi>: not acknowledged.', body)
                    self.assertEqual((local, foreign), ([], []))
                    self.assertNotIn(str(local_socket), body)
                finally:
                    path.unlink()
                    other_path.unlink()
        self.assertIn(f'<bdi>{TABLET}</bdi>: not acknowledged.', self._post('test', {'severity': 'mandatory'})[1])

    def test_configuration_rejects_non_synthetic_targets_and_ungranted_accounts(self):
        config = json.loads(self.workshop.read_bytes())
        for changes in ({'state': STORE}, {'state': '../escape.json'}, {'accounts': {'foreign': [PHONE]}},
                        {'accounts': {OWNER: [PHONE], PEER: [PHONE]}},
                        {'accounts': {OWNER: ['https://unapproved.invalid/private-token']}},
                        {'accounts': {OWNER: [{'id': PHONE, 'auth': 'private-token'}]}},
                        {'endpoints': {PHONE: 'unapproved.sock'}}):
            bad = config | {'device_notifications': config['device_notifications'] | changes}
            self.workshop.write_text(json.dumps(bad))
            with self.subTest(changes=changes), self.assertRaises(ValueError) as error:
                create_app(self.workshop)
            self.assertNotIn('private-token', str(error.exception))
        config.pop('device_notifications')
        self.workshop.write_text(json.dumps(config))
        disabled = validator(create_app(self.workshop))
        self.assertEqual(request(disabled, OWNER, '/devices')[0], 404)
        self.assertNotIn('/devices', request(disabled, OWNER)[1])

    def test_unavailable_state_is_not_treated_as_saved_or_deliverable(self):
        fields = self._fields()
        with patch('device_notifications.write_snapshot', side_effect=PermissionError):
            self.assertEqual(self._register(fields=fields)[0], 503)
        self.assertFalse(self.state.exists())
        self.assertEqual(self._register(fields=fields)[0], 200)
        fields = self._fields()
        self.state.chmod(0o644)
        for file in ('public', 'corrupt', 'symlink'):
            with self.subTest(file=file), patch('device_notifications.deliver_local') as handoff:
                if file == 'corrupt':
                    self.state.chmod(0o600)
                    self.state.write_text('{')
                elif file == 'symlink':
                    self.state.unlink()
                    self.state.symlink_to(self.workshop.with_name(STORE))
                self.assertEqual(request(self.app, OWNER, '/devices')[0], 503)
                self.assertEqual(self._post('test', {'severity': 'mandatory'}, fields=fields)[0], 503)
                handoff.assert_not_called()
