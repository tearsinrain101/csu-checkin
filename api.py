"""中南大学智慧学工接口客户端。"""

import json
from time import time_ns

import requests
import urllib3

from crypto_utils import des_encrypt
from geocoding import MOBILE_UA

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

BASE_URL = "https://zhxg.csu.edu.cn/znzhxgpt"
QXJ_URL = BASE_URL + "/qxj"
DKLB_DEFAULT = "PA"


def _decode(resp):
    """正确解码响应：优先 UTF-8，出现乱码则回退 GBK。"""
    raw = resp.content
    for encoding in ("utf-8", "gbk"):
        try:
            text = raw.decode(encoding)
            if "�" not in text:
                return json.loads(text)
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
    return json.loads(raw.decode("utf-8", errors="replace"))


class CheckinClient:
    def __init__(self, token, casual, cookies=()):
        self.token = token
        self.casual = casual
        self.session = requests.Session()
        for cookie in cookies:
            self.session.cookies.set_cookie(cookie)
        self.session.verify = True
        self.session.headers.update({
            "Authorization": token,
            "token": token,
            "AppCode": "znzhxgpt",
            "Content-Type": "application/json;charset=UTF-8",
            "Origin": "https://zhxg.csu.edu.cn",
            "Referer": "https://zhxg.csu.edu.cn/znzhxgpt_h5/",
            "User-Agent": MOBILE_UA,
            "Accept": "*/*",
            "deviceType": "4",
        })

    def _post_des(self, url, payload):
        self.last_http_status = None
        self.sent_cookie = None
        response = self.session.post(url, data=des_encrypt(payload, self.casual), timeout=20,
                                     allow_redirects=False)
        self.sent_cookie = bool(response.request.headers.get("Cookie"))
        self.last_http_status = response.status_code
        return _decode(response)

    def query_dkbc(self, dklb=DKLB_DEFAULT):
        """查询打卡班次，返回接口 data 字段。"""
        return self._post_des(QXJ_URL + "/qxj-padkglxx/queryKqDkbc", {"paramsData": {"dklb": dklb}})

    def check_range(self, lng, lat, dklb=DKLB_DEFAULT):
        """校验坐标是否在打卡范围内。"""
        return self._post_des(QXJ_URL + "/qxj-padkglxx/jcqqwzsjsfndk", {"paramsData": {"jd": lng, "wd": lat, "dklb": dklb}})

    def submit(self, lng, lat, dkbc, dkdz="", *, dk_nonce=None, manual_at_ms=None):
        """只传递本次班次查询返回的打卡凭据，不在客户端生成或持久化。"""
        payload = {"jd": lng, "wd": lat, "dkbc": dkbc, "dkdz": dkdz}
        if dk_nonce:
            payload["dkNonce"] = dk_nonce
        if manual_at_ms is not None:
            # 本人报告的位置，精度未知。绝不标记为设备定位。
            payload.update(dwly="manual", accuracy=-1, dwsj=manual_at_ms)
        else:
            # 固定配置使用本次提交时刻，未进行设备定位。
            payload.update(dwly="configured", accuracy=-1, dwsj=time_ns() // 1_000_000)
        return self._post_des(QXJ_URL + "/qxj-padkglxx/xspadk", payload)
