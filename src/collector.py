"""数据采集模块 — 通过 MCP 协议调用 xiaohongshu-crawler 搜索笔记并下载图片。

支持两种模式:
1. MCP 模式: 通过 MCP 协议 (stdio/sse) 与 xiaohongshu-crawler 交互
2. 直接模式: 当 MCP 不可用时, 读取本地已保存的 JSON 数据文件
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import random
import time
from pathlib import Path
from typing import Any, Optional

import httpx

from .storage import Note, Storage

logger = logging.getLogger(__name__)


class Collector:
    """采集器: 搜索笔记 → 获取详情 → 下载图片。"""

    def __init__(
        self,
        storage: Storage,
        config: dict,
        project_root: Path,
    ) -> None:
        self.storage = storage
        self.config = config
        self.project_root = project_root
        self.images_dir = project_root / config.get("paths", {}).get("images_dir", "data/images")
        self.raw_dir = project_root / config.get("paths", {}).get("raw_dir", "data/raw")
        self.images_dir.mkdir(parents=True, exist_ok=True)
        self.raw_dir.mkdir(parents=True, exist_ok=True)

        coll_cfg = config.get("collection", {})
        self.max_per_keyword = coll_cfg.get("max_notes_per_keyword", 20)
        self.interval_min = coll_cfg.get("search_interval_min", 3)
        self.interval_max = coll_cfg.get("search_interval_max", 10)
        self.daily_limit = coll_cfg.get("daily_limit", 200)
        self.download_images_flag = coll_cfg.get("download_images", True)

        self.exclude_keywords: list[str] = config.get("exclude_keywords", [
            "实习", "校招", "应届", "秋招", "春招", "暑期", "实习生", "校园招聘",
        ])

        self._mcp_client: Any = None
        self._http = httpx.Client(timeout=60, follow_redirects=True)
        self._collected_today = 0

    # -- MCP client management -----------------------------------------------

    async def _get_mcp_client(self) -> Any:
        """Lazy-init MCP client (stdio mode)."""
        if self._mcp_client is not None:
            return self._mcp_client

        try:
            from mcp import ClientSession, StdioServerParameters
            from mcp.client.stdio import stdio_client

            mcp_cfg = self.config.get("mcp", {})
            server_params = StdioServerParameters(
                command=mcp_cfg.get("command", "python"),
                args=mcp_cfg.get("args", ["-m", "xhs_crawler.mcp_server"]),
            )
            self._transport = await stdio_client(server_params).__aenter__()
            read_stream, write_stream = self._transport
            self._session = ClientSession(read_stream, write_stream)
            await self._session.__aenter__()
            await self._session.initialize()
            self._mcp_client = self._session
            logger.info("MCP client connected (stdio)")
            return self._mcp_client
        except Exception as e:
            logger.warning("MCP connection failed: %s — falling back to local mode", e)
            return None

    async def _call_tool(self, name: str, arguments: dict) -> Any:
        """Call an MCP tool and return parsed result."""
        client = await self._get_mcp_client()
        if client is None:
            return None
        result = await client.call_tool(name, arguments)
        if result.content:
            text = result.content[0].text
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return text
        return None

    # -- exclusion filter ----------------------------------------------------

    def _should_exclude(self, title: str, content: str = "") -> bool:
        """检查标题和正文是否含有实习/校招相关关键词。"""
        combined = f"{title} {content}".lower()
        for kw in self.exclude_keywords:
            if kw in combined:
                logger.info("Excluded (hit '%s'): %s", kw, title[:50])
                return True
        return False

    # -- public API ----------------------------------------------------------

    async def collect_keyword(self, keyword: str) -> list[Note]:
        """搜索一个关键词并采集笔记详情。"""
        logger.info("Searching keyword: %s", keyword)
        notes: list[Note] = []

        search_result = await self._call_tool(
            "search_notes",
            {"keyword": keyword, "max_count": self.max_per_keyword},
        )
        if not search_result:
            logger.warning("No search results for: %s", keyword)
            return notes

        note_items = search_result if isinstance(search_result, list) else search_result.get("notes", [])
        logger.info("Found %d notes for '%s'", len(note_items), keyword)

        for item in note_items:
            if self._collected_today >= self.daily_limit:
                logger.warning("Daily limit reached (%d)", self.daily_limit)
                break

            note_id = item.get("note_id") or item.get("id", "")
            if not note_id:
                continue
            if self.storage.note_exists(note_id):
                logger.debug("Note %s already collected, skipping", note_id)
                continue

            preview_title = item.get("title", "")
            preview_desc = item.get("desc", "") or item.get("content", "")
            if self._should_exclude(preview_title, preview_desc):
                continue

            detail = await self._get_note_detail(note_id)
            if detail:
                notes.append(detail)
                self._collected_today += 1

            await asyncio.sleep(random.uniform(2, 5))

        return notes

    async def _get_note_detail(self, note_id: str) -> Optional[Note]:
        """获取单篇笔记详情并存储。"""
        detail = await self._call_tool(
            "get_note_detail",
            {"note_id": note_id, "include_comments": True},
        )
        if not detail:
            return None

        full_title = detail.get("title", "")
        full_content = detail.get("content", "")
        if self._should_exclude(full_title, full_content):
            return None

        image_urls = detail.get("images", [])
        local_images: list[str] = []
        if self.download_images_flag and image_urls:
            local_images = await self._download_images(note_id, image_urls)

        comments_raw = detail.get("comments", [])
        comments = []
        for c in comments_raw:
            if isinstance(c, dict):
                comments.append(c.get("content", str(c)))
            else:
                comments.append(str(c))

        note = Note(
            note_id=note_id,
            title=detail.get("title", ""),
            content=detail.get("content", ""),
            author=detail.get("author", {}).get("nickname", "") if isinstance(detail.get("author"), dict) else str(detail.get("author", "")),
            likes=detail.get("likes", 0),
            url=detail.get("url", f"https://www.xiaohongshu.com/explore/{note_id}"),
            images=local_images or image_urls,
            comments=comments,
        )

        self.storage.save_note(note)

        raw_path = self.raw_dir / f"{note_id}.json"
        raw_path.write_text(json.dumps(detail, ensure_ascii=False, indent=2), encoding="utf-8")

        return note

    async def _download_images(self, note_id: str, urls: list[str]) -> list[str]:
        """下载笔记图片到本地。"""
        note_img_dir = self.images_dir / note_id
        note_img_dir.mkdir(parents=True, exist_ok=True)
        local_paths: list[str] = []

        for i, url in enumerate(urls):
            try:
                ext = self._guess_ext(url)
                filename = f"{i:03d}{ext}"
                filepath = note_img_dir / filename

                if filepath.exists():
                    local_paths.append(str(filepath))
                    continue

                resp = self._http.get(url)
                resp.raise_for_status()
                filepath.write_bytes(resp.content)
                local_paths.append(str(filepath))
                logger.debug("Downloaded image: %s", filepath)
            except Exception as e:
                logger.warning("Failed to download image %s: %s", url, e)

        return local_paths

    @staticmethod
    def _guess_ext(url: str) -> str:
        lower = url.lower().split("?")[0]
        for ext in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
            if lower.endswith(ext):
                return ext
        return ".jpg"

    async def collect_all_keywords(self, keywords: list[str]) -> list[Note]:
        """遍历所有关键词采集。"""
        all_notes: list[Note] = []
        self._collected_today = 0

        for i, kw in enumerate(keywords):
            if self._collected_today >= self.daily_limit:
                logger.warning("Daily limit reached, stopping")
                break

            notes = await self.collect_keyword(kw)
            all_notes.extend(notes)
            logger.info(
                "Keyword %d/%d '%s': collected %d notes (total today: %d)",
                i + 1, len(keywords), kw, len(notes), self._collected_today,
            )

            if i < len(keywords) - 1:
                wait = random.uniform(self.interval_min * 60, self.interval_max * 60)
                logger.info("Waiting %.0f seconds before next keyword...", wait)
                await asyncio.sleep(wait)

        logger.info("Collection complete: %d notes total", len(all_notes))
        return all_notes

    # -- local file import ---------------------------------------------------

    def import_from_json(self, json_path: str | Path) -> list[Note]:
        """从本地 JSON 文件导入笔记（用于不走 MCP 的场景）。"""
        path = Path(json_path)
        notes: list[Note] = []

        if path.is_dir():
            files = sorted(path.glob("*.json"))
        else:
            files = [path]

        for f in files:
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                items = data if isinstance(data, list) else [data]
                for item in items:
                    note_id = item.get("note_id") or item.get("id") or f.stem
                    if self.storage.note_exists(note_id):
                        continue
                    title = item.get("title", "")
                    content = item.get("content", "")
                    if self._should_exclude(title, content):
                        continue
                    note = Note(
                        note_id=note_id,
                        title=title,
                        content=content,
                        author=item.get("author", ""),
                        likes=item.get("likes", 0),
                        url=item.get("url", ""),
                        images=item.get("images", []),
                        comments=item.get("comments", []),
                    )
                    self.storage.save_note(note)
                    notes.append(note)
            except Exception as e:
                logger.error("Failed to import %s: %s", f, e)

        logger.info("Imported %d notes from %s", len(notes), json_path)
        return notes

    def close(self) -> None:
        self._http.close()
