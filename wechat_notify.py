"""企业微信群机器人推送模块。

通过环境变量 WECHAT_WEBHOOK_KEY 读取群机器人 Key，将签到结果推送到企业微信群。
未配置该环境变量时，send_markdown 会直接返回 False，不影响签到主流程。
"""

from __future__ import annotations

import logging
import os
import re

import requests

logger = logging.getLogger(__name__)

WEBHOOK_BASE = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send"

# 企业微信 markdown 消息 content 上限为 4096 字节，预留尾注余量
MAX_CONTENT_BYTES = 4000
TRUNCATE_SUFFIX = "\n> <font color=\"comment\">（内容超长已截断）</font>"

_KEY_SANITIZE_RE = re.compile(r"([?&]key=)[^&\s'\"]+")


def get_webhook_key() -> str:
    """从环境变量读取企业微信群机器人 Webhook Key。"""
    return os.environ.get("WECHAT_WEBHOOK_KEY", "").strip()


def send_markdown(content: str, key: str | None = None) -> bool:
    """发送 Markdown 消息到企业微信群机器人。

    Args:
        content: 企业微信支持的 Markdown 文本。
        key: 可选的 Webhook Key；未传入时自动读取环境变量 WECHAT_WEBHOOK_KEY。

    Returns:
        是否推送成功。未配置 Key 或请求失败时返回 False。
    """
    webhook_key = (key or "").strip() or get_webhook_key()
    if not webhook_key:
        logger.info("未配置 WECHAT_WEBHOOK_KEY，跳过企业微信推送")
        return False

    encoded = content.encode("utf-8")
    if len(encoded) > MAX_CONTENT_BYTES:
        truncated = encoded[:MAX_CONTENT_BYTES].decode("utf-8", "ignore")
        content = f"{truncated}{TRUNCATE_SUFFIX}"
        logger.warning("企业微信推送内容超过长度限制，已安全截断")

    payload = {"msgtype": "markdown", "markdown": {"content": content}}

    try:
        resp = requests.post(
            WEBHOOK_BASE,
            params={"key": webhook_key},
            json=payload,
            timeout=10,
        )
        resp.raise_for_status()
        data = resp.json()
        errcode = data.get("errcode", 0)
        if errcode != 0:
            logger.error(f"企业微信推送失败：errcode={errcode}, errmsg={data.get('errmsg')}")
            return False
        logger.info("企业微信推送成功")
        return True
    except Exception as err:
        safe_err = _KEY_SANITIZE_RE.sub(r"\1***", str(err))
        logger.error(f"企业微信推送异常：{safe_err}")
        return False
