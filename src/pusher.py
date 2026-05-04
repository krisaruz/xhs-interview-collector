"""飞书 Webhook 推送模块 — 每日面试题推送到飞书群。"""

from __future__ import annotations

import json
import logging
from datetime import date
from typing import Optional

import httpx

from .storage import Question, Storage

logger = logging.getLogger(__name__)

PLATFORM_LABELS = {"xiaohongshu": "小红书", "nowcoder": "牛客"}


def _format_question_card(q: Question, index: int) -> dict:
    """构建飞书富文本消息中的一道题。"""
    platform = PLATFORM_LABELS.get(q.source_platform, q.source_platform)
    elements: list[list[dict]] = []

    # 题目行
    title_line: list[dict] = [
        {"tag": "text", "text": f"{index}. ", "style": ["bold"]},
        {"tag": "text", "text": q.question, "style": ["bold"]},
    ]
    elements.append(title_line)

    # 标签行
    tag_parts: list[str] = [f"[{q.category}]", f"[{q.difficulty}]"]
    if q.company:
        tag_parts.append(f"[{q.company}]")
    if q.answer_generated:
        tag_parts.append("[AI生成答案]")
    elements.append([{"tag": "text", "text": " ".join(tag_parts)}])

    # 答案
    if q.answer:
        answer_preview = q.answer[:300]
        if len(q.answer) > 300:
            answer_preview += "..."
        elements.append([{"tag": "text", "text": f"\n答案: {answer_preview}"}])

    # 原帖链接
    if q.source_url:
        elements.append([
            {"tag": "a", "text": f"查看原帖 ({platform})", "href": q.source_url},
        ])

    elements.append([{"tag": "text", "text": "\n---"}])
    return elements


def push_to_feishu(
    webhook_url: str,
    questions: list[Question],
    title: str | None = None,
) -> bool:
    """发送面试题到飞书群机器人。"""
    if not webhook_url:
        logger.warning("No feishu webhook configured, skipping push")
        return False

    today = date.today().strftime("%Y-%m-%d")
    msg_title = title or f"每日面试题 - {today}"

    content: list[list[dict]] = []
    for i, q in enumerate(questions, 1):
        card_lines = _format_question_card(q, i)
        content.extend(card_lines)

    content.append([{
        "tag": "text",
        "text": f"\n共 {len(questions)} 道题 | 优先级: AI测试开发 > 产品经理 > Agent开发 > 测试开发",
    }])

    payload = {
        "msg_type": "post",
        "content": {
            "post": {
                "zh_cn": {
                    "title": msg_title,
                    "content": content,
                }
            }
        },
    }

    try:
        resp = httpx.post(webhook_url, json=payload, timeout=15)
        resp.raise_for_status()
        result = resp.json()
        if result.get("code") == 0 or result.get("StatusCode") == 0:
            logger.info("Feishu push success: %d questions", len(questions))
            return True
        else:
            logger.error("Feishu push failed: %s", result)
            return False
    except Exception as e:
        logger.error("Feishu push error: %s", e)
        return False


def daily_push(storage: Storage, config: dict) -> list[Question]:
    """每日推送流程: 选题 → 标记 → 推送飞书 → 导出每日页面。"""
    push_cfg = config.get("daily_push", {})
    count = push_cfg.get("count", 5)
    webhook = push_cfg.get("feishu_webhook", "")

    questions = storage.get_unpushed_questions(count)
    if not questions:
        logger.info("No unpushed questions available")
        return []

    qids = [q.id for q in questions if q.id is not None]
    storage.mark_pushed(qids)
    logger.info("Marked %d questions as pushed today", len(qids))

    if webhook:
        push_to_feishu(webhook, questions)
    else:
        logger.info("No feishu webhook configured; questions marked but not sent")
        _print_daily_questions(questions)

    return questions


def _print_daily_questions(questions: list[Question]) -> None:
    """无 webhook 时打印到终端。"""
    today = date.today().strftime("%Y-%m-%d")
    print(f"\n===== 每日面试题 - {today} =====\n")
    for i, q in enumerate(questions, 1):
        tags = f"[{q.category}] [{q.difficulty}]"
        if q.company:
            tags += f" [{q.company}]"
        print(f"{i}. {q.question}")
        print(f"   {tags}")
        if q.answer:
            preview = q.answer[:150].replace("\n", " ")
            if len(q.answer) > 150:
                preview += "..."
            gen = " (AI生成)" if q.answer_generated else ""
            print(f"   答案{gen}: {preview}")
        else:
            print("   暂无答案")
        if q.source_url:
            print(f"   原帖: {q.source_url}")
        print()
