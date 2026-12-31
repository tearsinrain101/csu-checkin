# CSU 平安打卡

基于 [IAMNAVY/fuck-csu-checkin](https://github.com/IAMNAVY/fuck-csu-checkin) 的 Python 3.12 项目。云端日程负责发起 GitHub Actions 工作流，个人电脑无需开机。正式运行结束后通过 QQ 邮箱发送当天结果。

## 运行与暂停

- 正式入口为 Actions → 平安打卡 → Run workflow。使用本仓库所有者账号和 main 分支。代码推送不会触发打卡，仓库没有内置定时器。
- 默认 `mode=verify` 仅查询。选择 `mode=dot` 并填写当天的 `planned_bjt`（北京时间 `YYYY-MM-DD 20:13`）才会尝试真实提交。独立的 RB-03 计时工作流不打卡。
- 每晚由外部云端日程发起一次。受理时段为 20:03 至 22:43 前，正常在 20:13–20:23 内随机执行，晚于 20:23 到达则直接检查。工作流第一步同时记录实际启动时间。不要重复点击或重跑。
- 日常无人值守分派只填 `mode=dot` 和当天的 `planned_bjt`，省略或留空 `manual_at`。程序直接使用已有配置位置，标明来源为固定配置（`configured`）、精度未知，在发送打卡请求前将当前时间写入 `dwsj`（Unix 毫秒时间戳）。该时间仅表示提交时刻，程序没有重新定位或向本人确认。校方是否接受这一组合尚未验证。程序无法检测本人是否离开该地点，位置变化请提前停用分派并使用校方入口。
- `manual_at` 仅供本人刚确认配置位置仍符合实际情况时自愿使用，填写真实确认时间（北京时间格式 `YYYY-MM-DDTHH:MM:SS+08:00`）。不要用计划、唤醒或执行时刻代填。
- 提供确认时间时，20:13 起不再额外随机等待。提交前确认须未满 4 分钟，校时异常、确认过期或缺少本次票据均停止提交。按手动来源和未知精度上报，没有手机实时定位或微信授权。该字段不属于密钥，勿在其中填写位置、账号等信息。
- 暂停请停用外部日程，或在 Actions 中禁用本工作流。已开始的运行需单独取消。旧版变量 `CHECKIN_ENABLED` 不控制此入口。
- 学校显示已打卡则跳过。提交后再次查询，只有 `submitted` 或 `already_checked` 表示已经确认。若结果为 `submitted_unconfirmed`，先在学校页面核对。缓存仅保留当日最小结果，无法保证跨机器绝对去重。
- 本版本限定源仓库与所有者。Fork 不会自动运行，也不会复制认证信息。

## 位置数据的使用

- 只查询模式与正式模式共用 GitHub Secret，运行环境能读取其中的配置。只查询时无需提供坐标，班次查询不发送经纬度或地址。
- 仅普通平安打卡（PA，班次类型 0、1、3）正式提交时向学校发送配置坐标和可选地址。程序不获取设备实时位置，不向地图服务查询地址，也不单独请求校方范围校验。
- 其他班次或类型不明时，程序停止自动提交，请使用学校入口。学校服务器仍可自行核验提交内容。

## 学校认证与实际位置

在仓库 Settings → Secrets and variables → Actions 中配置仓库 Secret `CHECKIN_AUTH_JSON`。

将下面 JSON 修改后，整体粘贴到 `CHECKIN_AUTH_JSON` 的值中。示例账号、密码和坐标均为占位内容；`110.0, 30.0` 是虚构坐标，必须替换为自己的实际位置。

```json
{
  "credentials": {
    "username": "your-student-id",
    "password": "your-school-password"
  },
  "cookies": [],
  "business": {},
  "settings": {
    "lng": 110.0,
    "lat": 30.0,
    "coord": "gcj02",
    "dklb": "PA"
  }
}
```

- `credentials`：自己的统一认证学号和密码。
- `settings`：`lng` 是经度，`lat` 是纬度；`coord` 与坐标来源一致，支持 `gcj02`（高德）、`wgs84`、`bd09`（百度）；`dklb: PA` 表示平安打卡。位置变化时需更新，云端不会读取手机实时 GPS。
- `business`：可先保持 `{}`，脚本会尝试正常登录获取业务凭据；已有自己的有效配置时，可填 `{"token": "自己的业务token", "casual": "与其配套的casual"}`。凭据失效会尝试重新登录，并不代表到期后永久无法使用。
- `cookies`：无可用记录时可先用 `[]`。如果学校要求二次认证，需本人先在学校官方页面完成认证，再更新自己的登录记录；只有账号密码不保证每次都能通过二次认证。

已有本机认证文件时，对应关系为：`.local-credentials.json` → `credentials`，`.cas-session.json` → `cookies`，`checkin_config.json` → `business`；实际位置填入 `settings`。这些文件包含敏感信息，只能存入自己的 Secret，不应上传仓库。

Cookie 使用对象数组，每项保留 `name`、`value`、`domain`、`path`。只加载 `ca.csu.edu.cn` 和 `zhxg.csu.edu.cn` 的记录；同名 Cookie 也要保留各自域名和路径，不能合并。认证摘要或显示“已配置”的核对报告不能替代这些真实配置。

## 每日邮件

仓库 Secrets 中的 `MAIL_SMTP_USERNAME` 是收发邮件的 QQ 邮箱地址，`MAIL_SMTP_PASSWORD` 是该邮箱的 SMTP 授权码。邮件任务仅使用这两项配置，通过 QQ SMTP 加密连接发给本人。

正式打卡任务结束后，无论成功、失败或结果待确认，都尝试发送一封结果邮件。按北京时间日期记录服务器接受标记，当天结果变化也不追加通知。只查询、独立计时和重跑不发信。邮件失败不会重新提交打卡。

若云端日程没有触发工作流、邮件任务无法执行或 SMTP 不可用，可能没有邮件。缓存被清除时可能失去当日去重记录。请以学校页面记录为准。

## 本地检查

使用 Python 3.12 安装依赖并运行离线测试：

```sh
python -m pip install -r requirements.txt
python -m unittest discover -v
```

已有自己的本机认证和位置配置后，可只查询验证：

```sh
python local_runner.py --dry-run
```

云端认证文件仅在临时 runner 中使用，执行结束时清理，不上传为产物。不要把账号密码、Cookie、token、SMTP 授权码或真实位置提交进源码、Issue 或公开日志。
