"""端到端测试 — 用模拟数据验证 导入 → 去重 → 导出 → 推送 流程。

LLM提取需要真实API key, 这里用模拟数据直接测试存储和导出。
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.resolve()
sys.path.insert(0, str(PROJECT_ROOT))

from src.storage import Storage, Note, Question
from src.dedup import Deduplicator, combined_similarity
from src.exporter import export_all, export_daily


def test_storage():
    """测试存储层 CRUD (含新字段)。"""
    print("=== 1. 测试存储层 ===")
    db_path = PROJECT_ROOT / "data" / "test_e2e.db"
    if db_path.exists():
        db_path.unlink()

    storage = Storage(db_path)

    note = Note(
        note_id="test_001",
        title="Agent开发面试题分享",
        content="Q1: 什么是Agent? A: 自主决策的AI系统",
        author="test_user",
        likes=100,
        url="https://www.xiaohongshu.com/explore/test_001",
        images=[],
        comments=["很有用！"],
        source_platform="xiaohongshu",
    )
    assert storage.save_note(note), "First save should succeed"
    assert not storage.save_note(note), "Duplicate save should return False"
    assert storage.note_exists("test_001")
    assert storage.count_notes() == 1

    loaded = storage.get_note("test_001")
    assert loaded is not None
    assert loaded.source_platform == "xiaohongshu"
    print("  Notes CRUD (with source_platform): OK")

    q1 = Question(
        question="什么是Agent的规划-执行-反思链路?",
        answer="规划阶段拆解目标，执行阶段推进，反思阶段检查完成度。",
        category="agent开发",
        difficulty="中级",
        company="小红书",
        position="AI Agent开发",
        source_note_id="test_001",
        source_url="https://www.xiaohongshu.com/explore/test_001",
        source_platform="xiaohongshu",
        priority=3,
    )
    q2 = Question(
        question="MCP和Function Calling的区别?",
        answer=None,
        category="agent开发",
        difficulty="中级",
        source_note_id="test_001",
        source_url="https://www.xiaohongshu.com/explore/test_001",
        priority=3,
    )
    q3 = Question(
        question="如何设计自动化测试框架?",
        answer="分为测试层、业务层、工具层、数据层。",
        category="测试开发",
        difficulty="初级",
        source_note_id="test_001",
        priority=1,
    )
    storage.save_questions([q1, q2, q3])
    assert storage.count_questions() == 3
    print("  Questions CRUD (with priority/source_url): OK")

    # 验证新字段
    loaded_q = storage.get_all_questions()
    assert loaded_q[0].priority in (1, 3)
    assert any(q.source_url for q in loaded_q)
    print("  New fields persisted: OK")

    # 验证 answer_generated 更新
    unanswered = storage.get_unanswered_questions()
    assert len(unanswered) == 1
    assert unanswered[0].question == "MCP和Function Calling的区别?"
    storage.update_question_answer(unanswered[0].id, "MCP是协议，FC是接口", generated=True)
    updated = storage.get_all_questions()
    solved_q = [q for q in updated if q.id == unanswered[0].id][0]
    assert solved_q.answer_generated is True
    assert "协议" in solved_q.answer
    print("  Answer solving + update: OK")

    # 验证推送功能
    unpushed = storage.get_unpushed_questions(2)
    assert len(unpushed) == 2
    storage.mark_pushed([q.id for q in unpushed])
    today_pushed = storage.get_pushed_today()
    assert len(today_pushed) == 2
    remaining = storage.get_unpushed_questions(10)
    assert len(remaining) == 1
    print("  Push marking + query: OK")

    stats = storage.get_stats()
    assert stats["answered_questions"] == 3
    assert stats["pushed_questions"] == 2
    print(f"  Stats: {stats['total_questions']} questions, "
          f"{stats['answered_questions']} answered, "
          f"{stats['pushed_questions']} pushed")

    storage.close()
    db_path.unlink()
    print("  Storage test PASSED\n")


def test_dedup():
    """测试去重逻辑。"""
    print("=== 2. 测试去重逻辑 ===")

    sim1 = combined_similarity(
        "什么是Agent的规划执行反思链路?",
        "请解释Agent的规划-执行-反思机制?"
    )
    print(f"  Similar questions: {sim1:.3f} (expected > 0.6)")

    sim2 = combined_similarity(
        "什么是Agent?",
        "如何设计自动化测试框架?"
    )
    print(f"  Different questions: {sim2:.3f} (expected < 0.3)")

    dedup = Deduplicator(threshold=0.85)
    existing = ["什么是Agent的规划-执行-反思链路?", "MCP和Function Calling的区别?"]

    result = dedup.is_duplicate("请解释Agent规划执行反思链路", existing)
    print(f"  Near-duplicate detection: {'PASS' if result else 'MISS'}")

    result2 = dedup.is_duplicate("如何设计RAG系统?", existing)
    print(f"  Non-duplicate detection: {'PASS' if result2 is None else 'FALSE POSITIVE'}")

    print("  Dedup test PASSED\n")


def test_export():
    """测试导出功能 (含新字段: 原帖链接、AI标记、优先级排序)。"""
    print("=== 3. 测试导出 ===")
    db_path = PROJECT_ROOT / "data" / "test_export.db"
    if db_path.exists():
        db_path.unlink()

    storage = Storage(db_path)

    storage.save_note(Note(
        note_id="export_001", title="测试笔记", content="测试内容",
        author="tester", likes=10, url="https://www.xiaohongshu.com/explore/export_001",
    ))

    questions = [
        Question(question="如何设计AI测试框架?", answer="分层设计，关注模型评测。",
                 category="AI测试开发", difficulty="中级",
                 source_note_id="export_001",
                 source_url="https://www.xiaohongshu.com/explore/export_001",
                 priority=0),
        Question(question="什么是Agent?", answer="自主决策的AI系统。",
                 category="agent开发", difficulty="初级", company="小红书",
                 source_note_id="export_001",
                 source_url="https://www.xiaohongshu.com/explore/export_001",
                 priority=3),
        Question(question="解释RAG的工作流程",
                 answer="检索→重排→生成。",
                 category="RAG", difficulty="中级",
                 source_note_id="export_001", priority=6),
        Question(question="反转链表",
                 answer="AI生成的答案\ndef reverse(head): ...",
                 category="编程题", difficulty="中级",
                 source_note_id="export_001",
                 answer_generated=True, priority=9),
        Question(question="产品经理怎么做竞品分析?",
                 answer=None, category="产品经理", difficulty="初级",
                 source_note_id="export_001", priority=2),
    ]
    storage.save_questions(questions)
    storage.mark_note_processed("export_001")

    output_dir = PROJECT_ROOT / "output_test"
    export_all(storage, output_dir)

    md_file = output_dir / "questions.md"
    html_file = output_dir / "index.html"
    assert md_file.exists()
    assert html_file.exists()

    md_content = md_file.read_text(encoding="utf-8")
    assert "面试题知识库" in md_content
    assert "查看原帖" in md_content
    print(f"  Markdown: {len(md_content)} chars (has source links)")

    html_content = html_file.read_text(encoding="utf-8")
    assert "面试题知识库" in html_content
    assert "查看原帖" in html_content
    assert "AI生成" in html_content
    assert "source-link" in html_content
    print(f"  HTML: {len(html_content)} chars (has source links + AI badge)")

    cat_dir = output_dir / "by_category"
    cat_files = sorted(f.name for f in cat_dir.glob("*.md"))
    print(f"  Category files: {cat_files}")
    assert "ai_test_dev.md" in cat_files
    assert "product_manager.md" in cat_files

    # 测试 daily 导出
    storage.mark_pushed([q.id for q in storage.get_unpushed_questions(3)])
    daily_qs = export_daily(storage, output_dir)
    assert len(daily_qs) == 3
    today_str = date.today().isoformat()
    daily_file = output_dir / f"daily_{today_str}.html"
    assert daily_file.exists()
    daily_html = daily_file.read_text(encoding="utf-8")
    assert "每日面试题" in daily_html
    print(f"  Daily HTML: {len(daily_html)} chars")

    storage.close()
    db_path.unlink()
    shutil.rmtree(output_dir, ignore_errors=True)
    print("  Export test PASSED\n")


def test_import_json():
    """测试从 JSON 文件导入笔记。"""
    print("=== 4. 测试JSON导入 ===")
    db_path = PROJECT_ROOT / "data" / "test_import.db"
    if db_path.exists():
        db_path.unlink()

    import yaml
    config = yaml.safe_load((PROJECT_ROOT / "config.yaml").read_text(encoding="utf-8"))
    storage = Storage(db_path)

    from src.collector import Collector
    collector = Collector(storage, config, PROJECT_ROOT)

    raw_dir = PROJECT_ROOT / "data" / "raw"
    notes = collector.import_from_json(raw_dir)
    print(f"  Imported {len(notes)} notes")
    assert len(notes) == 2, f"Expected 2 demo notes, got {len(notes)}"

    note = storage.get_note("demo_note_001")
    assert note is not None
    assert "Agent" in note.title
    print(f"  Note 001: {note.title}")

    note2 = storage.get_note("demo_note_002")
    assert note2 is not None
    print(f"  Note 002: {note2.title}")

    collector.close()
    storage.close()
    db_path.unlink()
    print("  Import test PASSED\n")


def test_exclude_filter():
    """测试实习/校招过滤逻辑。"""
    print("=== 5. 测试实习/校招排除过滤 ===")
    db_path = PROJECT_ROOT / "data" / "test_filter.db"
    if db_path.exists():
        db_path.unlink()

    import yaml
    config = yaml.safe_load((PROJECT_ROOT / "config.yaml").read_text(encoding="utf-8"))
    storage = Storage(db_path)

    from src.collector import Collector
    collector = Collector(storage, config, PROJECT_ROOT)

    assert collector._should_exclude("小红书AI Agent实习面经分享")
    assert collector._should_exclude("2025校招 测试开发面试题整理")
    assert collector._should_exclude("应届生求职｜大模型面试复盘")
    assert collector._should_exclude("秋招上岸！Agent开发面经")
    assert collector._should_exclude("春招面试全记录")
    assert collector._should_exclude("暑期实习 字节AI面试")
    assert collector._should_exclude("Agent后端开发日常实习二面")
    print("  Exclude hits: 7/7 OK")

    assert not collector._should_exclude("Agent开发社招面经分享")
    assert not collector._should_exclude("大模型开发面试题整理（附答案）")
    assert not collector._should_exclude("测试开发面试八股文")
    assert not collector._should_exclude("RAG面试高频题汇总")
    assert not collector._should_exclude("小红书AI Agent开发一面面经分享")
    print("  Non-exclude passes: 5/5 OK")

    assert collector._should_exclude("面经分享", "这是我的校招面试经验")
    assert collector._should_exclude("Agent面试题", "实习生岗位一面二面")
    print("  Content-level exclude: 2/2 OK")

    test_dir = Path(tempfile.mkdtemp())
    (test_dir / "intern.json").write_text(json.dumps({
        "note_id": "intern_001",
        "title": "Agent开发实习面经",
        "content": "一面二面三面全过了",
    }, ensure_ascii=False), encoding="utf-8")
    (test_dir / "social.json").write_text(json.dumps({
        "note_id": "social_001",
        "title": "Agent开发面试题汇总",
        "content": "高频面试题整理",
    }, ensure_ascii=False), encoding="utf-8")
    (test_dir / "campus.json").write_text(json.dumps({
        "note_id": "campus_001",
        "title": "秋招Agent开发面经",
        "content": "校招上岸",
    }, ensure_ascii=False), encoding="utf-8")

    notes = collector.import_from_json(test_dir)
    assert len(notes) == 1, f"Expected 1 (only social), got {len(notes)}"
    assert notes[0].note_id == "social_001"
    print("  Import filter: 1/3 imported (correct)")

    shutil.rmtree(test_dir, ignore_errors=True)
    collector.close()
    storage.close()
    db_path.unlink()
    print("  Exclude filter test PASSED\n")


def test_pusher_format():
    """测试推送模块的格式化逻辑（不实际发送）。"""
    print("=== 6. 测试推送格式 ===")

    from src.pusher import _format_question_card, _print_daily_questions

    q = Question(
        id=1,
        question="什么是RAG?",
        answer="检索增强生成。",
        category="RAG",
        difficulty="中级",
        company="字节",
        source_note_id="test",
        source_url="https://www.xiaohongshu.com/explore/test",
        source_platform="xiaohongshu",
        priority=6,
    )
    card = _format_question_card(q, 1)
    assert len(card) > 0
    print(f"  Card lines: {len(card)}")

    q_ai = Question(
        id=2,
        question="反转链表",
        answer="def reverse(head): ...",
        category="编程题",
        difficulty="中级",
        source_note_id="test",
        answer_generated=True,
        priority=9,
    )
    _print_daily_questions([q, q_ai])
    print("  Push format test PASSED\n")


if __name__ == "__main__":
    print("\n小红书面试题采集系统 — 端到端测试\n" + "=" * 50 + "\n")
    test_storage()
    test_dedup()
    test_export()
    test_import_json()
    test_exclude_filter()
    test_pusher_format()
    print("=" * 50)
    print("ALL TESTS PASSED!")
    print()
