import os
import unittest
from datetime import datetime
from unittest.mock import Mock, patch

import local_runner as runner
from api import CheckinClient


class ManualReportTests(unittest.TestCase):
    def setUp(self):
        stamp = datetime(2026, 1, 5, 20, 0, tzinfo=runner.ZONE)
        self.ms = int(stamp.timestamp() * 1000)
        self.enterContext(patch.dict(os.environ, CHECKIN_MANUAL_AT=stamp.isoformat()))

    def test_report_time_is_preserved_with_server_offset(self):
        data = {'fwqsj': self.ms + 12000}
        extra = runner.manual_location(data, self.ms + 10000, self.ms + 11000)
        client = CheckinClient('demo', 'demo')
        with patch.object(client, '_post_des') as post:
            client.submit(1, 2, 'demo', dk_nonce='test', **extra)
        body = post.call_args.args[1]
        self.assertEqual(body['dwsj'], self.ms + 2000)
        self.assertEqual(body['dwly'], 'manual')
        self.assertEqual(body['accuracy'], -1)
        self.assertNotIn('wxCode', body)
        self.assertEqual(body['dkNonce'], 'test')

    def test_expired_future_and_bad_server_time(self):
        for age in (-1, 240000, 86400000):
            with self.assertRaises(ValueError):
                runner.manual_location({}, self.ms, self.ms + age)
        with self.assertRaises(ValueError):
            runner.manual_location({'fwqsj': 1}, self.ms, self.ms)

    def test_no_automatic_timestamp(self):
        del os.environ['CHECKIN_MANUAL_AT']
        self.assertEqual(runner.manual_location({}, self.ms, self.ms), {})

    def test_manual_plan_never_skips_window_or_duplicate_guard(self):
        current = datetime(2026, 1, 5, 20, 12, tzinfo=runner.ZONE)
        self.assertEqual(runner.make_plan(current, {})['planned_at'], current.replace(minute=13).isoformat())
        current = current.replace(minute=15)
        self.assertEqual(runner.make_plan(current, {})['planned_at'], current.isoformat())
        for phase in runner.NO_RESUBMIT:
            previous = dict(date='2026-01-05', phase=phase)
            self.assertIs(runner.make_plan(current, previous), previous)

    def run_report(self, age, ticket, checked=False):
        client = Mock()
        data = dict(sfydk=checked, dkbc='demo', kdk=True, lx=3, dkNonce=ticket)
        client.query_dkbc.side_effect = [dict(code=200, data=data), dict(code=200, data=dict(sfydk=True))]
        client.submit.return_value = dict(code=200)
        with patch.dict(os.environ, CHECKIN_LNG='110', CHECKIN_LAT='30', CHECKIN_DKLB='PA'), \
                patch.object(runner, 'get_auth', return_value=('demo', 'demo')), \
                patch.object(runner, 'load_environment'), patch.object(runner, 'write_json'), \
                patch.object(runner, 'CheckinClient', return_value=client), \
                patch.object(runner.time, 'time_ns', return_value=(self.ms + age)*1000000):
            return runner.run_once(submit=True)['phase'], client

    def test_valid_report_sent_once(self):
        phase, client = self.run_report(239999, 'demo')
        self.assertEqual(phase, 'submitted')
        client.submit.assert_called_once()
        self.assertEqual(client.submit.call_args.kwargs['manual_at_ms'], self.ms)

    def test_expired_missing_ticket_and_checked_stop_before_submit(self):
        for age, ticket, checked in [(240000, 'demo', False), (0, None, False), (0, 'demo', True)]:
            phase, client = self.run_report(age, ticket, checked)
            self.assertEqual(phase, 'already_checked' if checked else 'failed')
            client.submit.assert_not_called()

    def test_never_follow_post_redirect_or_log_cookie(self):
        client = CheckinClient('demo', 'demo')
        with patch.object(client.session, 'post') as post:
            post.return_value.content = b'{"code":331}'
            post.return_value.request.headers = {'Cookie':'private'}
            self.assertEqual(client.submit(1, 2, 'demo')['code'], 331)
            post.assert_called_once()
            self.assertFalse(post.call_args.kwargs['allow_redirects'])
            self.assertEqual(runner.cookie_status(client), '有')
