import base64
import io
import json
import re
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from wsgiref.util import setup_testing_defaults
from wsgiref.validate import validator

from auditlog import local_login
from member_access import MESSAGES, create_app


EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'
CONFIG = 'member-access.json'
SNAPSHOTS = ('access-members.json', 'access-invitations.json', 'access-sessions.json', 'access-journal.json')
PASSWORD = 'local-test-password'
START = datetime(2026, 7, 5, 12, 0, tzinfo=timezone.utc).timestamp()
SOLUTIONS = {
    'workshop': dict(prefix='workshop', lang='en', path='/', other='/?lang=nl', other_link='/?lang=nl&session={sid}',
                     redeem='/redeem', redeem_other='/redeem?lang=nl', least='viewer', middle='editor',
                     hours=48, session_hours=12, invite_label='Invite member', saved='Access saved.',
                     blocked='Your access to this solution is blocked.', ended='Session ended.',
                     invalid='This session is unknown, revoked, expired or not yours.',
                     redeemed='Invitation redeemed. Start a session to use your access.'),
    'library': dict(prefix='catalog', lang='nl', path='/?lang=nl', other='/', other_link='/?session={sid}',
                    redeem='/redeem?lang=nl', redeem_other='/redeem', least='reader', middle='curator',
                    hours=24, session_hours=8, invite_label='Lid uitnodigen', saved='Toegang opgeslagen.',
                    blocked='Je toegang tot deze oplossing is geblokkeerd.', ended='Sessie beëindigd.',
                    invalid='Deze sessie is onbekend, ingetrokken, verlopen of niet van jou.',
                    redeemed='Uitnodiging verzilverd. Start een sessie om je toegang te gebruiken.'),
}


class Forms(HTMLParser):
    """Collect every form with its submitted defaults, including selects and checkboxes."""

    def __init__(self, page):
        super().__init__()
        self.forms = []
        self.current = None
        self.select = None
        self.feed(page)
        self.close()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'form':
            self.current = {}
            self.forms.append(self.current)
        elif self.current is None:
            return
        elif tag == 'input':
            if attrs.get('type') == 'checkbox':
                if 'checked' in attrs:
                    self.current[attrs['name']] = attrs.get('value', 'on')
            else:
                self.current[attrs['name']] = attrs.get('value', '')
        elif tag == 'select':
            self.select = attrs['name']
            self.current[self.select] = ''
        elif tag == 'option' and self.select is not None:
            if 'selected' in attrs or not self.current[self.select]:
                self.current[self.select] = attrs['value']

    def handle_endtag(self, tag):
        if tag == 'form':
            self.current = None
        elif tag == 'select':
            self.select = None


def request(app, user, path='/', *, form=None, method=None, verify=None, **headers):
    url = urlsplit(path)
    payload = urlencode(form, doseq=True).encode() if form is not None else b''
    env = {'SCRIPT_NAME': '', 'PATH_INFO': url.path, 'QUERY_STRING': url.query,
           'REQUEST_METHOD': method or ('POST' if form is not None else 'GET'),
           'wsgi.input': io.BytesIO(payload), **headers}
    if form is not None:
        env.update(CONTENT_LENGTH=str(len(payload)), CONTENT_TYPE='application/x-www-form-urlencoded')
    if user is not None:
        env['REMOTE_USER'] = user
    if verify is not None:
        env['manage_next.reauthenticate'] = verify
    setup_testing_defaults(env)
    result = []
    response = app(env, lambda status, fields: result.extend((int(status[:3]), dict(fields))))
    try:
        return result[0], b''.join(response).decode(), result[1]
    finally:
        close = getattr(response, 'close', None)
        if close is not None:
            close()


def pick(page, action, **match):
    for form in Forms(page).forms:
        if form.get('action') == action and all(form.get(key) == value for key, value in match.items()):
            return form
    raise AssertionError(f'No {action} form matching {match}')


def confirmed(fields, password=PASSWORD):
    return fields | {'confirm': 'yes', 'password': password}


def acknowledged(fields):
    return fields | {'confirm': 'yes'}


def accepts(value):
    return value == PASSWORD


