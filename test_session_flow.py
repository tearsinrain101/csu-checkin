"""模拟登录及业务请求，不接触真实账号或网络。"""
import os
import unittest
from unittest.mock import patch

import requests

import local_runner as runner
from api import QXJ_URL


class SessionFlowTests(unittest.TestCase):
    def check_flow(self, cached, refresh=False):
        domain = 'zhxg.csu.edu.cn'
        saved = [dict(name='sid', value='cached', domain=domain, expires=-1),
                 dict(name='expired', value='private', domain=domain, expires=1),
                 dict(name='other', value='private', domain='ca.csu.edu.cn'),
                 dict(name='wide', value='private', domain='.csu.edu.cn'),
                 dict(name='limited', value='private', domain=domain, path='/other')]
        files = {runner.COOKIES: saved, runner.CREDENTIALS: dict(username='demo', password='demo')}
        config = dict(token='demo', casual='demo') if cached else {}
        observed = []

        def login(user, password, session):
            self.assertIn('other', session.cookies)
            session.cookies.set('sid', 'fresh', domain=domain, secure=True)
            session.cookies.set('wide', 'private', domain='.csu.edu.cn')
            return 'new', 'demo', '', user

        def post(client, url, payload):
            self.assertTrue(client.session.verify)
            self.assertTrue({'other', 'wide', 'expired'}.isdisjoint(client.session.cookies.keys()))
            insecure = client.session.prepare_request(requests.Request('POST', url.replace('https:', 'http:')))
            self.assertNotIn('sid=', insecure.headers.get('Cookie', ''))
            request = client.session.prepare_request(requests.Request('POST', url))
            observed.append(request.headers.get('Cookie'))
            if refresh and len(observed) == 1:
                return dict(code=401)
            if url.endswith('/xspadk'):
                self.assertEqual(payload['dkNonce'], 'once')
                return dict(code=200)
            self.assertTrue(url.startswith(QXJ_URL))
            if len(observed) == 1 + int(refresh):
                client.session.cookies.set('step', 'query', domain=domain, secure=True)
                return dict(code=200, data=dict(sfydk=0, kdk=True, lx=3, dkbc='demo', dkNonce='once'))
            return dict(code=200, data=dict(sfydk=1))

        with patch.dict(os.environ, dict(CHECKIN_LNG='110', CHECKIN_LAT='30'), clear=True), \
                patch.object(runner, 'load_environment'), patch.object(runner, 'write_json'), \
                patch.object(runner, 'read_json', side_effect=lambda path, *args: files[path]), \
                patch.object(runner, 'load_config', return_value=config), \
                patch.object(runner, '_token_expired', return_value=False), \
                patch.object(runner, 'cas_login', side_effect=login) as auth, \
                patch.object(runner.CheckinClient, '_post_des', autospec=True, side_effect=post), \
                patch.object(runner, 'log') as log:
            self.assertEqual(runner.run_once(submit=True)['phase'], 'submitted')
            self.assertEqual(auth.call_count, int(not cached or refresh))
            self.assertNotIn('sid=', str(log.call_args_list))
        sid = 'sid=cached' if cached and not refresh else 'sid=fresh'
        self.assertEqual(observed, ['sid=cached'] * int(refresh) +
                         [sid, sid + '; step=query', sid + '; step=query'])

    def test_cached(self):
        self.check_flow(True)

    def test_login(self):
        self.check_flow(False)

    def test_refresh_after_401(self):
        self.check_flow(True, refresh=True)
