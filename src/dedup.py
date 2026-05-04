"""去重模块 — 基于编辑距离和关键词重叠的文本相似度计算。

不依赖 sklearn/numpy 等重型库，纯 Python 实现。
"""

from __future__ import annotations

import logging
import re
from typing import Optional

from .storage import Question, Storage

logger = logging.getLogger(__name__)


def _normalize(text: str) -> str:
    """标准化文本: 去标点、统一空白、转小写。"""
    text = re.sub(r"[，。？！、；：""''（）【】《》\s]+", " ", text)
    text = re.sub(r"[,.?!;:\"'()\[\]{}<>\s]+", " ", text)
    return text.strip().lower()


def _tokenize(text: str) -> list[str]:
    """中英文分词: 英文按空格, 中文按字切分。"""
    normalized = _normalize(text)
    tokens: list[str] = []
    buf = ""
    for ch in normalized:
        if "\u4e00" <= ch <= "\u9fff":
            if buf:
                tokens.extend(buf.split())
                buf = ""
            tokens.append(ch)
        else:
            buf += ch
    if buf:
        tokens.extend(buf.split())
    return [t for t in tokens if len(t) > 0]


def jaccard_similarity(a: str, b: str) -> float:
    """Jaccard 相似度（token 集合交并比）。"""
    set_a = set(_tokenize(a))
    set_b = set(_tokenize(b))
    if not set_a and not set_b:
        return 1.0
    if not set_a or not set_b:
        return 0.0
    intersection = set_a & set_b
    union = set_a | set_b
    return len(intersection) / len(union)


def edit_distance_ratio(a: str, b: str) -> float:
    """编辑距离相似度 = 1 - (edit_dist / max_len)。
    
    使用滚动数组优化空间到 O(min(m,n))。
    """
    na = _normalize(a)
    nb = _normalize(b)
    if na == nb:
        return 1.0
    m, n = len(na), len(nb)
    if m == 0 or n == 0:
        return 0.0

    if m < n:
        na, nb = nb, na
        m, n = n, m

    prev = list(range(n + 1))
    for i in range(1, m + 1):
        curr = [i] + [0] * n
        for j in range(1, n + 1):
            cost = 0 if na[i - 1] == nb[j - 1] else 1
            curr[j] = min(
                curr[j - 1] + 1,
                prev[j] + 1,
                prev[j - 1] + cost,
            )
        prev = curr

    dist = prev[n]
    return 1.0 - dist / max(m, n)


def combined_similarity(a: str, b: str) -> float:
    """综合相似度 = 0.4 * jaccard + 0.6 * edit_distance_ratio。"""
    j = jaccard_similarity(a, b)
    e = edit_distance_ratio(a, b)
    return 0.4 * j + 0.6 * e


class Deduplicator:
    """面试题去重器。"""

    def __init__(self, threshold: float = 0.85) -> None:
        self.threshold = threshold

    def is_duplicate(self, new_q: str, existing: list[str]) -> Optional[str]:
        """检查 new_q 是否与 existing 中某条重复。
        
        Returns: 匹配到的原始问题文本, 或 None。
        """
        for old_q in existing:
            sim = combined_similarity(new_q, old_q)
            if sim >= self.threshold:
                logger.debug("Duplicate (%.2f): '%s' ≈ '%s'", sim, new_q[:40], old_q[:40])
                return old_q
        return None

    def deduplicate_questions(
        self, new_questions: list[Question], storage: Storage
    ) -> list[Question]:
        """对新提取的面试题去重，返回去重后的列表。"""
        existing = storage.get_all_question_texts()
        unique: list[Question] = []
        seen_new: list[str] = []

        for q in new_questions:
            dup_existing = self.is_duplicate(q.question, existing)
            if dup_existing:
                logger.info("Skipped duplicate (vs DB): %s", q.question[:50])
                continue

            dup_batch = self.is_duplicate(q.question, seen_new)
            if dup_batch:
                logger.info("Skipped duplicate (vs batch): %s", q.question[:50])
                continue

            unique.append(q)
            seen_new.append(q.question)

        removed = len(new_questions) - len(unique)
        if removed:
            logger.info("Dedup: %d → %d (removed %d duplicates)",
                        len(new_questions), len(unique), removed)
        return unique
