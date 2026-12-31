import os
import unittest
from datetime import datetime
from unittest.mock import patch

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

    def test_never_follow_post_redirect_or_log_cookie(self):
        client = CheckinClient('demo', 'demo')
        with patch.object(client.session, 'post') as post:
            post.return_value.content = b'{"code":331}'
            post.return_value.request.headers = {'Cookie':'private'}
            self.assertEqual(client.submit(1, 2, 'demo')['code'], 331)
            post.assert_called_once()
            self.assertFalse(post.call_args.kwargs['allow_redirects'])
            self.assertEqual(runner.cookie_status(client), '有')
