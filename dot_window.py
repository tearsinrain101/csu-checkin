"""校验北京时间和运行元数据。不查询外部运行历史。"""
from datetime import datetime, timedelta, timezone
import os

BJT = timezone(timedelta(hours=8))
REPO = 'tearsinrain101/csu-checkin'
OWNER = REPO.split('/')[0]


def check_dispatch(env, current):
    if (env.get('GITHUB_EVENT_NAME') != 'workflow_dispatch'
            or env.get('GITHUB_REF') != 'refs/heads/main'
            or env.get('GITHUB_REPOSITORY') != REPO
            or env.get('GITHUB_ACTOR') != OWNER
            or env.get('GITHUB_TRIGGERING_ACTOR') != OWNER
            or env.get('GITHUB_RUN_ATTEMPT') != '1'):
        raise ValueError('仓库、账号、分支或触发方式不符，停止运行。')
    if current.utcoffset() is None or env.get('CHECKIN_DAY') != current.astimezone(BJT).date().isoformat():
        raise ValueError('执行日期不符，停止运行。')


def validate(env, current):
    check_dispatch(env, current)
    local = current.astimezone(BJT)
    target = local.replace(hour=20, minute=13, second=0, microsecond=0)
    if (env.get('DOT_PLANNED_BJT') != target.strftime('%Y-%m-%d %H:%M')
            or env.get('CHECKIN_DAY') != target.date().isoformat()):
        raise ValueError('计划时间缺失、格式错误或与当天不符。')
    if not target - timedelta(minutes=10) <= local < target + timedelta(minutes=150):
        raise ValueError('超出单次唤醒接收时段，停止自动执行。')
    return target


if __name__ == '__main__':
    try:
        validate(os.environ, datetime.now(BJT))
    except ValueError as error:
        raise SystemExit(str(error)) from None
