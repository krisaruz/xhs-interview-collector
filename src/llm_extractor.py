"""LLM 结构化提取模块 — 从笔记正文+OCR文本中提取面试题和答案。

新增: 对缺少答案的题目(尤其手撕代码题)自动用 LLM 生成答案。
"""

from __future__ import annotations

import json
import logging
import os
from typing import Optional

from .storage import Note, Question, Storage

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 默认优先级映射 (可被 config.yaml 覆盖)
# ---------------------------------------------------------------------------
DEFAULT_PRIORITY = {
    "AI测试开发": 0,
    "测试开发": 1,
    "产品经理": 2,
    "agent开发": 3,
    "后端": 4,
    "大模型/LLM": 5,
    "RAG": 6,
    "系统设计": 7,
    "算法": 8,
    "编程题": 9,
    "前端": 10,
    "NLP": 11,
    "机器学习": 12,
    "数据结构": 13,
    "综合/HR": 14,
    "其他": 99,
}

VALID_CATEGORIES = set(DEFAULT_PRIORITY.keys())
VALID_DIFFICULTIES = {"初级", "中级", "高级"}

# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

SYSTEM_PROMPT = """\
你是一个专业的面试题整理助手。你的任务是从小红书笔记内容中提取面试题和答案。

重要过滤规则 — 只保留社招面试题:
- 如果笔记明确是"实习"、"校招"、"应届"、"秋招"、"春招"、"暑期实习"相关的面经，\
直接返回空数组，不提取任何题目
- 只保留: (a) 明确标注"社招"的 (b) 没有说明招聘类型的 (c) 有工作经验要求的

提取规则:
1. 只提取真正的面试/笔试题目，忽略求职经验分享、情绪吐槽等非题目内容
2. 如果帖主提供了答案或解析，原封不动保留，不要改写或压缩
3. 如果没有答案，answer 设为 null
4. 对每道题判断分类和难度
5. 如果提到公司名称和岗位，也一并提取
6. 如果内容中没有任何面试题，返回空数组

分类选项（按优先级排序）:
AI测试开发, 测试开发, 产品经理, agent开发, 后端, 大模型/LLM, RAG, 系统设计, 算法, 编程题, 前端, NLP, 机器学习, 数据结构, 综合/HR, 其他

分类注意:
- AI/大模型相关的测试开发题目归类为"AI测试开发"
- 普通自动化/性能/功能测试归类为"测试开发"
- AI产品、AIGC产品相关归类为"产品经理"
- Agent、LLM应用、RAG系统开发相关归类为"agent开发"

难度选项: 初级, 中级, 高级\
"""

USER_PROMPT_TEMPLATE = """\
请从以下小红书笔记中提取面试题。

笔记标题: {title}
笔记作者: {author}

=== 笔记正文 ===
{content}

=== 图片OCR识别文本 ===
{ocr_text}

=== 评论精选 ===
{comments}

请以 JSON 格式输出，严格遵循以下结构:
{{
  "questions": [
    {{
      "question": "面试问题原文",
      "answer": "帖主给出的答案或解析（没有则为 null，不要自己编造）",
      "category": "分类",
      "difficulty": "难度",
      "company": "公司名（没有则为 null）",
      "position": "岗位名（没有则为 null）"
    }}
  ]
}}

只输出 JSON，不要输出其他内容。\
"""

SOLVER_PROMPT = """\
你是一个资深技术面试官和编程专家。请对以下面试题给出高质量的参考答案。

要求:
- 如果是编程题/手撕代码，给出完整可运行的代码，附带时间/空间复杂度分析
- 如果是概念题，给出清晰的要点式回答，条理分明
- 如果是设计题，给出分层的设计思路
- 答案要专业、准确、面试可用
- 用中文回答，代码注释也用中文

面试题分类: {category}
面试题难度: {difficulty}

题目:
{question}\
"""