class MemberAccess(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.now = START
        for solution in SOLUTIONS:
            folder = self.root / solution
            folder.mkdir()
            for name in (CONFIG, *SNAPSHOTS):
                shutil.copyfile(EXAMPLES / solution / name, folder / name)

    def app(self, solution='workshop'):
        return validator(create_app(self.root / solution / CONFIG, clock=lambda: self.now))

    def source(self, name, solution='workshop'):
        return self.root / solution / name

    def state(self, name, solution='workshop'):
        return json.loads(self.source(name, solution).read_text(encoding='utf-8'))

    def start(self, solution, user, path=None):
        """Start a session and return its id and the redirected location."""
        app = self.app(solution)
        base = path or SOLUTIONS[solution]['path']
        fields = pick(request(app, user, base)[1], 'start')
        code, _, headers = request(app, user, base, form=fields)
        self.assertEqual(code, 303)
        location = headers['Location']
        sid = urlsplit(location).query.split('session=')[1].split('&')[0]
        self.assertRegex(sid, r'^[0-9a-f]{16}$')
        return sid, location

    def invite(self, solution, owner, identity, role, path=None):
        app = self.app(solution)
        sid, location = self.start(solution, owner, path)
        page = request(app, owner, location)[1]
        fields = confirmed(pick(page, 'invite') | {'identity': identity, 'role': role})
        code, page, _ = request(app, owner, location, form=fields, verify=accepts)
        self.assertEqual(code, 200)
        token = re.search(r'<code>([0-9a-f]{64})</code>', page).group(1)
        return sid, location, token

    def redeem(self, solution, identity, token, ticket=None):
        app = self.app(solution)
        base = SOLUTIONS[solution]['redeem']
        if ticket is None:
            code, page, _ = request(app, identity, base)
            self.assertEqual(code, 200)
            ticket = Forms(page).forms[0]
            self.assertEqual(set(ticket), {'action', 'token', 'csrf', 'revision'})
        code, _, headers = request(app, identity, base, form=ticket | {'token': token, 'confirm': 'yes'})
        return code, headers.get('Location', '')

    def test_acceptance_path_invite_restrict_and_revoke_in_both_solutions(self):
        for solution, settings in SOLUTIONS.items():
            with self.subTest(solution=solution):
                prefix, base = settings['prefix'], settings['path']
                owner, newcomer = f'{prefix}-owner', f'{prefix}-newcomer'
                app = self.app(solution)
                sid, location, token = self.invite(solution, owner, newcomer, settings['middle'], base)
                code, redeemed_location = self.redeem(solution, newcomer, token)
                self.assertEqual(code, 303)
                self.assertTrue(redeemed_location.startswith('/?'))
                self.assertIn('done=redeemed', redeemed_location)
                page = request(app, newcomer, redeemed_location)[1]
                self.assertIn(settings['redeemed'], page)
                self.assertIn('name="action" value="start"', page)
                self.assertEqual(self.state('access-members.json', solution)[newcomer],
                                 {'role': settings['middle'], 'status': 'active'})
                member_sid, member_location = self.start(solution, newcomer, base)
                page = request(app, newcomer, member_location)[1]
                self.assertIn(settings['middle'], page)
                self.assertNotIn(token, page)

                # Restrict access: revoke the scoped role by demoting the member.
                page = request(app, owner, location)[1]
                fields = confirmed(pick(page, 'restrict', identity=newcomer)
                                   | {'role': settings['least'], 'status': 'active'})
                code, _, headers = request(app, owner, location, form=fields, verify=accepts)
                self.assertEqual(code, 303)
                self.assertIn('done=restricted', headers['Location'])
                self.assertIn(settings['saved'], request(app, owner, headers['Location'])[1])
                self.assertIn(settings['least'], request(app, newcomer, member_location)[1])

                # Revoke the member's session; the next request with that session is refused.
                page = request(app, owner, location)[1]
                fields = confirmed(pick(page, 'end', target=member_sid))
                code, _, headers = request(app, owner, location, form=fields, verify=accepts)
                self.assertEqual(code, 303)
                self.assertIn(settings['ended'], request(app, owner, headers['Location'])[1])
                self.assertTrue(self.state('access-sessions.json', solution)[member_sid]['revoked'])
                code, page, _ = request(app, newcomer, member_location)
                self.assertEqual(code, 200)
                self.assertIn(settings['invalid'], page)
                self.assertNotIn('name="action" value="end"', page)
                reuse = pick(request(app, newcomer, base)[1], 'start') | {'action': 'sign-out', 'confirm': 'yes'}
                self.assertEqual(request(app, newcomer, member_location, form=reuse)[0], 403)

                # Blocking ends the remaining sessions and refuses new ones; unblocking restores access.
                second_sid, second_location = self.start(solution, newcomer, base)
                page = request(app, owner, location)[1]
                fields = confirmed(pick(page, 'restrict', identity=newcomer) | {'status': 'blocked'})
                self.assertEqual(request(app, owner, location, form=fields, verify=accepts)[0], 303)
                self.assertTrue(self.state('access-sessions.json', solution)[second_sid]['revoked'])
                code, page, _ = request(app, newcomer, second_location)
                self.assertEqual(code, 200)
                self.assertIn(settings['blocked'], page)
                self.assertNotIn('<form', page)
                page = request(app, owner, location)[1]
                fields = confirmed(pick(page, 'restrict', identity=newcomer) | {'status': 'active'})
                self.assertEqual(request(app, owner, location, form=fields, verify=accepts)[0], 303)
                self.assertTrue(self.state('access-sessions.json', solution)[second_sid]['revoked'])
                third_sid, _ = self.start(solution, newcomer, base)
                self.assertNotEqual(third_sid, second_sid)

                journal = self.state('access-journal.json', solution)
                self.assertEqual([row['action'] for row in journal],
                                 ['member_access.start', 'member_access.invite', 'member_access.redeem',
                                  'member_access.start', 'member_access.restrict', 'member_access.end',
                                  'member_access.start', 'member_access.restrict', 'member_access.end',
                                  'member_access.restrict', 'member_access.start'])
                self.assertEqual({row['outcome'] for row in journal}, {'success'})
                self.assertEqual(journal[1]['actor'], owner)
                self.assertEqual(journal[2]['actor'], newcomer)
                for name in SNAPSHOTS:
                    self.assertNotIn(token, self.source(name, solution).read_text(encoding='utf-8'))

    def test_expired_invalid_replayed_and_foreign_invitations_are_refused(self):
        for solution, settings in SOLUTIONS.items():
            with self.subTest(solution=solution):
                prefix = settings['prefix']
                owner, newcomer, guest = f'{prefix}-owner', f'{prefix}-newcomer', f'{prefix}-guest'
                sid, location, token = self.invite(solution, owner, newcomer, settings['least'])
                app = self.app(solution)
                invitation = next(iter(self.state('access-invitations.json', solution)))
                self.assertEqual(self.state('access-invitations.json', solution)[invitation]['state'], 'pending')
                for label, identity, secret, advance, expected in (
                        ('foreign-identity', guest, token, 0, 403),
                        ('unknown-token', newcomer, '0' * 64, 0, 403),
                        ('malformed-token', newcomer, 'not-a-token', 0, 400),
                        ('expired', newcomer, token, settings['hours'] * 3600 + 1, 403)):
                    with self.subTest(case=label):
                        self.now = START + advance
                        code, _ = self.redeem(solution, identity, secret)
                        self.assertEqual(code, expected)
                        self.assertNotIn(newcomer, self.state('access-members.json', solution))
                failed = [row for row in self.state('access-journal.json', solution) if row['outcome'] == 'failed']
                self.assertEqual(len(failed), 3)
                self.assertTrue(all(row['action'] == 'member_access.redeem' for row in failed))
                self.now = START
                self.assertEqual(self.redeem(solution, newcomer, token)[0], 303)
                replay = self.app(solution)
                fresh = pick(request(replay, newcomer, SOLUTIONS[solution]['path'])[1], 'start')
                code, _, _ = request(replay, newcomer, SOLUTIONS[solution]['redeem'],
                                     form=fresh | {'action': 'redeem', 'token': token, 'confirm': 'yes'})
                self.assertEqual(code, 403)
                self.assertEqual(self.state('access-invitations.json', solution)[invitation]['state'], 'accepted')
                self.assertEqual(len([row for row in self.state('access-journal.json', solution)
                                      if row['outcome'] == 'failed']), 4)
                digest = self.state('access-invitations.json', solution)[invitation]['digest']
                self.assertRegex(digest, r'^[0-9a-f]{64}$')
                self.assertNotEqual(digest, token)
                for name in SNAPSHOTS:
                    self.assertNotIn(token, self.source(name, solution).read_text(encoding='utf-8'))

                # A revoked invitation cannot be redeemed, and revoking it again is refused.
                sid, location, second = self.invite(solution, owner, guest, settings['least'])
                page = request(app, owner, location)[1]
                target = next(key for key, row in self.state('access-invitations.json', solution).items()
                              if row['identity'] == guest)
                fields = confirmed(pick(page, 'revoke-invitation', target=target))
                self.assertEqual(request(app, owner, location, form=fields, verify=accepts)[0], 303)
                self.assertEqual(self.redeem(solution, guest, second)[0], 403)
                ticket = pick(request(app, owner, location)[1], 'end-account', account=owner)
                again = confirmed({k: v for k, v in ticket.items() if k != 'account'}
                                  | {'action': 'revoke-invitation', 'target': target})
                self.assertEqual(request(app, owner, location, form=again, verify=accepts)[0], 404)
                self.assertEqual(self.state('access-invitations.json', solution)[target]['state'], 'revoked')

    def test_revoked_foreign_expired_and_unknown_sessions_are_refused(self):
        owner = 'workshop-owner'
        sid, location = self.start('workshop', owner)
        other_sid, _ = self.start('workshop', owner)
        app = self.app('workshop')
        fields = confirmed(pick(request(app, owner, location)[1], 'end', target=other_sid))
        self.assertEqual(request(app, owner, location, form=fields, verify=accepts)[0], 303)
        library_sid, library_location = self.start('library', 'catalog-owner', '/?lang=nl')
        for label, solution, user, path in (
                ('revoked', 'workshop', owner, f'/?session={other_sid}'),
                ('unknown', 'workshop', owner, '/?session=' + 'f' * 16),
                ('foreign-solution', 'workshop', owner, f'/?session={library_sid}'),
                ('foreign-identity', 'workshop', 'workshop-member', f'/?session={sid}'),
                ('cross-solution-owner', 'library', 'catalog-owner', f'/?lang=nl&session={sid}')):
            with self.subTest(case=label):
                code, page, _ = request(self.app(solution), user, path)
                self.assertEqual(code, 200)
                self.assertIn(SOLUTIONS[solution]['invalid'], page)
                self.assertIn('name="action" value="start"', page)
                self.assertNotIn('name="action" value="restrict"', page)
                self.assertNotIn('name="action" value="invite"', page)
        self.now = START + SOLUTIONS['workshop']['session_hours'] * 3600 + 1
        code, page, _ = request(app, owner, location)
        self.assertEqual(code, 200)
        self.assertIn('name="action" value="start"', page)
        self.assertNotIn('name="action" value="restrict"', page)
        self.now = START
        self.assertIn('name="action" value="restrict"', request(app, owner, location)[1])
        self.assertIn(library_sid, request(self.app('library'), 'catalog-owner', library_location)[1])

    def test_authorization_csrf_confirmation_and_fresh_authentication(self):
        app = self.app('workshop')
        owner, member = 'workshop-owner', 'workshop-member'
        sid, location = self.start('workshop', owner)
        page = request(app, owner, location)[1]
        invite = confirmed(pick(page, 'invite') | {'identity': 'workshop-newcomer', 'role': 'viewer'})
        baseline = {name: self.source(name).read_bytes() for name in SNAPSHOTS}
        for label, fields, verify, code in (
                ('bad-csrf', invite | {'csrf': '0' * 64}, accepts, 403),
                ('no-confirm', {k: v for k, v in invite.items() if k != 'confirm'}, accepts, 400),
                ('wrong-password', invite | {'password': 'wrong'}, accepts, 403),
                ('no-hook', invite, None, 403),
                ('empty-password', invite | {'password': ''}, accepts, 403),
                ('unknown-action', invite | {'action': 'drop'}, accepts, 400),
                ('extra-field', invite | {'account': member}, accepts, 400),
                ('missing-field', {k: v for k, v in invite.items() if k != 'role'}, accepts, 400)):
            with self.subTest(case=label):
                self.assertEqual(request(app, owner, location, form=fields, verify=verify)[0], code)
        self.assertEqual({name: self.source(name).read_bytes() for name in SNAPSHOTS}, baseline)
        # A form issued before a later change is refused, even with a valid token for its own revision.
        self.start('workshop', owner)
        self.assertEqual(request(app, owner, location, form=invite, verify=accepts)[0], 409)

        # A reader without membership sees no operator data and cannot start a session.
        code, page, _ = request(app, 'workshop-guest', '/')
        self.assertEqual(code, 200)
        self.assertNotIn('<form', page)
        self.assertNotIn('workshop-newcomer', page)
        self.assertEqual(request(app, 'workshop-guest', '/', form={
            'action': 'start', 'csrf': '0' * 64, 'revision': '0' * 64})[0], 403)
        self.assertEqual(request(app, None, '/')[0], 403)
        self.assertEqual(request(app, 'catalog-owner', '/')[0], 403)
        self.assertEqual(request(app, owner, '/missing')[0], 404)
        self.assertEqual(request(app, owner, '/', method='DELETE')[0], 405)
        self.assertEqual(request(app, owner, '/?account=workshop-member')[0], 400)
        self.assertEqual(request(app, owner, '/?session=Not-A-Session')[0], 400)

    def test_self_restriction_and_last_owner_protection(self):
        config = self.source(CONFIG)
        data = json.loads(config.read_text(encoding='utf-8'))
        data['operators']['workshop-member'] = ['restrict']
        config.write_text(json.dumps(data), encoding='utf-8')
        app = self.app('workshop')
        owner, member = 'workshop-owner', 'workshop-member'
        owner_sid, owner_location = self.start('workshop', owner)
        member_sid, member_location = self.start('workshop', member)
        page = request(app, member, member_location)[1]
        # The second operator cannot restrict itself, and cannot remove the last active owner.
        fields = confirmed(pick(page, 'restrict', identity=member) | {'role': 'viewer', 'status': 'active'})
        self.assertEqual(request(app, member, member_location, form=fields, verify=accepts)[0], 403)
        for role, status in (('viewer', 'active'), ('owner', 'blocked')):
            fields = confirmed(pick(page, 'restrict', identity=owner) | {'role': role, 'status': status})
            self.assertEqual(request(app, member, member_location, form=fields, verify=accepts)[0], 409)
        self.assertEqual(self.state('access-members.json')[owner], {'role': 'owner', 'status': 'active'})
        # With a second active owner the restriction succeeds.
        owner_page = request(app, owner, owner_location)[1]
        fields = confirmed(pick(owner_page, 'restrict', identity=member) | {'role': 'owner', 'status': 'active'})
        self.assertEqual(request(app, owner, owner_location, form=fields, verify=accepts)[0], 303)
        page = request(app, member, member_location)[1]
        fields = confirmed(pick(page, 'restrict', identity=owner) | {'role': 'viewer', 'status': 'active'})
        self.assertEqual(request(app, member, member_location, form=fields, verify=accepts)[0], 303)
        self.assertEqual(self.state('access-members.json')[owner], {'role': 'viewer', 'status': 'active'})
        self.assertFalse(self.state('access-sessions.json')[owner_sid]['revoked'])

    def test_least_privilege_grants_are_per_solution(self):
        app = self.app('library')
        member, owner = 'catalog-member', 'catalog-owner'
        sid, location = self.start('library', member, '/?lang=nl')
        owner_sid, owner_location = self.start('library', owner, '/?lang=nl')
        page = request(app, member, location)[1]
        self.assertNotIn('name="action" value="invite"', page)
        self.assertNotIn('name="action" value="restrict"', page)
        self.assertIn('name="action" value="end"', page)
        fields = confirmed(pick(page, 'end', target=owner_sid))
        self.assertEqual(request(app, member, location, form=fields, verify=accepts)[0], 303)
        self.assertTrue(self.state('access-sessions.json', 'library')[owner_sid]['revoked'])
        self.assertFalse(self.state('access-sessions.json', 'library')[sid]['revoked'])
        # The same revision-bound token cannot be replayed as an invitation or a restriction.
        ticket = pick(page, 'end', target=owner_sid)
        for action, extra in (('invite', {'identity': 'catalog-newcomer', 'role': 'reader'}),
                              ('restrict', {'identity': owner, 'role': 'reader', 'status': 'active'})):
            fields = confirmed({k: v for k, v in ticket.items() if k != 'target'} | {'action': action} | extra)
            self.assertEqual(request(app, member, location, form=fields, verify=accepts)[0], 403)
        self.assertNotIn('catalog-newcomer', self.state('access-members.json', 'library'))
        self.assertEqual(self.state('access-members.json', 'library')[owner],
                         {'role': 'owner', 'status': 'active'})

    def test_acting_session_is_protected_and_sign_out_remains_available(self):
        app = self.app('workshop')
        owner = 'workshop-owner'
        sid, location = self.start('workshop', owner)
        other, _ = self.start('workshop', owner)
        page = request(app, owner, location)[1]
        fields = confirmed(pick(page, 'end', target=other) | {'target': sid})
        self.assertEqual(request(app, owner, location, form=fields, verify=accepts)[0], 409)
        fields = confirmed(pick(page, 'end-account', account=owner))
        self.assertEqual(request(app, owner, location, form=fields, verify=accepts)[0], 303)
        sessions = self.state('access-sessions.json')
        self.assertTrue(sessions[other]['revoked'])
        self.assertFalse(sessions[sid]['revoked'])
        page = request(app, owner, location)[1]
        self.assertEqual(request(app, owner, location,
                                 form=confirmed(pick(page, 'end-account', account=owner)), verify=accepts)[0], 404)
        self.assertEqual(request(app, owner, location, form=acknowledged(pick(page, 'sign-out')))[0], 303)
        self.assertTrue(self.state('access-sessions.json')[sid]['revoked'])
        code, page, _ = request(app, owner, location)
        self.assertEqual(code, 200)
        self.assertIn('name="action" value="start"', page)
        self.assertNotIn('name="action" value="sign-out"', page)
        self.assertEqual([row['action'] for row in self.state('access-journal.json')][-1], 'member_access.sign-out')

    def test_missing_targets_and_unknown_identities_are_refused(self):
        app = self.app('workshop')
        owner = 'workshop-owner'
        sid, location = self.start('workshop', owner)
        self.start('workshop', owner)
        page = request(app, owner, location)[1]
        for label, fields, code in (
                ('unknown-session', pick(page, 'end') | {'target': 'f' * 16}, 404),
                ('account-without-sessions', pick(page, 'end-account') | {'account': 'workshop-guest'}, 404),
                ('foreign-account', pick(page, 'end-account') | {'account': 'catalog-owner'}, 400),
                ('malformed-account', pick(page, 'end-account') | {'account': 'Not An Identity'}, 400),
                ('foreign-invitee', pick(page, 'invite') | {'identity': 'catalog-newcomer', 'role': 'viewer'}, 400),
                ('unknown-role', pick(page, 'invite') | {'identity': 'workshop-newcomer', 'role': 'steward'}, 400),
                ('existing-member', pick(page, 'invite') | {'identity': 'workshop-owner', 'role': 'viewer'}, 409)):
            with self.subTest(case=label):
                self.assertEqual(request(app, owner, location, form=confirmed(fields), verify=accepts)[0], code)
        fields = confirmed(pick(page, 'restrict', identity='workshop-member') | {'role': 'owner', 'status': 'active'})
        self.assertEqual(request(app, owner, location, form=fields, verify=accepts)[0], 303)
        self.assertEqual(request(app, owner, location, form=fields, verify=accepts)[0], 409)
        # A second pending invitation for the same identity is refused.
        sid, location, token = self.invite('workshop', owner, 'workshop-newcomer', 'viewer')
        page = request(app, owner, location)[1]
        fields = confirmed(pick(page, 'invite') | {'identity': 'workshop-newcomer', 'role': 'editor'})
        self.assertEqual(request(app, owner, location, form=fields, verify=accepts)[0], 409)

    def test_unavailable_and_invalid_snapshots_fail_closed(self):
        app = self.app('workshop')
        owner = 'workshop-owner'
        sid, location = self.start('workshop', owner)
        page = request(app, owner, location)[1]
        fields = confirmed(pick(page, 'invite') | {'identity': 'workshop-newcomer', 'role': 'viewer'})
        for name in SNAPSHOTS:
            with self.subTest(snapshot=name):
                original = self.source(name).read_bytes()
                self.source(name).write_text('{not json', encoding='utf-8')
                self.assertEqual(request(app, owner, location)[0], 503)
                self.assertEqual(request(app, owner, location, form=fields, verify=accepts)[0], 503)
                self.source(name).write_bytes(original)
        self.source('access-members.json').unlink()
        self.assertEqual(request(app, owner, location)[0], 503)
        self.assertEqual(request(app, owner, location, form=fields, verify=accepts)[0], 503)
        self.assertFalse(self.source('access-members.json').exists())
        self.assertEqual(self.state('access-invitations.json'), {})

    def test_invalid_configuration_is_refused_at_startup(self):
        config = self.source(CONFIG)
        original = json.loads(config.read_text(encoding='utf-8'))
        for label, change in (
                ('shared-path', {'sessions': 'access-members.json'}),
                ('unknown-owner-role', {'owner_role': 'steward'}),
                ('operator-not-reader', {'operators': {'catalog-owner': ['invite']}}),
                ('unknown-grant', {'operators': {'workshop-owner': ['admin']}}),
                ('empty-grants', {'operators': {'workshop-owner': []}}),
                ('single-role', {'roles': ['owner']}),
                ('zero-hours', {'session_hours': 0}),
                ('escaping-path', {'journal': '../access-journal.json'}),
                ('absolute-path', {'journal': '/tmp/access-journal.json'})):
            with self.subTest(case=label):
                config.write_text(json.dumps(original | change), encoding='utf-8')
                with self.assertRaises(ValueError):
                    create_app(config)
        data = dict(original)
        del data['roles']
        config.write_text(json.dumps(data), encoding='utf-8')
        with self.assertRaises(ValueError):
            create_app(config)
        config.write_text(json.dumps(original), encoding='utf-8')
        self.assertEqual(request(self.app('workshop'), 'workshop-owner', '/')[0], 200)

    def test_language_parity_links_and_locale_key_sets(self):
        self.assertEqual(set(MESSAGES['en']), set(MESSAGES['nl']))
        for solution, settings in SOLUTIONS.items():
            with self.subTest(solution=solution):
                owner = f"{settings['prefix']}-owner"
                sid, location = self.start(solution, owner, settings['path'])
                app = self.app(solution)
                code, page, headers = request(app, owner, location)
                self.assertEqual(code, 200)
                self.assertEqual(headers['Cache-Control'], 'no-store')
                self.assertEqual(headers['Content-Security-Policy'], "form-action 'self'")
                self.assertIn(settings['invite_label'], page)
                self.assertIn(f'href="{settings["other_link"].format(sid=sid)}"', page)
                other = request(app, owner, settings['other_link'].format(sid=sid))[1]
                self.assertIn(MESSAGES['nl' if settings['lang'] == 'en' else 'en']['heading'], other)
                page = request(app, f"{settings['prefix']}-newcomer", settings['redeem'])[1]
                self.assertIn(f'href="{settings["redeem_other"]}"', page)
                self.assertIn(MESSAGES[settings['lang']]['redeem_help'], page)
                self.assertIn(f'<html lang="{settings["lang"]}">', page)

    def test_gateway_authentication_and_fresh_password_are_enforced(self):
        app = local_login(create_app(self.root / 'workshop' / CONFIG, clock=lambda: self.now),
                          'workshop-owner', PASSWORD)
        auth = 'Basic ' + base64.b64encode(f'workshop-owner:{PASSWORD}'.encode()).decode()
        code, page, _ = request(app, None, '/', HTTP_AUTHORIZATION=auth)
        self.assertEqual(code, 200)
        code, _, headers = request(app, None, '/', form=pick(page, 'start'), HTTP_AUTHORIZATION=auth)
        self.assertEqual(code, 303)
        location = headers['Location']
        page = request(app, None, location, HTTP_AUTHORIZATION=auth)[1]
        invite = confirmed(pick(page, 'invite') | {'identity': 'workshop-newcomer', 'role': 'viewer'})
        self.assertEqual(request(app, None, location, form=invite, HTTP_AUTHORIZATION=auth)[0], 200)
        self.assertEqual(request(app, None, location, form=invite | {'password': 'wrong'},
                                 HTTP_AUTHORIZATION=auth)[0], 403)
        wrong = 'Basic ' + base64.b64encode(b'workshop-owner:no').decode()
        self.assertEqual(request(app, None, location, form=invite, HTTP_AUTHORIZATION=wrong)[0], 401)
        self.assertEqual(request(app, None, '/')[0], 401)


if __name__ == '__main__':
    unittest.main()
