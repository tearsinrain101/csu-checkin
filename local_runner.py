"""本机平安打卡：每日随机计划、登录续期与重复提交保护。"""
import argparse
from contextlib import contextmanager
from datetime import datetime, time as daytime, timedelta
import fcntl
import json
import os
from pathlib import Path
import secrets
import time
from zoneinfo import ZoneInfo

import requests

from api import CheckinClient
from auth import LoginError, _token_expired, cas_login
from config import load_config
from coordinates import to_gcj02
from dot_window import validate

ROOT = Path(__file__).resolve().parent
ZONE = ZoneInfo('Asia/Shanghai')
STATE = ROOT / '.local-state.json'
CREDENTIALS = ROOT / '.local-credentials.json'
COOKIES = ROOT / '.cas-session.json'
SUCCESS = {'submitted', 'already_checked'}
NO_RESUBMIT = SUCCESS | {'submitted_unconfirmed', 'submitting'}
# 依照 12 月 4 日的校方时段保守设限，恢复前需重新核对。
SCHEDULED_CUTOFF = daytime(23, 30)


def now():
    return datetime.now(ZONE)


def log(message):
    print(f'[{now().isoformat(timespec="seconds")}] {message}', flush=True)


def read_json(path, default=None):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {} if default is None else default


def write_json(path, value):
    temporary = path.with_suffix(path.suffix + '.tmp')
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
    os.replace(temporary, path)
    path.chmod(0o600)


def load_environment():
    path = ROOT / '.env'
    if path.exists():
        for line in path.read_text(encoding='utf-8').splitlines():
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            key, separator, value = line.partition('=')
            if not separator or not key.startswith('CHECKIN_') or not key.replace('_', '').isalnum():
                raise ValueError('.env 中存在不支持的配置行')
            os.environ.setdefault(key, value.strip().strip('\"\''))


def true(value):
    return value is True or str(value).lower() in {'1', 'true'}


def window(current):
    return (datetime.combine(current.date(), daytime(20, 13), ZONE),
            datetime.combine(current.date(), daytime(20, 23), ZONE))


def make_plan(current, previous, choose=secrets.randbelow):
    date = current.date().isoformat()
    start, end = window(current)
    if previous.get('date') == date and previous.get('phase') in NO_RESUBMIT:
        return previous
    if os.environ.get('CHECKIN_MANUAL_AT'):
        # 位置确认时效短，仍遵守计划起点和全部提交保护。
        return {'date': date, 'planned_at': max(start, current).isoformat(), 'phase': 'planned'}
    if previous.get('date') == date and previous.get('planned_at'):
        selected = datetime.fromisoformat(previous['planned_at'])
        if start <= selected <= max(end, current):
            return previous
    earliest = max(start, current.replace(microsecond=0) + timedelta(seconds=bool(current.microsecond)))
    # 20:23 仅是随机等待的终点；延迟启动不再因超过它而放弃。
    selected = (earliest if earliest >= end else
                earliest + timedelta(seconds=choose(int((end - earliest).total_seconds()) + 1)))
    return {'date': date, 'planned_at': selected.isoformat(), 'phase': 'planned'}


def business_cookies(session):
    """只交接智慧学工自身的 Cookie，保留路径、有效期和安全属性。"""
    return [c for c in session.cookies
            if c.domain.lstrip('.') == 'zhxg.csu.edu.cn' and not c.is_expired()]


def get_auth(force=False):
    config = load_config()
    session = requests.Session()
    for cookie in read_json(COOKIES, []):
        if cookie.get('domain', '').lstrip('.') in {'ca.csu.edu.cn', 'zhxg.csu.edu.cn'}:
            expires = cookie.get('expires')
            session.cookies.set(cookie['name'], cookie['value'], domain=cookie['domain'],
                                path=cookie.get('path', '/'), secure=cookie.get('secure', True),
                                expires=None if expires == -1 else expires)
    if not force and config.get('token') and config.get('casual') and not _token_expired(config['token']):
        return config['token'], config['casual'], business_cookies(session)
    credentials = read_json(CREDENTIALS)
    if not credentials.get('username') or not credentials.get('password'):
        raise LoginError('缺少本地登录配置，请重新配置学校认证。')
    log('登录态已失效，使用本机保存的已验证浏览器记录重新登录。')
    token, casual, _, student = cas_login(credentials['username'], credentials['password'], session=session)
    if student != credentials['username']:
        raise LoginError('登录账号与本地配置不一致，已停止。')
    write_json(ROOT / 'checkin_config.json', {'token': token, 'casual': casual})
    write_json(COOKIES, [{'name': c.name, 'value': c.value, 'domain': c.domain, 'path': c.path,
                          'secure': c.secure, 'expires': c.expires}
                        for c in session.cookies if c.domain.lstrip('.') in {'ca.csu.edu.cn', 'zhxg.csu.edu.cn'}])
    return token, casual, business_cookies(session)


