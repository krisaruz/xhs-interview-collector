"""定时调度模块 — 完整流水线: 采集 → OCR → 提取 → 解题 → 去重 → 导出 → 推送。"""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path

import schedule

from .collector import Collector
from .dedup import Deduplicator
from .exporter import export_all, export_daily
from .llm_extractor import LLMExtractor
from .ocr_processor import OCRProcessor
from .pusher import daily_push
from .storage import Storage

logger = logging.getLogger(__name__)


class Pipeline:
    """完整流水线。"""

    def __init__(self, config: dict, project_root: Path) -> None:
        self.config = config
        self.project_root = project_root

        db_path = project_root / config.get("paths", {}).get("database", "data/xhs_interview.db")
        self.storage = Storage(db_path)
        self.collector = Collector(self.storage, config, project_root)
        self.ocr = OCRProcessor(self.storage, config)
        self.dedup = Deduplicator(
            config.get("dedup", {}).get("similarity_threshold", 0.85)
        )
        self._extractor: LLMExtractor | None = None

    @property
    def extractor(self) -> LLMExtractor:
        if self._extractor is None:
            self._extractor = LLMExtractor(self.config)
        return self._extractor

    # -- individual stages ---------------------------------------------------

    async def stage_collect(self, keywords: list[str] | None = None) -> int:
        kws = keywords or self.config.get("keywords", [])
        if not kws:
            logger.warning("No keywords configured")
            return 0
        notes = await self.collector.collect_all_keywords(kws)
        return len(notes)

    def stage_ocr(self) -> int:
        return self.ocr.process_all_unprocessed()

    def stage_extract(self) -> int:
        return self.extractor.process_all_unprocessed(self.storage)

    def stage_solve(self, limit: int = 50) -> int:
        """为没有答案的题目自动生成答案。"""
        return self.extractor.solve_unanswered(self.storage, limit=limit)

    def stage_export(self) -> None:
        output_dir = self.project_root / self.config.get("paths", {}).get("output_dir", "output")
        pmap = self.config.get("category_priority")
        export_all(self.storage, output_dir, pmap)

    def stage_daily_push(self) -> list:
        """选题 + 标记 + 推送 + 导出每日页面。"""
        questions = daily_push(self.storage, self.config)
        if questions:
            output_dir = self.project_root / self.config.get("paths", {}).get("output_dir", "output")
            export_daily(self.storage, output_dir)
        return questions

    # -- full pipeline -------------------------------------------------------

    async def run_full(self, keywords: list[str] | None = None) -> dict:
        """运行完整流水线（不含推送）。"""
        logger.info("=== Pipeline start ===")

        note_count = await self.stage_collect(keywords)
        logger.info("Stage 1 (Collect): %d new notes", note_count)

        ocr_count = self.stage_ocr()
        logger.info("Stage 2 (OCR): %d notes processed", ocr_count)

        question_count = self.stage_extract()
        logger.info("Stage 3 (Extract): %d new questions", question_count)

        solved_count = self.stage_solve()
        logger.info("Stage 4 (Solve): %d answers generated", solved_count)

        self.stage_export()
        logger.info("Stage 5 (Export): done")

        stats = self.storage.get_stats()
        logger.info(
            "=== Pipeline complete === Total: %d notes, %d questions (%d answered)",
            stats["total_notes"], stats["total_questions"], stats["answered_questions"],
        )
        return stats

    async def run_process_only(self) -> dict:
        """只处理已采集的数据（OCR + LLM + 解题 + 导出），不采集新笔记。"""
        logger.info("=== Process-only pipeline start ===")

        ocr_count = self.stage_ocr()
        logger.info("OCR: %d notes processed", ocr_count)

        question_count = self.stage_extract()
        logger.info("Extract: %d new questions", question_count)

        solved_count = self.stage_solve()
        logger.info("Solve: %d answers generated", solved_count)

        self.stage_export()
        logger.info("Export: done")

        return self.storage.get_stats()

    def get_stats(self) -> dict:
        return self.storage.get_stats()

    def close(self) -> None:
        self.collector.close()
        self.storage.close()


def run_daemon(config: dict, project_root: Path) -> None:
    """持续运行模式: 定时采集 + 定时推送。"""
    sched_cfg = config.get("scheduler", {})
    collect_hour = sched_cfg.get("collect_hour", 2)
    collect_minute = sched_cfg.get("collect_minute", 0)

    push_cfg = config.get("daily_push", {})
    push_hour = push_cfg.get("push_hour", 8)
    push_minute = push_cfg.get("push_minute", 30)

    pipeline = Pipeline(config, project_root)

    def _collect_job():
        logger.info("Scheduled collect job triggered")
        asyncio.run(pipeline.run_full())

    def _push_job():
        logger.info("Scheduled push job triggered")
        pipeline.stage_daily_push()

    collect_time = f"{collect_hour:02d}:{collect_minute:02d}"
    push_time = f"{push_hour:02d}:{push_minute:02d}"

    schedule.every().day.at(collect_time).do(_collect_job)
    schedule.every().day.at(push_time).do(_push_job)

    logger.info("Daemon started. Collect at %s, Push at %s daily.", collect_time, push_time)

    try:
        while True:
            schedule.run_pending()
            time.sleep(60)
    except KeyboardInterrupt:
        logger.info("Daemon stopped")
    finally:
        pipeline.close()
