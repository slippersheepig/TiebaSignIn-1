#!/usr/bin/env python3
"""百度贴吧自动签到入口脚本。

用法：
    python run.py                          # 读取环境变量 BDUSS，默认隐藏贴吧名称
    python run.py --bduss "your_bduss"     # 命令行传入 BDUSS
    python run.py --show-names             # 本地调试时显示具体贴吧名称
"""

from __future__ import annotations

import argparse
import logging
import os
import random
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import wechat_notify
from tieba_client import TiebaClient

BJ_TZ = timezone(timedelta(hours=8))
logging.Formatter.converter = staticmethod(
    lambda ts: datetime.fromtimestamp(ts, BJ_TZ).timetuple()
)
logging.basicConfig(
    level=logging.INFO,
    format="[%(levelname)s] %(asctime)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)

_PROTECTED_WORDS = {"签到", "贴吧", "客户端", "新版客户端", "今日", "成功", "失败", "屏蔽", "错误", "网络"}


@dataclass(frozen=True)
class RunConfig:
    """运行参数配置。"""

    bduss: str
    stoken: str
    show_names: bool


def _env_flag(name: str, default: bool = False) -> bool:
    val = os.environ.get(name, "").strip().lower()
    if not val:
        return default
    return val in {"1", "true", "yes", "on"}


def parse_args(argv: list[str] | None = None) -> RunConfig:
    """解析命令行参数与环境变量。"""
    parser = argparse.ArgumentParser(description="百度贴吧自动签到")
    parser.add_argument(
        "--bduss",
        default=None,
        help="贴吧 BDUSS Cookie 值（优先级高于环境变量 BDUSS）",
    )
    parser.add_argument(
        "--stoken",
        default=None,
        help="可选的贴吧 STOKEN Cookie 值（优先级高于环境变量 STOKEN）",
    )
    parser.add_argument(
        "--show-names",
        action="store_true",
        default=False,
        help="在日志中显示具体贴吧名称（默认隐藏以保护公开仓库隐私）",
    )
    args = parser.parse_args(argv)

    bduss = (args.bduss or os.environ.get("BDUSS", "")).strip()
    stoken = (args.stoken or os.environ.get("STOKEN", "")).strip()
    show_names = bool(args.show_names or _env_flag("SHOW_FORUM_NAMES", default=False))

    if not bduss:
        parser.error("请通过 --bduss 参数或 BDUSS 环境变量提供有效的 BDUSS")

    return RunConfig(bduss=bduss, stoken=stoken, show_names=show_names)


def _format_tag(
    idx: int,
    total: int,
    fname: str,
    *,
    prefix: str = "",
    show_names: bool = False,
) -> str:
    progress = f"{prefix}{idx + 1}/{total}"
    if show_names and fname:
        return f"【{fname}】({progress})"
    return f"[{progress}]"


def _sanitize_message(message: str, *secrets: str, show_names: bool = False) -> str:
    """在隐私模式下脱敏服务端错误消息中可能回显的吧名或 fid。"""
    if show_names or not message:
        return message

    sanitized = message
    for raw in secrets:
        token = (raw or "").strip()
        if not token or token in _PROTECTED_WORDS:
            continue
        if f"{token}吧" in sanitized:
            sanitized = sanitized.replace(f"{token}吧", "***")
        if len(token) >= 2 or not token.isascii():
            sanitized = sanitized.replace(token, "***")
    return sanitized


def sign_round(
    client: TiebaClient,
    forums: list[dict[str, Any]],
    tbs: str,
    stats: dict[str, int],
    *,
    delay_range: tuple[float, float],
    extra_rest: tuple[float, float],
    prefix: str = "",
    show_names: bool = False,
) -> list[dict[str, Any]]:
    """对贴吧列表执行一轮签到，返回签到失败需重试的贴吧列表。"""
    failed: list[dict[str, Any]] = []
    total = len(forums)

    for idx, forum in enumerate(forums):
        fid = str(forum.get("id") or "").strip()
        original_name = str(forum.get("name") or "").strip()
        fname = original_name
        tag = _format_tag(idx, total, fname, prefix=prefix, show_names=show_names)

        result = client.sign_forum(fid, fname, tbs)

        # 340006 常见于被屏蔽贴吧或已改名贴吧（客户端关注列表可能缓存旧名称）。
        # 先核对网页端当前名称：仅在确认贴吧改名后才用新名称及新版接口重试。
        if result["status"] == "shield":
            logger.info(f"{tag} 接口返回 340006，正在核对贴吧当前状态...")
            current_name = client.get_current_forum_name(fid)

            if not current_name or current_name == fname:
                result = {"status": "shield", "rank": None, "message": "贴吧已被屏蔽"}
            else:
                fname = current_name
                forum["name"] = current_name
                tag = _format_tag(idx, total, fname, prefix=prefix, show_names=show_names)
                if show_names:
                    logger.info(f"{tag} 贴吧已改名（{original_name} -> {current_name}），重新签到...")
                else:
                    logger.info(f"{tag} 检测到贴吧已改名，正在使用新名称重试...")

                fresh_tbs = client.get_tbs() or tbs
                time.sleep(1.5)
                result = client.sign_forum(fid, fname, fresh_tbs)

                if result["status"] == "shield":
                    logger.info(f"{tag} 旧版接口仍返回 340006，尝试新版客户端接口...")
                    result = client.sign_forum_modern(fid, fname, fresh_tbs)

        status = result["status"]
        stats[status] += 1
        safe_msg = _sanitize_message(
            result.get("message", ""),
            original_name,
            fname,
            fid,
            show_names=show_names,
        )

        if status == "success":
            rank_suffix = f"，第 {result['rank']} 个签到" if result.get("rank") else ""
            logger.info(f"{tag} {safe_msg}{rank_suffix}")
        elif status == "exist":
            logger.info(f"{tag} {safe_msg}")
        elif status == "shield":
            logger.warning(f"{tag} {safe_msg}")
        else:
            logger.error(f"{tag} 签到失败：{safe_msg}")
            failed.append(forum)

        if idx + 1 < total:
            if (idx + 1) % 10 == 0:
                extra = random.uniform(*extra_rest)
                logger.info(f"已处理 {idx + 1}/{total} 个，休息 {extra:.1f}s...")
                time.sleep(extra)
            else:
                time.sleep(random.uniform(*delay_range))

    return failed


def build_wechat_content(total: int, stats: dict[str, int], elapsed: float) -> str:
    """构建企业微信群机器人 Markdown 推送卡片内容。"""
    date_str = datetime.now(BJ_TZ).strftime("%Y-%m-%d %H:%M:%S")
    error_count = stats["error"]
    shield_count = stats["shield"]

    shield_display = (
        f"{shield_count}"
        if shield_count > 0
        else f'<font color="comment">{shield_count}</font>'
    )
    error_display = (
        f'<font color="warning">**{error_count}**</font>'
        if error_count > 0
        else f'<font color="comment">{error_count}</font>'
    )

    lines = [
        "### 贴吧每日签到报告",
        f'> <font color="comment">时间：{date_str}（耗时 {elapsed:.1f}s）</font>',
        f"- 关注总数：**{total}**",
        f'- 本次签成：<font color="info">**{stats["success"]}**</font>',
        f'- 今日已签：{stats["exist"]}',
        f"- 被屏蔽吧：{shield_display}",
        f"- 签到失败：{error_display}",
    ]
    if error_count > 0:
        lines.append(
            '> <font color="warning">部分贴吧签到失败，可在本地使用 --show-names 参数排查原因</font>'
        )
    return "\n".join(lines)


def write_github_summary(
    total: int,
    stats: dict[str, int],
    elapsed: float,
    *,
    privacy_masked: bool = True,
) -> None:
    """在 GitHub Actions 环境下生成美观且无隐私泄露的 Job Summary 面板。"""
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()
    if not summary_path:
        return

    date_str = datetime.now(BJ_TZ).strftime("%Y-%m-%d %H:%M:%S")
    status_badge = "全部完成" if stats["error"] == 0 else f"存在 {stats['error']} 个失败项"
    privacy_note = "已开启吧名隐私保护" if privacy_masked else "调试模式（显示吧名）"

    markdown = "\n".join(
        [
            "### 贴吧每日签到汇总",
            "",
            "| 统计项 | 数量 |",
            "| :--- | ---: |",
            f"| 关注贴吧总数 | **{total}** |",
            f"| 本次签到成功 | **{stats['success']}** |",
            f"| 今日此前已签 | {stats['exist']} |",
            f"| 被屏蔽的贴吧 | {stats['shield']} |",
            f"| 最终签到失败 | {stats['error']} |",
            "",
            f"> **状态**：{status_badge} · **完成时间**：`{date_str} (UTC+8)` · **耗时**：`{elapsed:.1f}s` · {privacy_note}",
            "",
        ]
    )

    try:
        with open(summary_path, "a", encoding="utf-8") as fp:
            fp.write(markdown)
    except OSError as err:
        logger.warning(f"写入 GITHUB_STEP_SUMMARY 失败：{err}")


def main() -> None:
    start_time = time.monotonic()
    config = parse_args()

    if not config.show_names:
        logger.info("已启用隐私保护模式，日志中将自动隐藏所有具体贴吧名称")

    with TiebaClient(config.bduss, config.stoken) as client:
        logger.info("正在获取 tbs 令牌...")
        tbs = client.get_tbs()
        if not tbs:
            logger.error("获取 tbs 失败，签到中止")
            raise SystemExit(1)

        logger.info("正在获取关注的贴吧列表...")
        forums = client.get_favorites()
        if not forums:
            logger.warning("当前账号未关注任何贴吧，签到结束")
            wechat_notify.send_markdown(
                "### 贴吧每日签到报告\n> <font color=\"comment\">未获取到关注的贴吧，签到结束</font>"
            )
            return

        total = len(forums)
        stats = {"success": 0, "exist": 0, "shield": 0, "error": 0}

        logger.info(f"开始第 1 轮签到，共 {total} 个贴吧")
        failed = sign_round(
            client,
            forums,
            tbs,
            stats,
            delay_range=(1.0, 2.5),
            extra_rest=(5.0, 10.0),
            show_names=config.show_names,
        )

        if failed:
            logger.info(f"第 1 轮结束，共 {len(failed)} 个失败，15s 后进行重试...")
            time.sleep(15)
            if new_tbs := client.get_tbs():
                tbs = new_tbs
                logger.info("已刷新 tbs 令牌")
            stats["error"] -= len(failed)
            failed = sign_round(
                client,
                failed,
                tbs,
                stats,
                delay_range=(1.5, 3.0),
                extra_rest=(5.0, 8.0),
                prefix="重试 ",
                show_names=config.show_names,
            )

    elapsed = time.monotonic() - start_time
    summary = [
        "========== 签到汇总 ==========",
        f"贴吧总数：{total}",
        f"签到成功：{stats['success']}",
        f"已经签到：{stats['exist']}",
        f"被屏蔽吧：{stats['shield']}",
        f"签到失败：{stats['error']}",
        f"总计耗时：{elapsed:.1f}s",
    ]
    if failed:
        if config.show_names:
            failed_names = ", ".join(str(f.get("name") or "") for f in failed)
            summary.append(f"仍失败贴吧：{failed_names}")
        else:
            summary.append(f"仍失败贴吧：共 {len(failed)} 个（隐私模式下已隐藏吧名）")
    summary.append("==============================")
    logger.info("\n" + "\n".join(summary))

    write_github_summary(
        total,
        stats,
        elapsed,
        privacy_masked=not config.show_names,
    )
    wechat_notify.send_markdown(build_wechat_content(total, stats, elapsed))


if __name__ == "__main__":
    try:
        main()
    except SystemExit as exc:
        if exc.code not in (None, 0):
            now_str = datetime.now(BJ_TZ).strftime("%Y-%m-%d %H:%M:%S")
            wechat_notify.send_markdown(
                "### 贴吧每日签到报告\n"
                f'> <font color="comment">时间：{now_str}</font>\n'
                '> <font color="warning">签到异常中止，请查看 Actions 运行日志</font>'
            )
        raise
    except Exception as exc:
        logger.exception("签到过程发生未预期异常")
        now_str = datetime.now(BJ_TZ).strftime("%Y-%m-%d %H:%M:%S")
        wechat_notify.send_markdown(
            "### 贴吧每日签到报告\n"
            f'> <font color="comment">时间：{now_str}</font>\n'
            f'> <font color="warning">签到异常：{type(exc).__name__}，请查看运行日志</font>'
        )
        raise