class LLMExtractor:
    """用 LLM 从笔记中结构化提取面试题，并为无答案题目自动生成答案。"""

    def __init__(self, config: dict) -> None:
        llm_cfg = config.get("llm", {})
        self.provider = llm_cfg.get("provider", "openai")
        self.model = llm_cfg.get("model", "gpt-4o-mini")
        self.solver_model = llm_cfg.get("solver_model") or self.model
        self.max_tokens = llm_cfg.get("max_tokens", 4096)
        self.temperature = llm_cfg.get("temperature", 0.1)

        self.priority_map: dict[str, int] = config.get("category_priority", DEFAULT_PRIORITY)

        api_key = llm_cfg.get("api_key") or os.environ.get("OPENAI_API_KEY", "")
        base_url = llm_cfg.get("base_url") or os.environ.get("OPENAI_BASE_URL")

        if not api_key:
            logger.warning("No LLM API key configured. Set llm.api_key in config or OPENAI_API_KEY env var.")

        from openai import OpenAI
        kwargs: dict = {"api_key": api_key}
        if base_url:
            kwargs["base_url"] = base_url
        self.client = OpenAI(**kwargs)

    # -- extraction ----------------------------------------------------------

    def extract_from_note(self, note: Note) -> list[Question]:
        """从单篇笔记中提取面试题。"""
        comments_text = "\n".join(note.comments[:10]) if note.comments else "无"

        user_msg = USER_PROMPT_TEMPLATE.format(
            title=note.title or "无标题",
            author=note.author or "未知",
            content=note.content or "（无正文，内容在图片中）",
            ocr_text=note.ocr_text or "（无OCR文本）",
            comments=comments_text,
        )

        try:
            response = self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user_msg},
                ],
                max_tokens=self.max_tokens,
                temperature=self.temperature,
                response_format={"type": "json_object"},
            )
            raw = response.choices[0].message.content or "{}"
        except Exception as e:
            logger.error("LLM call failed for note %s: %s", note.note_id, e)
            return []

        return self._parse_response(raw, note)

    def _parse_response(self, raw: str, note: Note) -> list[Question]:
        """解析 LLM JSON 响应为 Question 列表。"""
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            cleaned = raw.strip()
            if cleaned.startswith("```"):
                lines = cleaned.split("\n")
                lines = lines[1:]
                if lines and lines[-1].strip() == "```":
                    lines = lines[:-1]
                cleaned = "\n".join(lines)
            try:
                data = json.loads(cleaned)
            except json.JSONDecodeError:
                logger.error("Failed to parse LLM response for note %s", note.note_id)
                return []

        questions_raw = data.get("questions", [])
        if not questions_raw:
            logger.info("No questions extracted from note %s", note.note_id)
            return []

        source_url = note.url or f"https://www.xiaohongshu.com/explore/{note.note_id}"

        questions: list[Question] = []
        for q in questions_raw:
            question_text = q.get("question", "").strip()
            if not question_text or len(question_text) < 5:
                continue

            category = q.get("category", "其他")
            if category not in VALID_CATEGORIES:
                category = "其他"

            difficulty = q.get("difficulty", "中级")
            if difficulty not in VALID_DIFFICULTIES:
                difficulty = "中级"

            priority = self.priority_map.get(category, 99)

            questions.append(Question(
                question=question_text,
                answer=q.get("answer"),
                category=category,
                difficulty=difficulty,
                company=q.get("company"),
                position=q.get("position"),
                source_note_id=note.note_id,
                source_url=source_url,
                source_platform=note.source_platform,
                answer_generated=False,
                priority=priority,
            ))

        logger.info("Extracted %d questions from note %s", len(questions), note.note_id)
        return questions

    def process_note(self, note: Note, storage: Storage) -> list[Question]:
        """提取面试题并保存到数据库，标记笔记为已处理。"""
        questions = self.extract_from_note(note)
        if questions:
            storage.save_questions(questions)
        storage.mark_note_processed(note.note_id)
        return questions

    def process_all_unprocessed(self, storage: Storage) -> int:
        """处理所有未处理的笔记。返回新提取的题目数。"""
        notes = storage.get_unprocessed_notes()
        total = 0
        for i, note in enumerate(notes):
            logger.info("Processing note %d/%d: %s", i + 1, len(notes), note.title[:40])
            questions = self.process_note(note, storage)
            total += len(questions)
        logger.info("LLM extraction complete: %d questions from %d notes", total, len(notes))
        return total

    # -- answer solving ------------------------------------------------------

    def solve_question(self, q: Question) -> str:
        """用 LLM 为一道面试题生成答案。"""
        prompt = SOLVER_PROMPT.format(
            category=q.category,
            difficulty=q.difficulty,
            question=q.question,
        )
        try:
            response = self.client.chat.completions.create(
                model=self.solver_model,
                messages=[{"role": "user", "content": prompt}],
                max_tokens=self.max_tokens,
                temperature=0.3,
            )
            return response.choices[0].message.content or ""
        except Exception as e:
            logger.error("Solver failed for question %d: %s", q.id, e)
            return ""

    def solve_unanswered(self, storage: Storage, limit: int = 50) -> int:
        """为数据库中缺少答案的题目自动生成答案。"""
        questions = storage.get_unanswered_questions()
        if not questions:
            logger.info("No unanswered questions to solve")
            return 0

        questions = questions[:limit]
        solved = 0
        for i, q in enumerate(questions):
            logger.info("Solving %d/%d (P%d %s): %s",
                        i + 1, len(questions), q.priority, q.category, q.question[:50])
            answer = self.solve_question(q)
            if answer:
                storage.update_question_answer(q.id, answer, generated=True)  # type: ignore[arg-type]
                solved += 1

        logger.info("Solved %d/%d unanswered questions", solved, len(questions))
        return solved
