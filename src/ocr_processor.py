"""图片 OCR 处理模块 — 用 imgocr 识别图片中的文字，带 SHA-256 缓存。"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from .storage import Storage

logger = logging.getLogger(__name__)

_ocr_instance = None


def _get_ocr(use_gpu: bool = False):
    """Lazy-init global OCR instance (heavy model load)."""
    global _ocr_instance
    if _ocr_instance is None:
        try:
            from imgocr import ImgOcr
            _ocr_instance = ImgOcr(use_gpu=use_gpu)
            logger.info("OCR engine initialized (gpu=%s)", use_gpu)
        except ImportError:
            logger.error(
                "imgocr not installed. Run: pip install onnxruntime imgocr"
            )
            raise
    return _ocr_instance


class OCRProcessor:
    """对笔记图片进行 OCR 识别并缓存结果。"""

    def __init__(self, storage: Storage, config: dict) -> None:
        self.storage = storage
        self.use_gpu = config.get("ocr", {}).get("use_gpu", False)

    def process_image(self, image_path: str | Path) -> str:
        """识别单张图片，返回文本。命中缓存则直接返回。"""
        path = Path(image_path)
        if not path.exists():
            logger.warning("Image not found: %s", path)
            return ""

        img_hash = Storage.image_hash(path)
        cached = self.storage.get_ocr_cache(img_hash)
        if cached is not None:
            logger.debug("OCR cache hit: %s", path.name)
            return cached

        try:
            ocr = _get_ocr(self.use_gpu)
            result = ocr.ocr(str(path))
            lines = [item["text"] for item in result if item.get("text")]
            text = "\n".join(lines)
        except Exception as e:
            logger.error("OCR failed for %s: %s", path, e)
            text = ""

        self.storage.save_ocr_cache(img_hash, text)
        logger.info("OCR done: %s → %d chars", path.name, len(text))
        return text

    def process_note_images(self, note_id: str) -> str:
        """处理一篇笔记的所有图片，返回合并后的 OCR 文本。"""
        note = self.storage.get_note(note_id)
        if not note:
            logger.warning("Note %s not found", note_id)
            return ""

        all_texts: list[str] = []
        for img_path in note.images:
            p = Path(img_path)
            if not p.exists():
                logger.debug("Skipping non-local image: %s", img_path)
                continue
            text = self.process_image(p)
            if text.strip():
                all_texts.append(text)

        merged = "\n\n---\n\n".join(all_texts)

        if merged:
            self.storage.update_note_ocr(note_id, merged)
            logger.info("Note %s: OCR extracted %d chars from %d images",
                        note_id, len(merged), len(all_texts))

        return merged

    def process_all_unprocessed(self) -> int:
        """处理所有未处理笔记的图片。返回处理数量。"""
        notes = self.storage.get_unprocessed_notes()
        count = 0
        for note in notes:
            has_local_images = any(Path(p).exists() for p in note.images)
            if not has_local_images:
                continue
            text = self.process_note_images(note.note_id)
            if text:
                count += 1
        logger.info("OCR processed %d notes", count)
        return count
