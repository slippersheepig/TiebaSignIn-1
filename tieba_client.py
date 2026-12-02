from __future__ import annotations

import hashlib
import logging
import random
import re
import time
from typing import Any
from urllib.parse import urlencode

import requests

logger = logging.getLogger(__name__)

SIGN_KEY = "tiebaclient!!!"
PC_SIGN_KEY = "36770b1f34c9bbbf2e7d1a99d2b82fa9e"

TBS_URL = "https://tieba.baidu.com/dc/common/tbs"
LIKE_URL = "https://c.tieba.baidu.com/c/f/forum/like"
SIGN_URL = "https://c.tieba.baidu.com/c/c/forum/sign"
MODERN_SIGN_URL = "https://tiebac.baidu.com/c/c/forum/sign"
WEB_MOINDEX_URL = "https://tieba.baidu.com/mo/q/newmoindex"
PC_FORUM_CARD_URL = "https://tieba.baidu.com/c/f/pc/forumCard"

MODERN_CLIENT_VERSION = "22.6.5.1"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
}

BASE_SIGN_DATA = {
    "_client_type": "2",
    "_client_version": "9.7.8.0",
    "_phone_imei": "000000000000000",
    "model": "MI+5",
    "net_type": "1",
}

_QUERY_SANITIZE_RE = re.compile(r"\?[^\s'\"]+")


def _sanitize_error(err: Exception) -> str:
    """脱敏异常文本中的 URL 查询参数，避免泄露 fid 或鉴权参数。"""
    return _QUERY_SANITIZE_RE.sub("?***", str(err))


def _parse_positive_int(value: Any) -> int | None:
    """将接口返回值安全解析为正整数，失败时返回 None。"""
    if not value:
        return None
    try:
        parsed = int(value)
        return parsed if parsed > 0 else None
    except (TypeError, ValueError):
        return None