def error_message(exc):
    if isinstance(exc, requests.RequestException):
        return '网络请求失败，请检查学校服务和网络。'
    if isinstance(exc, LoginError):
        return '身份验证失败，请人工核查。'
    return '执行异常，已停止。请人工核查当日状态。'


def dot_closed(current):
    if 'DOT_PLANNED_BJT' not in os.environ and os.environ.get('CHECKIN_DISPATCH_MODE') != 'dot':
        return False
    try:
        return current < validate(os.environ, current)
    except ValueError:
        return True


def scheduled_limit(day):
    if day is None:
        return None
    current = now()
    if dot_closed(current):
        return {'phase': 'window_closed', 'message': '云端计划复核未通过，已停止。'}
    if current.date().isoformat() != day:
        return {'phase': 'window_closed', 'message': '查询期间已跨日，停止本次任务。'}
    if current.time() >= SCHEDULED_CUTOFF:
        return {'phase': 'outside_period', 'message': '已到本地定时提交截止时间，仅查询，不提交。'}
    return None


def submit_summary(http, result, issue=None, *, action='提交'):
    """公开日志只使用短数字状态码和固定分类，不回显服务器原文。"""
    status = http if type(http) is int and 100 <= http <= 599 else '未知'
    prefix = f'{action} HTTP={status}，'
    if issue:
        return prefix + issue
    if not isinstance(result, dict):
        return prefix + '响应结构异常'
    code = result.get('code')
    numeric = str(code) if type(code) in (str, int) else ''
    if not (numeric.isascii() and numeric.lstrip('-').isdigit()
            and numeric.count('-') <= 1 and len(numeric) <= 6):
        numeric = '缺失' if code is None else '非标准'
    text = ' '.join(result[k] for k in ('message', 'msg', 'errorMsg') if isinstance(result.get(k), str))
    categories = [('请刷新页面后重新打卡', '校方要求刷新页面后重新打卡'),
                  ('请在微信小程序中打卡', '校方要求使用微信小程序'),
                  ('企业微信', '企业微信相关'), ('小程序', '小程序相关'),
                  ('凭证', '凭证相关'), ('票据', '票据相关'), ('过期', '有效期相关'),
                  ('已打卡', '已打卡提示'), ('重复', '重复提示'), ('登录', '登录相关'),
                  ('权限', '权限相关'), ('时段', '时段相关'), ('班次', '班次相关'),
                  ('位置', '位置相关'), ('地址', '地址相关'), ('范围', '范围相关'),
                  ('定位', '定位相关'), ('参数', '参数相关')]
    hint = next((label for word, label in categories if word in text), '无可分类提示')
    return prefix + f'业务码={numeric}，{hint}'


def manual_location(data, received_ms, current_ms):
    stamp = os.environ.get('CHECKIN_MANUAL_AT')
    if not stamp:
        return {}
    reported = datetime.fromisoformat(stamp)
    if reported.tzinfo is None:
        raise ValueError('位置确认时间缺少时区')
    reported_ms = int(reported.timestamp() * 1000)
    if not 0 <= current_ms - reported_ms < 240000:
        raise ValueError('本人位置确认已过期')
    server_ms = int(data.get('fwqsj') or received_ms)
    if abs(server_ms - received_ms) > 60000:
        raise ValueError('学校时间与运行环境差异过大')
    return {'manual_at_ms': reported_ms + (server_ms - received_ms)}


def cookie_status(client):
    sent = getattr(client, 'sent_cookie', None)
    return '有' if sent is True else '无' if sent is False else '未知'


