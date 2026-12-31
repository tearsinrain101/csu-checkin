from datetime import datetime
import os
import unittest
from unittest.mock import Mock, patch

import local_runner as runner


class LocalRunnerTests(unittest.TestCase):
    def test_plan_covers_full_window_and_reuses_chosen_time(self):
        current = datetime(2026, 10, 23, 9, 0, tzinfo=runner.ZONE)
        first = runner.make_plan(current, {}, choose=lambda n: 0)
        last = runner.make_plan(current, {}, choose=lambda n: n - 1)
        self.assertEqual(first['planned_at'], '2026-10-23T20:13:00+08:00')
        self.assertEqual(last['planned_at'], '2026-10-23T20:23:00+08:00')
        self.assertEqual(runner.make_plan(current, last), last)

    def test_late_wakeup_never_schedules_in_past(self):
        current = datetime(2026, 10, 23, 20, 18, 3, 500000, tzinfo=runner.ZONE)
        plan = runner.make_plan(current, {}, choose=lambda n: 0)
        self.assertGreaterEqual(datetime.fromisoformat(plan['planned_at']), current)

    def test_late_start_runs_immediately_and_success_is_preserved(self):
        current = datetime(2026, 10, 23, 23, 0, tzinfo=runner.ZONE)
        plan = runner.make_plan(current, {}, choose=Mock(side_effect=AssertionError('不应继续随机等待')))
        self.assertEqual(datetime.fromisoformat(plan['planned_at']), current)
        done = {'date': '2026-10-23', 'phase': 'submitted'}
        self.assertEqual(runner.make_plan(current, done), done)

    def invoke(self, *, submit=False, can=True, kdk=True, already=0, confirmed=True, lx=None, dklb='PA', submit_error=None):
        client = Mock()
        initial = {'code': '200', 'data': {'dkbc': 'test-shift', 'kdk': kdk, 'sfydk': already}}
        if lx is not None:
            initial['data']['lx'] = lx
        client.query_dkbc.side_effect = [initial] + [{'code': '200', 'data': {'sfydk': int(confirmed)}}] * 3
        client.check_range.return_value = {'code': '200', 'data': {'canDk': can}}
        client.submit.return_value = {'code': '200'}
        client.submit.side_effect = submit_error
        with patch.dict(os.environ, {'CHECKIN_LNG': '110.0', 'CHECKIN_LAT': '30.0', 'CHECKIN_COORD': 'gcj02', 'CHECKIN_DKLB': dklb}), \
                patch.object(runner.time, 'sleep'), patch.object(runner, 'write_json'), patch.object(runner, 'load_environment'), patch.object(runner, 'get_auth', return_value=('test', 'test')), \
                patch.object(runner, 'CheckinClient', return_value=client):
            result = runner.run_once(submit=submit)
        return result, client

    def test_dry_run_checks_supplied_coordinates_and_never_submits(self):
        result, client = self.invoke()
        self.assertEqual(result['phase'], 'dry_run')
        client.check_range.assert_called_once_with(110.0, 30.0, 'PA')
        client.submit.assert_not_called()

    def test_range_failure_never_submits(self):
        result, client = self.invoke(submit=True, can=False)
        self.assertEqual(result['phase'], 'out_of_range')
        client.submit.assert_not_called()

    def test_regular_pa_does_not_use_inapplicable_range_endpoint(self):
        for lx in (0, 1, 3, '3'):
            with self.subTest(lx=lx):
                result, client = self.invoke(submit=True, can=False, lx=lx)
                self.assertEqual(result['phase'], 'submitted')
                client.check_range.assert_not_called()
                client.submit.assert_called_once_with(110.0, 30.0, 'test-shift', dkdz='', dk_nonce=None)

    def test_regular_pa_dry_run_never_submits(self):
        result, client = self.invoke(lx=3, can=False)
        self.assertEqual(result['phase'], 'dry_run')
        client.check_range.assert_not_called()
        client.submit.assert_not_called()

    def test_stay_on_campus_still_enforces_range(self):
        result, client = self.invoke(submit=True, lx=2, dklb='LX', can=False)
        self.assertEqual(result['phase'], 'out_of_range')
        client.check_range.assert_called_once_with(110.0, 30.0, 'LX')
        client.submit.assert_not_called()

    def test_unknown_pa_type_still_enforces_range(self):
        for lx in (None, '', 99):
            with self.subTest(lx=lx):
                result, client = self.invoke(submit=True, lx=lx, can=False)
                self.assertEqual(result['phase'], 'out_of_range')
                client.check_range.assert_called_once_with(110.0, 30.0, 'PA')
                client.submit.assert_not_called()

    def test_already_checked_never_submits(self):
        result, client = self.invoke(submit=True, already='1')
        self.assertEqual(result['phase'], 'already_checked')
        client.submit.assert_not_called()

    def test_string_false_does_not_allow_checkin(self):
        result, client = self.invoke(submit=True, kdk='false')
        self.assertEqual(result['phase'], 'outside_period')
        client.submit.assert_not_called()

    def test_success_submits_once_at_supplied_location(self):
        result, client = self.invoke(submit=True)
        self.assertEqual(result['phase'], 'submitted')
        client.submit.assert_called_once_with(110.0, 30.0, 'test-shift', dkdz='', dk_nonce=None)

    def test_current_shift_ticket_is_forwarded_once_and_not_logged(self):
        # 在请求编码前检查字段，模拟两次独立运行，确保不会复用旧凭据。
        for shift, ticket in [('first', 'demo-A'), ('second', 'demo-B'), ('legacy', None)]:
            data = dict(dkbc=shift, kdk=True, sfydk=0, lx=3)
            if ticket:
                data['dkNonce'] = ticket
            replies = [{'code':200, 'data':data}, {'code':200},
                       {'code':200,'data':{'sfydk':1, 'dkNonce':'unused'}}]
            with self.subTest(shift=shift), patch.dict(os.environ, {
                    'CHECKIN_LNG':'110', 'CHECKIN_LAT':'30', 'CHECKIN_COORD':'gcj02',
                    'CHECKIN_DKLB':'PA', 'CHECKIN_DKDZ':''}), \
                    patch.object(runner,'load_environment'), patch.object(runner,'write_json') as write, \
                    patch.object(runner,'log') as log, patch.object(runner,'get_auth',return_value=('test','test')), \
                    patch('api.time_ns', return_value=1798719180123456789), \
                    patch.object(runner.CheckinClient,'_post_des',autospec=True,side_effect=replies) as post:
                result = runner.run_once(submit=True)
                self.assertEqual(result['phase'],'submitted')
                query, send, confirm = post.call_args_list
                self.assertIs(send.args[0],query.args[0])
                self.assertIs(confirm.args[0],query.args[0])
                self.assertTrue(send.args[1].endswith('/xspadk'))
                self.assertEqual(query.args[1],confirm.args[1])
                expected = dict(jd=110.0, wd=30.0, dkdz='', dkbc=shift,
                                dwly='configured', accuracy=-1, dwsj=1798719180123)
                if ticket:
                    expected['dkNonce'] = ticket
                    self.assertNotIn(ticket,str((write.call_args_list,log.call_args_list,result)))
                self.assertEqual(send.args[2],expected)

    def test_331_on_query_never_forces_login_or_submission(self):
        client = Mock()
        client.query_dkbc.return_value = dict(code=331, message='请刷新页面后重新打卡 PRIVATE')
        with patch.dict(os.environ, CHECKIN_LNG='110', CHECKIN_LAT='30'), \
                patch.object(runner,'load_environment'), patch.object(runner,'log') as log, \
                patch.object(runner,'get_auth',return_value=('test','test')) as auth, \
                patch.object(runner,'CheckinClient',return_value=client):
            with self.assertRaises(RuntimeError):
                runner.run_once(submit=True)
            auth.assert_called_once_with()
            client.query_dkbc.assert_called_once()
            client.submit.assert_not_called()
            self.assertIn('刷新页面',str(log.call_args_list))
            self.assertNotIn('PRIVATE',str(log.call_args_list))

    def test_331_on_submit_only_rechecks_and_redacts_message(self):
        for message, label in [('请在微信小程序中打卡','小程序'),('请刷新页面后重新打卡','刷新页面')]:
            reply = {'code':331,'message':message+' PRIVATE'}
            with self.subTest(label=label), patch.object(runner,'log') as log:
                result, client = self.invoke(submit=True,lx=3,submit_error=[reply],confirmed=False)
                self.assertEqual(result['phase'],'submitted_unconfirmed')
                client.submit.assert_called_once()
                self.assertEqual(client.query_dkbc.call_count,4)
                self.assertIn(label,str(log.call_args_list))
                self.assertNotIn('PRIVATE',str((log.call_args_list,result)))

    def test_unconfirmed_submission_never_reposts(self):
        result, client = self.invoke(submit=True, confirmed=False)
        self.assertEqual(result['phase'], 'submitted_unconfirmed')
        self.assertEqual(client.query_dkbc.call_count, 4)
        self.assertEqual(client.submit.call_count, 1)
        current = datetime(2026, 10, 23, 20, 18, tzinfo=runner.ZONE)
        previous = {'date': current.date().isoformat(), **result}
        self.assertEqual(runner.make_plan(current, previous), previous)

    def test_submit_timeout_requires_confirmation_before_retry(self):
        result, client = self.invoke(submit=True, lx=3, confirmed=False, submit_error=runner.requests.Timeout())
        self.assertEqual(result['phase'], 'submitted_unconfirmed')
        self.assertEqual(client.submit.call_count, 1)
        self.assertEqual(client.query_dkbc.call_count, 4)

    def test_unclear_reply_is_checked_without_reposting(self):
        for reply in ({'code': 500}, {}, [], {'code':'bad'}):
            with self.subTest(reply=reply):
                result, client = self.invoke(submit=True, submit_error=[reply], confirmed=False)
                self.assertEqual(result['phase'], 'submitted_unconfirmed')
                self.assertIn('仍显示未打卡', result['message'])
                self.assertEqual(client.query_dkbc.call_count, 4)
                client.submit.assert_called_once()

    def test_unclear_reply_followed_by_school_confirmation(self):
        result, client = self.invoke(submit=True, submit_error=[{'code': 409}])
        self.assertEqual(result['phase'], 'already_checked')
        self.assertEqual(client.query_dkbc.call_count, 2)
        client.submit.assert_called_once()

    def test_diagnostic_privacy(self):
        self.assertEqual(runner.submit_summary(200, {'code': 403, 'msg':'位置异常 SECRET'}),
                         '提交 HTTP=200，业务码=403，位置相关')
        for code in ('SECRET', '1234567890', 'abc\n::warning::', None):
            self.assertEqual(runner.submit_summary(403, {'code':code, 'message':'SECRET'}),
                             '提交 HTTP=403，业务码=' + ('缺失' if code is None else '非标准') + '，无可分类提示')

    def run_scheduled_at(self, current, previous=None, result=None):
        from contextlib import nullcontext
        with patch.object(runner, 'exclusive', return_value=nullcontext()), \
                patch.object(runner, 'now', return_value=current), \
                patch.object(runner, 'read_json', return_value=previous or {}), \
                patch.object(runner, 'write_json'), patch.object(runner, 'run_once', return_value=result or {'phase': 'submitted'}) as run:
            status = runner.scheduled()
        return status, run

    def test_delayed_job_attempts_after_2023(self):
        current = datetime(2026, 10, 23, 20, 24, tzinfo=runner.ZONE)
        status, run = self.run_scheduled_at(current)
        self.assertEqual(status, 0)
        run.assert_called_once_with(submit=True, scheduled_day='2026-10-23')

    def test_old_window_closed_state_is_recoverable(self):
        current = datetime(2026, 10, 23, 21, 0, tzinfo=runner.ZONE)
        status, run = self.run_scheduled_at(current, {'date': '2026-10-23', 'phase': 'window_closed'})
        self.assertEqual(status, 0)
        run.assert_called_once_with(submit=True, scheduled_day='2026-10-23')

    def test_late_wakeup_executes_existing_plan(self):
        current = datetime(2026, 10, 23, 21, 0, tzinfo=runner.ZONE)
        previous = {'date': '2026-10-23', 'planned_at': '2026-10-23T20:20:00+08:00', 'phase': 'waiting'}
        status, run = self.run_scheduled_at(current, previous)
        self.assertEqual(status, 0)
        run.assert_called_once_with(submit=True, scheduled_day='2026-10-23')

    def test_delayed_job_respects_school_closed_result(self):
        current = datetime(2026, 10, 23, 23, 45, tzinfo=runner.ZONE)
        status, run = self.run_scheduled_at(current, result={'phase': 'outside_period'})
        self.assertEqual(status, 1)
        run.assert_called_once_with(submit=True, scheduled_day='2026-10-23')

    def test_waiting_across_midnight_never_submits(self):
        from contextlib import nullcontext
        start = datetime(2026, 10, 23, 20, 13, tzinfo=runner.ZONE)
        next_day = datetime(2026, 10, 24, 0, 0, tzinfo=runner.ZONE)
        previous = {'date': '2026-10-23', 'planned_at': '2026-10-23T20:20:00+08:00'}
        with patch.object(runner, 'exclusive', return_value=nullcontext()), \
                patch.object(runner, 'now', side_effect=[start, next_day, next_day, next_day]), \
                patch.object(runner, 'read_json', return_value=previous), \
                patch.object(runner, 'write_json') as write, patch.object(runner, 'log'), \
                patch.object(runner, 'run_once') as run:
            self.assertEqual(runner.scheduled(), 1)
        run.assert_not_called()
        self.assertEqual(write.call_args.args[1]['phase'], 'window_closed')

    def test_late_same_day_submission_is_not_repeated(self):
        current = datetime(2026, 10, 23, 21, 0, tzinfo=runner.ZONE)
        status, run = self.run_scheduled_at(current, {'date': '2026-10-23', 'phase': 'submitted'})
        self.assertEqual(status, 0)
        run.assert_not_called()

    def test_cross_day_cloud_schedule_never_waits_or_calls_school(self):
        for hour in (2, 3, 19):
            with self.subTest(hour=hour), patch.dict(os.environ, {'GITHUB_EVENT_NAME': 'schedule'}), \
                    patch.object(runner.time, 'sleep') as sleep:
                status, run = self.run_scheduled_at(datetime(2026, 10, 25, hour, 0, tzinfo=runner.ZONE))
                self.assertEqual(status, 1)
                run.assert_not_called()
                sleep.assert_not_called()

    def test_submission_marker_is_persisted_before_network(self):
        seen = []
        client = Mock()
        client.query_dkbc.return_value = {'code': 200, 'data': {'kdk': True, 'sfydk': 0, 'lx': 3, 'dkbc': 'test'}}
        def submit(*args, **kwargs):
            self.assertEqual(seen[-1]['phase'], 'submitting')
            raise runner.requests.Timeout()
        client.submit.side_effect = submit
        with patch.dict(os.environ, {'CHECKIN_LNG': '110', 'CHECKIN_LAT': '30', 'CHECKIN_DKLB': 'PA', 'CHECKIN_COORD': 'gcj02'}), \
                patch.object(runner, 'load_environment'), patch.object(runner, 'get_auth', return_value=('test', 'test')), \
                patch.object(runner, 'CheckinClient', return_value=client), \
                patch.object(runner, 'write_json', side_effect=lambda path, value: seen.append(dict(value))):
            self.assertEqual(runner.run_once(submit=True)['phase'], 'submitted_unconfirmed')


if __name__ == '__main__':
    unittest.main()