class TiebaClient:
    """百度贴吧签到客户端。"""

    def __init__(self, bduss: str, stoken: str | None = None) -> None:
        bduss = (bduss or "").strip()
        if not bduss:
            raise ValueError("BDUSS 不能为空")
        self.bduss = bduss
        self.stoken = (stoken or "").strip() or None
        self._session: requests.Session | None = None
        self._web_forum_map: dict[str, str] | None = None

    def __enter__(self) -> TiebaClient:
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()

    def close(self) -> None:
        """关闭底层 HTTP 会话。"""
        if self._session is not None:
            self._session.close()
            self._session = None

    @property
    def session(self) -> requests.Session:
        """惰性初始化并复用携带认证 Cookie 的 Session。"""
        if self._session is None:
            self._session = requests.Session()
            self._session.headers.update(HEADERS)
            cookies = {"BDUSS": self.bduss}
            if self.stoken:
                cookies["STOKEN"] = self.stoken
            requests.utils.add_dict_to_cookiejar(self._session.cookies, cookies)
        return self._session

    @staticmethod
    def signature(data: dict[str, str], sign_key: str = SIGN_KEY) -> str:
        """按贴吧客户端协议计算请求参数 MD5 签名。"""
        payload = "".join(f"{k}={data[k]}" for k in sorted(data))
        return hashlib.md5((payload + sign_key).encode("utf-8")).hexdigest().upper()

    def _request(
        self,
        url: str,
        method: str = "get",
        data: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
        retry: int = 3,
    ) -> dict[str, Any] | None:
        """发送带指数退避重试的 HTTP 请求并解析 JSON 响应。"""
        for attempt in range(retry):
            try:
                resp = self.session.request(
                    method.upper(),
                    url,
                    data=data,
                    headers=headers,
                    timeout=10,
                )
                resp.raise_for_status()
                if not resp.text.strip():
                    raise ValueError("响应内容为空")
                parsed = resp.json()
                if not isinstance(parsed, dict):
                    raise ValueError("响应格式非 JSON 对象")
                return parsed
            except Exception as err:
                safe_err = _sanitize_error(err)
                if attempt == retry - 1:
                    logger.error(f"请求失败（已重试 {retry} 次）：{safe_err}")
                    return None
                wait = 1.5 * (2**attempt) + random.uniform(0, 1)
                logger.warning(f"请求异常，{wait:.1f}s 后重试 ({attempt + 1}/{retry})：{safe_err}")
                time.sleep(wait)
        return None

    def _get_web_forum_map(self) -> dict[str, str]:
        """获取并缓存网页端关注贴吧列表的 fid -> 当前吧名映射。"""
        if self._web_forum_map is not None:
            return self._web_forum_map

        mapping: dict[str, str] = {}
        result = self._request(WEB_MOINDEX_URL)
        if result is not None:
            like_forum = (result.get("data") or {}).get("like_forum") or []
            if isinstance(like_forum, list):
                for item in like_forum:
                    if not isinstance(item, dict):
                        continue
                    forum_id = str(item.get("forum_id") or item.get("id") or "").strip()
                    forum_name = item.get("forum_name") or item.get("name") or ""
                    if forum_id and isinstance(forum_name, str) and forum_name.strip():
                        mapping[forum_id] = forum_name.strip()

        self._web_forum_map = mapping
        return mapping

    def get_current_forum_name(self, fid: str) -> str | None:
        """根据 fid 查询贴吧最新名称，用于处理贴吧改名导致的 340006 错误。

        移动客户端 /c/f/forum/like 可能返回改名前的缓存名称，
        优先查询缓存的网页端关注列表，未命中时再回退至 PC forumCard 接口。
        """
        target_fid = str(fid or "").strip()
        if not target_fid:
            return None

        web_map = self._get_web_forum_map()
        if target_fid in web_map:
            return web_map[target_fid]

        query = {
            "forum_id": target_fid,
            "subapp_type": "pc",
            "_client_type": "20",
        }
        query["sign"] = self.signature(query, PC_SIGN_KEY)
        result = self._request(f"{PC_FORUM_CARD_URL}?{urlencode(query)}")
        forum = ((result or {}).get("data") or {}).get("forum") or {}
        current_name = forum.get("name")
        if isinstance(current_name, str) and current_name.strip():
            name = current_name.strip()
            web_map[target_fid] = name
            return name

        return None

    def get_tbs(self) -> str | None:
        """获取签到所需的 CSRF 令牌 tbs。"""
        result = self._request(TBS_URL)
        if result is None:
            return None
        tbs = str(result.get("tbs") or "").strip()
        return tbs or None

    def get_favorites(self) -> list[dict[str, Any]]:
        """分页获取当前账号关注的全部贴吧列表。"""
        forums: list[dict[str, Any]] = []
        page_no = 1

        while True:
            data = {
                **BASE_SIGN_DATA,
                "BDUSS": self.bduss,
                "_client_id": "wappc_1534235498291_488",
                "from": "1008621y",
                "page_no": str(page_no),
                "page_size": "200",
                "timestamp": str(int(time.time())),
                "vcode_tag": "11",
            }
            data["sign"] = self.signature(data)

            result = self._request(LIKE_URL, "post", data)
            if result is None:
                if page_no == 1:
                    raise RuntimeError("获取关注贴吧列表失败，网络请求异常")
                logger.warning("翻页获取关注贴吧列表失败，提前结束翻页")
                break

            error_code = str(result.get("error_code") or "0")
            if error_code != "0":
                error_msg = result.get("error_msg") or "未知鉴权或接口错误"
                if page_no == 1:
                    raise RuntimeError(
                        f"获取关注贴吧列表失败（code={error_code}）：{error_msg}，请检查 BDUSS 是否有效"
                    )
                logger.warning(f"翻页返回错误（code={error_code}）：{error_msg}，停止翻页")
                break

            forum_list = result.get("forum_list")
            if isinstance(forum_list, dict):
                for forum_type in ("non-gconforum", "gconforum"):
                    items = forum_list.get(forum_type, [])
                    if isinstance(items, list):
                        forums.extend(items)
                    elif isinstance(items, dict):
                        forums.append(items)

            if str(result.get("has_more") or "0") != "1":
                break

            page_no += 1
            time.sleep(random.uniform(1.0, 2.0))

        logger.info(f"共获取到 {len(forums)} 个关注的贴吧")
        return forums

    @staticmethod
    def _parse_sign_response(result: dict[str, Any] | None, *, modern: bool = False) -> dict[str, Any]:
        """统一解析新旧客户端签到接口响应。"""
        client_label = "新版客户端" if modern else "客户端"
        if result is None:
            return {"status": "error", "rank": None, "message": f"{client_label}网络请求失败"}

        error_code = str(result.get("error_code") or "")
        error_msg = str(result.get("error_msg") or "").strip()

        if error_code == "0":
            user_info = result.get("user_info") or {}
            rank = _parse_positive_int(user_info.get("user_sign_rank"))
            bonus = user_info.get("sign_bonus_point")
            if modern and bonus is not None:
                msg = f"签到成功（新版客户端，经验+{bonus}）"
            elif modern:
                msg = "签到成功（新版客户端）"
            else:
                msg = "签到成功"
            return {"status": "success", "rank": rank, "message": msg}

        if error_code == "160002":
            return {"status": "exist", "rank": None, "message": error_msg or "今日已签到"}

        if error_code == "340006":
            return {"status": "shield", "rank": None, "message": "贴吧已被屏蔽"}

        detail = f"{error_msg} (code={error_code})" if error_msg else f"未知错误 (code={error_code})"
        return {"status": "error", "rank": None, "message": detail}

    def sign_forum(self, fid: str, name: str, tbs: str) -> dict[str, Any]:
        """使用经典移动客户端接口对单个贴吧执行签到。"""
        data = {
            **BASE_SIGN_DATA,
            "BDUSS": self.bduss,
            "fid": str(fid),
            "kw": name,
            "tbs": tbs,
            "timestamp": str(int(time.time())),
        }
        data["sign"] = self.signature(data)
        result = self._request(SIGN_URL, "post", data)
        return self._parse_sign_response(result, modern=False)

    def sign_forum_modern(self, fid: str, name: str, tbs: str) -> dict[str, Any]:
        """使用新版移动客户端接口重试签到。"""
        data = {
            "BDUSS": self.bduss,
            "fid": str(fid),
            "kw": name,
            "tbs": tbs,
            "from_widget": "1",
            "_client_type": "2",
            "_client_version": MODERN_CLIENT_VERSION,
            "_phone_imei": "000000000000000000",
            "model": "MI+5",
            "net_type": "1",
        }
        if self.stoken:
            data["stoken"] = self.stoken
        data["sign"] = self.signature(data)

        result = self._request(
            MODERN_SIGN_URL,
            "post",
            data,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json, text/plain, */*",
            },
        )
        return self._parse_sign_response(result, modern=True)