def run_once(submit=False, *, scheduled_day=None):
    load_environment()
    dklb = os.environ.get('CHECKIN_DKLB') or 'PA'
    lng, lat = float(os.environ['CHECKIN_LNG']), float(os.environ['CHECKIN_LAT'])
    if not (-180 <= lng <= 180 and -90 <= lat <= 90):
        raise ValueError('经纬度超出合法范围')
    lng, lat = to_gcj02(lng, lat, os.environ.get('CHECKIN_COORD', 'gcj02'))
    if submit and dot_closed(now()):
        return {'phase': 'window_closed', 'message': '登录前计划复核未通过，已停止。'}
    client = CheckinClient(*get_auth())
    info = client.query_dkbc(dklb)
    # 学校页面对 331 展示业务提示，不能据此认定登录过期。
    if isinstance(info, dict) and str(info.get('code')) in {'401', '403'}:
        if submit and dot_closed(now()):
            return {'phase': 'window_closed', 'message': '重新登录前计划复核未通过，已停止。'}
        client = CheckinClient(*get_auth(force=True))
        info = client.query_dkbc(dklb)
    if not isinstance(info, dict) or str(info.get('code')) != '200' or not isinstance(info.get('data'), dict):
        log(submit_summary(getattr(client, 'last_http_status', None), info, action='班次查询'))
        raise RuntimeError('班次查询失败，未提交。')
    data = info['data']
    received_ms = time.time_ns() // 1000000
    log('已取得班次查询结果。请求 Cookie=' + cookie_status(client))
    limit = scheduled_limit(scheduled_day)
    if limit and limit['phase'] == 'window_closed':
        return limit
    if true(data.get('sfydk')):
        return {'phase': 'already_checked', 'message': '学校显示已打卡，跳过重复提交。'}
    if limit:
        return limit
    if str(data.get('sfydk')).lower() not in {'0', 'false'}:
        raise RuntimeError('学校未明确返回未打卡状态，停止提交。')
    if not true(data.get('kdk')):
        return {'phase': 'outside_period', 'message': '学校当前不允许打卡，未提交。'}
    if not data.get('dkbc'):
        raise RuntimeError('学校未返回有效打卡班次，未提交。')
    # 在随机等待结束后查询，班次和凭据来自同一份响应，使用同一会话。
    nonce = data.get('dkNonce')
    if nonce is not None and not isinstance(nonce, str):
        raise RuntimeError('打卡凭据格式异常，未提交。')
    log('已取得本次打卡凭据。' if nonce else '班次查询未返回打卡凭据。')
    # 学校 H5 仅对 lx=2 的留校考勤调用范围接口；普通 PA 仍上报实际位置。
    # 未识别类型继续校验，避免把接口字段变化当成无需校验。
    check_scope = dklb != 'PA' or str(data.get('lx')) not in {'0', '1', '3'}
    if check_scope:
        checked = client.check_range(lng, lat, dklb)
        if str(checked.get('code')) != '200' or not isinstance(checked.get('data'), dict):
            raise RuntimeError('位置校验失败，未提交。')
        if not true(checked['data'].get('canDk')):
            return {'phase': 'out_of_range', 'message': '配置坐标未通过学校范围校验，未提交。'}
    else:
        log('普通平安打卡使用配置位置，不调用留校范围接口。')
    if not submit:
        return {'phase': 'dry_run', 'message': '查询及所需校验通过；检查模式未提交。'}
    # 必须在请求发出前落盘；只有到达此处，中断后才存在重复上报风险。
    limit = scheduled_limit(scheduled_day)
    if limit:
        return limit
    day = scheduled_day or now().date().isoformat()
    try:
        extra = manual_location(data, received_ms, time.time_ns() // 1000000)
    except (ValueError, OverflowError, TypeError):
        log('位置确认已过期、时间格式错误或校时异常，未提交。请本人核实。')
        return {'phase': 'failed', 'message': '位置确认时间校验失败，未提交。'}
    if extra and not nonce:
        return {'phase': 'failed', 'message': '未取得本次打卡票据，停止手动确认提交。'}
    log('位置来源：本人确认，精度未知。' if extra else '位置来源：配置，无实时定位。')
    write_json(STATE, {'date': day, 'phase': 'submitting'})
    if scheduled_day and dot_closed(now()):
        return {'phase': 'window_closed', 'message': '提交前计划复核未通过，未发出请求。'}
    result, issue = None, None
    started = time.monotonic()
    try:
        result = client.submit(lng, lat, data['dkbc'], dkdz=os.environ.get('CHECKIN_DKDZ', ''),
                               dk_nonce=nonce, **extra)
    except requests.Timeout:
        issue = '请求超时'
    except requests.RequestException:
        issue = '网络请求异常'
    except ValueError:
        issue = '响应无法解析'
    accepted = isinstance(result, dict) and str(result.get('code')) == '200'
    log(f'提交耗时 {round((time.monotonic()-started)*1000)} 毫秒，请求 Cookie=' + cookie_status(client))
    if not accepted:
        log(submit_summary(getattr(client, 'last_http_status', None), result, issue))
    # 提交只执行一次；后续请求仅用于确认学校确实记录为已打卡。
    seen_unchecked = False
    for attempt in range(3):
        label = f'第 {attempt+1} 次只读复查'
        if day and now().date().isoformat() != day:
            break
        try:
            confirmation = client.query_dkbc(dklb)
            if day and now().date().isoformat() != day:
                break
            if isinstance(confirmation, dict) and str(confirmation.get('code')) == '200':
                details = confirmation.get('data')
                if isinstance(details, dict):
                    if true(details.get('sfydk')):
                        log(label + '：已打卡')
                        return {'phase': 'submitted' if accepted else 'already_checked',
                                'message': '只读复查确认学校已记录今日打卡。'}
                    if str(details.get('sfydk')).lower() in {'0','false'}:
                        seen_unchecked = True
                        log(label + '：未打卡')
                    else:
                        log(label + '：状态不明')
                else:
                    log(label + '：响应缺少数据')
            else:
                log(submit_summary(client.last_http_status, confirmation, action=label))
        except (requests.RequestException, ValueError):
            log(label + '：请求或解析失败')
        if attempt < 2:
            time.sleep(1)
    reason = '复查时学校仍显示未打卡' if seen_unchecked else '未能取得当日有效复查结果'
    return {'phase': 'submitted_unconfirmed', 'message': reason + '，请人工核实，不自动重发。'}


@contextmanager
def exclusive():
    with open(ROOT / '.local-state.lock', 'a', encoding='utf-8') as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('另一个本地打卡任务正在运行。')
        yield


def scheduled():
    with exclusive():
        current = now()
        if 'DOT_PLANNED_BJT' in os.environ or os.environ.get('CHECKIN_DISPATCH_MODE') == 'dot':
            try:
                validate(os.environ, current)
            except ValueError as error:
                log(str(error))
                return 1
        previous = read_json(STATE)
        if previous.get('date') == current.date().isoformat() and previous.get('phase') in NO_RESUBMIT:
            log('今日已有提交记录或结果待确认，不再重复提交。')
            return 0 if previous['phase'] in SUCCESS else 1
        if os.environ.get('GITHUB_EVENT_NAME') == 'schedule' and current < window(current)[0]:
            write_json(STATE, {'date': current.date().isoformat(), 'phase': 'window_closed',
                              'message': '定时任务在当晚计划时段之前到达，可能已延迟跨日；不等待到下一晚，也未提交。'})
            log('定时任务到达时间不在当晚执行时段，停止等待，未提交。')
            return 1
        state = make_plan(current, previous)
        write_json(STATE, state)
        target = datetime.fromisoformat(state['planned_at'])
        state['phase'] = 'waiting'
        write_json(STATE, state)
        log('今日随机执行时间：' + target.isoformat(timespec='seconds'))
        while now() < target:
            time.sleep(min(30, max(0, (target - now()).total_seconds())))
        if now().date().isoformat() != state['date']:
            state.update(phase='window_closed', message='任务等待期间已跨日，不提交上一日的打卡。')
        else:
            state['phase'] = 'checking'
            write_json(STATE, state)
            try:
                state.update(run_once(submit=True, scheduled_day=state['date']))
            except (LoginError, requests.RequestException, ValueError, KeyError, RuntimeError) as exc:
                in_flight = read_json(STATE).get('phase') == 'submitting'
                state.update(phase='submitted_unconfirmed' if in_flight else 'failed',
                             message=error_message(exc))
        state['finished_at'] = now().isoformat()
        write_json(STATE, state)
        log(state.get('message', state['phase']))
        return 0 if state['phase'] in SUCCESS else 1


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description='本机平安打卡：默认只查询，不提交')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--scheduled', action='store_true', help='等待今日随机时间，执行一次真实打卡')
    mode.add_argument('--plan', action='store_true', help='仅生成/查看今日随机计划，不访问接口')
    mode.add_argument('--status', action='store_true', help='查看最近运行状态')
    mode.add_argument('--submit', action='store_true', help='立即尝试真实打卡，仍检查学校时段和范围')
    mode.add_argument('--dry-run', action='store_true', help='只查询和校验，不提交（默认）')
    args = parser.parse_args()
    try:
        if args.status:
            print(json.dumps(read_json(STATE), ensure_ascii=False, indent=2))
            return 0
        if args.plan:
            with exclusive():
                state = make_plan(now(), read_json(STATE))
                write_json(STATE, state)
                print(json.dumps(state, ensure_ascii=False, indent=2))
            return 0
        if args.scheduled:
            return scheduled()
        if args.submit:
            with exclusive():
                previous = read_json(STATE)
                if previous.get('date') == now().date().isoformat() and previous.get('phase') in NO_RESUBMIT:
                    log('本地记录显示今日已经完成或待确认，不重复提交。')
                    return 0 if previous['phase'] in SUCCESS else 1
                result = run_once(submit=True)
                write_json(STATE, dict(previous if previous.get('date') == now().date().isoformat() else {},
                                       date=now().date().isoformat(), finished_at=now().isoformat(), **result))
        else:
            result = run_once()
        log(result['message'])
        return 0
    except (LoginError, requests.RequestException, ValueError, KeyError, RuntimeError) as exc:
        # 不输出请求 URL、响应体或凭据。
        log(error_message(exc))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
