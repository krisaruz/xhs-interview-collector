"""SQLite 存储层 — 笔记、面试题、OCR缓存的持久化管理。"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, date
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------

@dataclass
class Note:
    note_id: str
    title: str
    content: str
    author: str = ""
    likes: int = 0
    url: str = ""
    images: list[str] = field(default_factory=list)
    comments: list[str] = field(default_factory=list)
    collected_at: str = ""
    ocr_text: str = ""
    processed: bool = False
    source_platform: str = "xiaohongshu"


@dataclass
class Question:
    id: Optional[int] = None
    question: str = ""
    answer: Optional[str] = None
    category: str = "未分类"
    difficulty: str = "中级"
    company: Optional[str] = None
    position: Optional[str] = None
    source_note_id: str = ""
    source_url: str = ""
    source_platform: str = "xiaohongshu"
    answer_generated: bool = False
    priority: int = 99
    pushed_date: Optional[str] = None
    created_at: str = ""


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

_SCHEMA = """
CREATE TABLE IF NOT EXISTS notes (
    note_id          TEXT PRIMARY KEY,
    title            TEXT NOT NULL DEFAULT '',
    content          TEXT NOT NULL DEFAULT '',
    author           TEXT DEFAULT '',
    likes            INTEGER DEFAULT 0,
    url              TEXT DEFAULT '',
    images           TEXT DEFAULT '[]',
    comments         TEXT DEFAULT '[]',
    collected_at     TEXT NOT NULL,
    ocr_text         TEXT DEFAULT '',
    processed        INTEGER DEFAULT 0,
    source_platform  TEXT DEFAULT 'xiaohongshu'
);

CREATE TABLE IF NOT EXISTS questions (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    question          TEXT NOT NULL,
    answer            TEXT,
    category          TEXT DEFAULT '未分类',
    difficulty        TEXT DEFAULT '中级',
    company           TEXT,
    position          TEXT,
    source_note_id    TEXT NOT NULL,
    source_url        TEXT DEFAULT '',
    source_platform   TEXT DEFAULT 'xiaohongshu',
    answer_generated  INTEGER DEFAULT 0,
    priority          INTEGER DEFAULT 99,
    pushed_date       TEXT,
    created_at        TEXT NOT NULL,
    FOREIGN KEY (source_note_id) REFERENCES notes(note_id)
);

