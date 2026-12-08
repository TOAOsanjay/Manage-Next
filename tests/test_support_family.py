"""Family acceptance path: a case flows from intake to resolution and its knowledge article answers it.

Two independent solutions with synthetic identities witness the cross-block claims of the support and
knowledge family: signed intake and the bounded public contact entry, the requester conversation
projection across resolution, template reuse from the knowledge block, audience-filtered article
retrieval, and cross-solution denial, in English and Dutch.
"""

import base64
import hmac
import json
import shutil
import tempfile
import time
import unittest
from io import BytesIO
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from wsgiref.util import setup_testing_defaults
from wsgiref.validate import validator

from auditlog import local_login
from knowledge import create_app as knowledge_app
from support_case_register import create_app
from support_cases import SupportCases
from support_intake import create_app as intake_app
from test_knowledge import request as knowledge_request
from test_support_cases import PASSWORD, TEST_KEY, Forms, receiver

ROOT = Path(__file__).resolve().parents[1]

SOLUTIONS = {
    'workshop': dict(
        lang='en', prefix='workshop', article='bench-booking', internal='bench-checklist',
        draft='bench-transfer', template='bench-confirmation', article_title='Book a workbench',
        subject='Question about a workbench reservation', question='How do I confirm my workbench reservation?',
        received='Request received. Keep your access token private.',
        posted='Message added to your conversation.', open_state='Open', resolved_state='Resolved',
        closed='This conversation is read-only or no longer accessible.',
        configured='Local receiver configured', not_measured='No delivery observed',
        accepted='Accepted by local receiver', note='PRIVATE INTERNAL NOTE',
        rate_limited='Too many contact attempts. Try again in one minute.'),
    'library': dict(
        lang='nl', prefix='catalog', article='practice-return', internal='return-review',
        draft='practice-renewal', template='return-confirmation', article_title='Lever een oefenboek in',
        subject='Vraag over een oefenboek', question='Hoe lever ik een oefenboek in?',
        received='Verzoek ontvangen. Houd je toegangstoken geheim.',
        posted='Bericht toegevoegd aan je gesprek.', open_state='Open', resolved_state='Opgelost',
        closed='Dit gesprek is alleen-lezen of niet meer toegankelijk.',
        configured='Lokale ontvanger ingesteld', not_measured='Geen bezorging waargenomen',
        accepted='Ontvangen door de lokale ontvanger', note='PRIVÉ INTERNE NOTITIE',
        rate_limited='Te veel contactpogingen. Probeer het over een minuut opnieuw.'),
}


class SupportFamilyAcceptance(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='mn-support-family-')
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.config, self.register, self.knowledge = {}, {}, {}
        for solution in SOLUTIONS:
            root = self.root / solution
            root.mkdir()
            for name in ('support-cases.json', 'support-case-events.json', 'knowledge.json',
                         'support-catalog.json'):
                shutil.copyfile(ROOT / 'examples' / solution / name, root / name)
            self.config[solution] = root / 'support-cases.json'
            self.register[solution] = create_app(self.config[solution])
            self.knowledge[solution] = validator(knowledge_app(root / 'knowledge.json'))

    def api(self, path, data=None, *, solution, token='', sign=False, now=None, status=200):
        lang = SOLUTIONS[solution]['lang']
        body = json.dumps(data).encode() if data is not None else b''
        env = {'wsgi.input': BytesIO(body), 'CONTENT_TYPE': 'application/json',
               'CONTENT_LENGTH': str(len(body)), 'PATH_INFO': path, 'QUERY_STRING': 'lang=' + lang,
               'REQUEST_METHOD': 'POST' if data is not None else 'GET', 'HTTP_AUTHORIZATION': 'Bearer ' + token}
        if sign:
            env['HTTP_X_INTAKE_SIGNATURE'] = self.signature(solution, body)
        app = intake_app(self.config[solution], TEST_KEY, clock=time.time if now is None else lambda: now)
        response = []
        result = json.loads(b''.join(app(env, lambda s, h: response.extend((int(s[:3]), dict(h))))))
        self.assertIn(response[0], status if isinstance(status, tuple) else (status,), result)
        self.assertEqual(response[1]['Content-Language'], lang)
        return result, response[1]

    def signature(self, solution, body):
        return hmac.digest(TEST_KEY, f'intake:{solution}:'.encode() + body, 'sha256').hex()

    def request(self, route='/', *, solution, role='operator', user=None, form=None, method=None):
        lang = SOLUTIONS[solution]['lang']
        url = urlsplit(route)
        user = user or f'{solution}-{role}'
        payload = urlencode(form, doseq=True).encode() if form is not None else b''
        env = {}
        setup_testing_defaults(env)
        env.update(PATH_INFO=url.path, QUERY_STRING=url.query or ('lang=nl' if lang == 'nl' else ''),
                   REQUEST_METHOD=method or ('POST' if form is not None else 'GET'),
                   CONTENT_TYPE='application/x-www-form-urlencoded', CONTENT_LENGTH=str(len(payload)))
        env['HTTP_AUTHORIZATION'] = 'Basic ' + base64.b64encode(f'{user}:{PASSWORD}'.encode()).decode()
        env['wsgi.input'] = BytesIO(payload)
        response = []
        body = b''.join(local_login(self.register[solution], user, PASSWORD)(
            env, lambda status, headers: response.extend((status, dict(headers))))).decode()
        return int(response[0].split()[0]), response[1], body

    def forms(self, route='/', **options):
        status, _, text = self.request(route, **options)
        self.assertEqual(status, 200, text)
        return Forms(text).forms

    def submit(self, route, action, fields, *, form=None, status=303, **options):
        if form is None:
            form = self.forms(route, **options)[action]
        code, headers, body = self.request(route, form={**form, **fields}, **options)
        self.assertEqual(code, status, body)
        return headers['Location'] if status == 303 else body

    def article(self, solution, user, entry_id, *, lang=None, route='/api/knowledge', status=200):
        query = f'?lang={lang or SOLUTIONS[solution]["lang"]}&id={entry_id}'
        code, body, _ = knowledge_request(self.knowledge[solution], user, route + query)
        self.assertEqual(code, status, body)
        return body

    def intake_case(self, solution, request_id='e' * 64):
        spec = SOLUTIONS[solution]
        data = dict(request=request_id, subject=spec['subject'], description='Synthetic family exercise')
        receipt, _ = self.api('/intake', data, solution=solution, sign=True, status=201)
        self.assertEqual(receipt['message'], spec['received'])
        return receipt

    def prepare_answer(self, solution, receipt):
        """Assign, note internally and compose the answer from a published knowledge template."""
        spec = SOLUTIONS[solution]
        detail = '/cases/' + receipt['case']
        # The support agent retrieves the published response template from this solution's knowledge block.
        code, template, _ = knowledge_request(
            self.knowledge[solution], f'{spec["prefix"]}-support', '/api/knowledge?id=' + spec['template'])
        self.assertEqual(code, 200, template)
        answer = json.loads(template)['body']
        self.submit(detail, 'assign', {'assignee': f'{solution}-handler'}, solution=solution)
        self.submit(detail, 'note', {'note': spec['note']}, solution=solution)
        self.submit(detail, 'reply', {'text': answer}, solution=solution)
        return detail, answer

    def deliver(self, solution, detail, *, resolve=True):
        with receiver(SupportCases(self.config[solution])):
            self.submit(detail, 'send', {'password': PASSWORD}, solution=solution)
        if resolve:
            for state in ('in-progress', 'resolved'):
                self.submit(detail, 'status', {'state': state}, solution=solution)

    def test_case_flows_from_intake_to_resolution_and_its_article_is_retrievable(self):
        for solution, spec in SOLUTIONS.items():
            with self.subTest(solution=solution):
                lang, prefix = spec['lang'], spec['prefix']
                receipt = self.intake_case(solution)
                route = '/conversation/' + receipt['case']
                detail = '/cases/' + receipt['case']
                access = dict(token=receipt['token'], solution=solution)
                # Channel inspection: the queue reports the configured destination, never a live check.
                queue = self.request(solution=solution)[2]
                self.assertIn(spec['configured'], queue)
                self.assertIn(spec['not_measured'], queue)
                self.assertIn(detail, queue)
                # The requester posts a question; the conversation stays an allowlisted projection.
                question = dict(request='a' * 32, text=spec['question'])
                posted, _ = self.api(route, question, status=201, **access)
                self.assertEqual(posted['message'], spec['posted'])
                baseline = dict(subject=spec['subject'], description='Synthetic family exercise',
                                read_only=False, state=spec['open_state'],
                                messages=[dict(sender='requester', text=spec['question'])])
                self.assertEqual(self.api(route, **access)[0], baseline)
                # The composed template answer stays invisible to the requester until delivered.
                prepared, answer = self.prepare_answer(solution, receipt)
                self.assertEqual(prepared, detail)
                self.assertEqual(self.api(route, **access)[0], baseline)
                self.assertIn(spec['note'], self.request(detail, solution=solution)[2])
                self.deliver(solution, detail, resolve=False)
                delivered = {**baseline, 'messages': [*baseline['messages'], dict(sender='support', text=answer)]}
                self.assertEqual(self.api(route, **access)[0], delivered)
                self.assertIn(spec['accepted'], self.request(solution=solution)[2])
                # Resolution closes the case for writing but keeps it readable for the requester.
                for state in ('in-progress', 'resolved'):
                    self.submit(detail, 'status', {'state': state}, solution=solution)
                closed = {**delivered, 'read_only': True, 'state': spec['resolved_state']}
                self.assertEqual(self.api(route, **access)[0], closed)
                # The article that answers the case is retrievable by the customer audience, in case language.
                data = json.loads(self.article(solution, f'{prefix}-customer', spec['article']))
                self.assertEqual(data['title'], spec['article_title'])
                self.assertTrue(data['body'].strip())
                page = knowledge_request(self.knowledge[solution], f'{prefix}-customer', f'/?lang={lang}')[1]
                self.assertIn(f'<html lang="{lang}">', page)
                self.assertIn(spec['article_title'], page)
                # Intake secrets never reach the journal.
                journal = SupportCases(self.config[solution]).journal.read_text()
                body = json.dumps(dict(request='e' * 64, subject=spec['subject'],
                                       description='Synthetic family exercise')).encode()
                for secret in (receipt['token'], 'e' * 64, self.signature(solution, body), PASSWORD):
                    self.assertNotIn(secret, journal)

    def test_resolved_cases_stay_readable_and_hide_administration_and_missing_articles(self):
        for solution, spec in SOLUTIONS.items():
            with self.subTest(solution=solution):
                prefix = spec['prefix']
                receipt = self.intake_case(solution, request_id='d' * 64)
                detail, _ = self.prepare_answer(solution, receipt)
                self.deliver(solution, detail)
                route = '/conversation/' + receipt['case']
                conversation = self.api(route, token=receipt['token'], solution=solution)[0]
                self.assertEqual(set(conversation), {'subject', 'description', 'state', 'read_only', 'messages'})
                self.assertTrue(conversation['read_only'])
                self.assertEqual(conversation['state'], spec['resolved_state'])
                # Requester-visible boundary: internal notes and case administration never appear.
                self.assertNotIn(spec['note'], json.dumps(conversation, ensure_ascii=False))
                self.assertNotIn(spec['note'], self.request(solution=solution)[2])
                self.assertNotIn(f'{solution}-handler', json.dumps(conversation))
                # A resolved case refuses new requester replies.
                refused, _ = self.api(route, dict(request='b' * 32, text='One more question'),
                                      token=receipt['token'], solution=solution, status=409)
                self.assertEqual(refused['message'], spec['closed'])
                # Operators keep reading resolved cases; reply and send administration is gone.
                self.assertEqual(self.request(detail, solution=solution, role='reader')[0], 200)
                forms = self.forms(detail, solution=solution)
                for action in ('reply', 'send'):
                    self.assertNotIn(action, forms)
                self.assertIn(spec['resolved_state'], self.request(detail, solution=solution)[2])
                # Missing and audience-excluded articles are 404 on both routes, in both languages.
                for lang in ('en', 'nl'):
                    for entry_route in ('/api/knowledge', '/'):
                        self.article(solution, f'{prefix}-customer', 'no-such-article',
                                     lang=lang, route=entry_route, status=404)
                self.article(solution, f'{prefix}-customer', spec['internal'], status=404)
                self.article(solution, f'{prefix}-customer', spec['internal'], route='/', status=404)
                self.assertIn('body', self.article(solution, f'{prefix}-support', spec['internal']))
                self.article(solution, f'{prefix}-customer', spec['draft'], status=404)
                self.article(solution, f'{prefix}-support', spec['draft'], status=404)
                self.assertIn('body', self.article(solution, f'{prefix}-editor', spec['draft']))

    def test_cross_solution_denials_leave_both_solutions_unchanged(self):
        receipt = self.intake_case('workshop')
        journals = {s: SupportCases(self.config[s]).journal.read_bytes() for s in SOLUTIONS}
        catalogs = {s: (self.root / s / 'support-catalog.json').read_bytes() for s in SOLUTIONS}
        detail = '/cases/' + receipt['case']
        # The workshop case does not exist for the library register, and library identities are outsiders.
        self.assertEqual(self.request(detail, solution='library')[0], 404)
        self.assertEqual(self.request(detail, solution='workshop', user='library-operator')[0], 403)
        self.assertEqual(self.request(detail, solution='workshop', user='catalog-customer')[0], 403)
        # A workshop capability token is refused by the library intake.
        self.api('/conversation/' + receipt['case'], token=receipt['token'], solution='library', status=403)
        # A signature over the workshop scope is refused by the library intake.
        body = json.dumps(dict(request='e' * 64, subject=SOLUTIONS['workshop']['subject'],
                               description='Synthetic family exercise')).encode()
        env = {'wsgi.input': BytesIO(body), 'CONTENT_TYPE': 'application/json',
               'CONTENT_LENGTH': str(len(body)), 'PATH_INFO': '/intake', 'QUERY_STRING': '',
               'REQUEST_METHOD': 'POST', 'HTTP_X_INTAKE_SIGNATURE': self.signature('workshop', body)}
        response = []
        intake_app(self.config['library'], TEST_KEY)(env, lambda s, h: response.append(int(s[:3])))
        self.assertEqual(response[0], 403)
        # Knowledge grants are exact-name per solution: foreign identities read nothing.
        for user in ('workshop-customer', 'workshop-support', 'workshop-editor'):
            for path in ('/', '/api/knowledge'):
                self.assertEqual(knowledge_request(self.knowledge['library'], user, path)[0], 403)
        for user in ('catalog-customer', 'catalog-support', 'catalog-editor'):
            for path in ('/', '/api/knowledge'):
                self.assertEqual(knowledge_request(self.knowledge['workshop'], user, path)[0], 403)
        self.assertEqual({s: SupportCases(self.config[s]).journal.read_bytes() for s in SOLUTIONS}, journals)
        self.assertEqual({s: (self.root / s / 'support-catalog.json').read_bytes() for s in SOLUTIONS}, catalogs)

    def test_public_contact_availability_is_a_bounded_admission_state(self):
        def contact(solution, mark, now, status=201):
            return self.api('/contact', dict(request=mark * 64, subject='Public question',
                                             description='Synthetic'), solution=solution,
                            now=now, status=status)
        for mark in '789':
            contact('workshop', mark, 1000)
        denied, headers = contact('workshop', '0', 1030, status=429)
        self.assertEqual(denied['message'], SOLUTIONS['workshop']['rate_limited'])
        self.assertEqual(headers['Retry-After'], '60')
        # The library budget is independent, and the workshop window slides.
        contact('library', '1', 1030)
        contact('workshop', '0', 1061)
        for mark in '234':
            contact('library', mark, 2000)
        denied, _ = contact('library', '5', 2030, status=429)
        self.assertEqual(denied['message'], SOLUTIONS['library']['rate_limited'])


if __name__ == '__main__':
    unittest.main()