CREATE TABLE IF NOT EXISTS ocr_cache (
    image_hash    TEXT PRIMARY KEY,
    text          TEXT NOT NULL,
    processed_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_questions_category ON questions(category);
CREATE INDEX IF NOT EXISTS idx_questions_source ON questions(source_note_id);
CREATE INDEX IF NOT EXISTS idx_questions_priority ON questions(priority);
CREATE INDEX IF NOT EXISTS idx_questions_pushed ON questions(pushed_date);
CREATE INDEX IF NOT EXISTS idx_notes_processed ON notes(processed);
"""

_MIGRATIONS = [
    ("source_platform_note",
     "ALTER TABLE notes ADD COLUMN source_platform TEXT DEFAULT 'xiaohongshu'"),
    ("source_url_q",
     "ALTER TABLE questions ADD COLUMN source_url TEXT DEFAULT ''"),
    ("source_platform_q",
     "ALTER TABLE questions ADD COLUMN source_platform TEXT DEFAULT 'xiaohongshu'"),
    ("answer_generated",
     "ALTER TABLE questions ADD COLUMN answer_generated INTEGER DEFAULT 0"),
    ("priority",
     "ALTER TABLE questions ADD COLUMN priority INTEGER DEFAULT 99"),
    ("pushed_date",
     "ALTER TABLE questions ADD COLUMN pushed_date TEXT"),
]


class Storage:
    """SQLite storage backend."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn: Optional[sqlite3.Connection] = None

    # -- connection helpers --------------------------------------------------

    @property
    def conn(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = sqlite3.connect(str(self.db_path))
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._init_tables()
            self._run_migrations()
        return self._conn

    def _init_tables(self) -> None:
        self.conn.executescript(_SCHEMA)
        self.conn.commit()

    def _run_migrations(self) -> None:
        for name, sql in _MIGRATIONS:
            try:
                self._conn.execute(sql)  # type: ignore[union-attr]
                self._conn.commit()  # type: ignore[union-attr]
                logger.debug("Migration applied: %s", name)
            except sqlite3.OperationalError:
                pass

    def close(self) -> None:
        if self._conn:
            self._conn.close()
            self._conn = None

    # -- notes ---------------------------------------------------------------

    def note_exists(self, note_id: str) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM notes WHERE note_id = ?", (note_id,)
        ).fetchone()
        return row is not None

    def save_note(self, note: Note) -> bool:
        """Insert a note. Returns True if inserted, False if already exists."""
        if self.note_exists(note.note_id):
            logger.debug("Note %s already exists, skipping", note.note_id)
            return False
        if not note.collected_at:
            note.collected_at = datetime.now().isoformat()
        self.conn.execute(
            """INSERT INTO notes
               (note_id, title, content, author, likes, url, images, comments,
                collected_at, ocr_text, processed, source_platform)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                note.note_id,
                note.title,
                note.content,
                note.author,
                note.likes,
                note.url,
                json.dumps(note.images, ensure_ascii=False),
                json.dumps(note.comments, ensure_ascii=False),
                note.collected_at,
                note.ocr_text,
                int(note.processed),
                note.source_platform,
            ),
        )
        self.conn.commit()
        logger.info("Saved note %s: %s", note.note_id, note.title[:40])
        return True

    def update_note_ocr(self, note_id: str, ocr_text: str) -> None:
        self.conn.execute(
            "UPDATE notes SET ocr_text = ? WHERE note_id = ?",
            (ocr_text, note_id),
        )
        self.conn.commit()

    def mark_note_processed(self, note_id: str) -> None:
        self.conn.execute(
            "UPDATE notes SET processed = 1 WHERE note_id = ?", (note_id,)
        )
        self.conn.commit()

    def get_unprocessed_notes(self) -> list[Note]:
        rows = self.conn.execute(
            "SELECT * FROM notes WHERE processed = 0"
        ).fetchall()
        return [self._row_to_note(r) for r in rows]

    def get_all_notes(self) -> list[Note]:
        rows = self.conn.execute("SELECT * FROM notes ORDER BY collected_at DESC").fetchall()
        return [self._row_to_note(r) for r in rows]

    def get_note(self, note_id: str) -> Optional[Note]:
        row = self.conn.execute(
            "SELECT * FROM notes WHERE note_id = ?", (note_id,)
        ).fetchone()
        return self._row_to_note(row) if row else None

    def count_notes(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0]

    @staticmethod
    def _row_to_note(row: sqlite3.Row) -> Note:
        return Note(
            note_id=row["note_id"],
            title=row["title"],
            content=row["content"],
            author=row["author"],
            likes=row["likes"],
            url=row["url"],
            images=json.loads(row["images"]),
            comments=json.loads(row["comments"]),
            collected_at=row["collected_at"],
            ocr_text=row["ocr_text"],
            processed=bool(row["processed"]),
            source_platform=row["source_platform"] if "source_platform" in row.keys() else "xiaohongshu",
        )

    # -- questions -----------------------------------------------------------

    def save_question(self, q: Question) -> int:
        if not q.created_at:
            q.created_at = datetime.now().isoformat()
        cur = self.conn.execute(
            """INSERT INTO questions
               (question, answer, category, difficulty, company, position,
                source_note_id, source_url, source_platform, answer_generated,
                priority, pushed_date, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            self._question_params(q),
        )
        self.conn.commit()
        return cur.lastrowid  # type: ignore[return-value]

    def save_questions(self, questions: list[Question]) -> int:
        """Batch insert. Returns count of inserted rows."""
        count = 0
        for q in questions:
            if not q.created_at:
                q.created_at = datetime.now().isoformat()
            self.conn.execute(
                """INSERT INTO questions
                   (question, answer, category, difficulty, company, position,
                    source_note_id, source_url, source_platform, answer_generated,
                    priority, pushed_date, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                self._question_params(q),
            )
            count += 1
        self.conn.commit()
        return count

    @staticmethod
    def _question_params(q: Question) -> tuple:
        return (
            q.question, q.answer, q.category, q.difficulty,
            q.company, q.position, q.source_note_id,
            q.source_url, q.source_platform, int(q.answer_generated),
            q.priority, q.pushed_date, q.created_at,
        )

    def update_question_answer(self, question_id: int, answer: str, generated: bool = True) -> None:
        self.conn.execute(
            "UPDATE questions SET answer = ?, answer_generated = ? WHERE id = ?",
            (answer, int(generated), question_id),
        )
        self.conn.commit()

    def get_all_questions(self) -> list[Question]:
        rows = self.conn.execute(
            "SELECT * FROM questions ORDER BY priority, category, difficulty, id"
        ).fetchall()
        return [self._row_to_question(r) for r in rows]

    def get_questions_by_category(self, category: str) -> list[Question]:
        rows = self.conn.execute(
            "SELECT * FROM questions WHERE category = ? ORDER BY difficulty, id",
            (category,),
        ).fetchall()
        return [self._row_to_question(r) for r in rows]

    def get_unanswered_questions(self) -> list[Question]:
        """获取没有答案的题目（需要 LLM 解答）。"""
        rows = self.conn.execute(
            "SELECT * FROM questions WHERE answer IS NULL OR answer = '' ORDER BY priority, id"
        ).fetchall()
        return [self._row_to_question(r) for r in rows]

    def get_unpushed_questions(self, count: int = 5) -> list[Question]:
        """获取还没推送过的题目，按优先级排序。"""
        rows = self.conn.execute(
            """SELECT * FROM questions
               WHERE pushed_date IS NULL
               ORDER BY priority, id
               LIMIT ?""",
            (count,),
        ).fetchall()
        return [self._row_to_question(r) for r in rows]

    def mark_pushed(self, question_ids: list[int], push_date: str | None = None) -> None:
        d = push_date or date.today().isoformat()
        for qid in question_ids:
            self.conn.execute(
                "UPDATE questions SET pushed_date = ? WHERE id = ?", (d, qid)
            )
        self.conn.commit()

    def get_pushed_today(self) -> list[Question]:
        today = date.today().isoformat()
        rows = self.conn.execute(
            "SELECT * FROM questions WHERE pushed_date = ? ORDER BY priority, id",
            (today,),
        ).fetchall()
        return [self._row_to_question(r) for r in rows]

    def get_categories(self) -> list[dict]:
        rows = self.conn.execute(
            "SELECT category, COUNT(*) as cnt FROM questions GROUP BY category ORDER BY cnt DESC"
        ).fetchall()
        return [{"category": r["category"], "count": r["cnt"]} for r in rows]

    def get_all_question_texts(self) -> list[str]:
        rows = self.conn.execute("SELECT question FROM questions").fetchall()
        return [r["question"] for r in rows]

    def count_questions(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0]

    @staticmethod
    def _row_to_question(row: sqlite3.Row) -> Question:
        keys = row.keys()
        return Question(
            id=row["id"],
            question=row["question"],
            answer=row["answer"],
            category=row["category"],
            difficulty=row["difficulty"],
            company=row["company"],
            position=row["position"],
            source_note_id=row["source_note_id"],
            source_url=row["source_url"] if "source_url" in keys else "",
            source_platform=row["source_platform"] if "source_platform" in keys else "xiaohongshu",
            answer_generated=bool(row["answer_generated"]) if "answer_generated" in keys else False,
            priority=row["priority"] if "priority" in keys else 99,
            pushed_date=row["pushed_date"] if "pushed_date" in keys else None,
            created_at=row["created_at"],
        )

    # -- ocr cache -----------------------------------------------------------

    @staticmethod
    def image_hash(path: str | Path) -> str:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()

    def get_ocr_cache(self, img_hash: str) -> Optional[str]:
        row = self.conn.execute(
            "SELECT text FROM ocr_cache WHERE image_hash = ?", (img_hash,)
        ).fetchone()
        return row["text"] if row else None

    def save_ocr_cache(self, img_hash: str, text: str) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO ocr_cache (image_hash, text, processed_at) VALUES (?,?,?)",
            (img_hash, text, datetime.now().isoformat()),
        )
        self.conn.commit()

    # -- stats ---------------------------------------------------------------

    def get_stats(self) -> dict:
        return {
            "total_notes": self.count_notes(),
            "processed_notes": self.conn.execute(
                "SELECT COUNT(*) FROM notes WHERE processed = 1"
            ).fetchone()[0],
            "total_questions": self.count_questions(),
            "answered_questions": self.conn.execute(
                "SELECT COUNT(*) FROM questions WHERE answer IS NOT NULL AND answer != ''"
            ).fetchone()[0],
            "pushed_questions": self.conn.execute(
                "SELECT COUNT(*) FROM questions WHERE pushed_date IS NOT NULL"
            ).fetchone()[0],
            "categories": self.get_categories(),
            "latest_collection": self.conn.execute(
                "SELECT MAX(collected_at) FROM notes"
            ).fetchone()[0],
        }
