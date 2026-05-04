"""导出模块 — Markdown知识库 + HTML浏览页 + 每日推送页。

每道题都带有"查看原帖"链接，分类按 config 中的优先级排序。
"""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from .storage import Question, Storage

logger = logging.getLogger(__name__)

DIFFICULTY_ORDER = {"初级": 0, "中级": 1, "高级": 2}
CATEGORY_FILENAME_MAP = {
    "AI测试开发": "ai_test_dev",
    "测试开发": "test_dev",
    "产品经理": "product_manager",
    "agent开发": "agent_dev",
    "后端": "backend",
    "前端": "frontend",
    "算法": "algorithm",
    "大模型/LLM": "llm",
    "RAG": "rag",
    "系统设计": "system_design",
    "NLP": "nlp",
    "机器学习": "ml",
    "数据结构": "data_structure",
    "编程题": "coding",
    "综合/HR": "hr",
    "其他": "others",
}

DEFAULT_PRIORITY = {
    "AI测试开发": 0, "测试开发": 1, "产品经理": 2, "agent开发": 3,
    "后端": 4, "大模型/LLM": 5, "RAG": 6, "系统设计": 7,
    "算法": 8, "编程题": 9, "前端": 10, "NLP": 11,
    "机器学习": 12, "数据结构": 13, "综合/HR": 14, "其他": 99,
}


def _difficulty_sort_key(q: Question) -> int:
    return DIFFICULTY_ORDER.get(q.difficulty, 1)


def _source_label(q: Question) -> str:
    platforms = {"xiaohongshu": "小红书", "nowcoder": "牛客"}
    return platforms.get(q.source_platform, q.source_platform)


# ---------------------------------------------------------------------------
# Markdown export
# ---------------------------------------------------------------------------

def _render_question_md(q: Question, index: int) -> str:
    parts = [f"### {index}. {q.question}\n"]

    tags: list[str] = []
    if q.difficulty:
        tags.append(f"`{q.difficulty}`")
    if q.company:
        tags.append(f"`{q.company}`")
    if q.position:
        tags.append(f"`{q.position}`")
    if q.answer_generated:
        tags.append("`AI生成答案`")
    if tags:
        parts.append(" ".join(tags) + "\n")

    if q.source_url:
        parts.append(f"[查看原帖 ({_source_label(q)})]({q.source_url})\n")

    if q.answer:
        parts.append(f"\n**答案/解析:**\n\n{q.answer}\n")
    else:
        parts.append("\n*暂无答案*\n")

    parts.append("---\n")
    return "\n".join(parts)


def export_markdown(storage: Storage, output_dir: str | Path, priority_map: dict | None = None) -> None:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    category_dir = output_dir / "by_category"
    category_dir.mkdir(parents=True, exist_ok=True)

    pmap = priority_map or DEFAULT_PRIORITY

    all_questions = storage.get_all_questions()
    if not all_questions:
        logger.warning("No questions to export")
        return

    stats = storage.get_stats()

    by_cat: dict[str, list[Question]] = defaultdict(list)
    for q in all_questions:
        by_cat[q.category].append(q)

    sorted_cats = sorted(by_cat.keys(), key=lambda c: pmap.get(c, 99))

    lines = [
        "# 面试题知识库\n",
        f"> 自动采集自小红书 | 更新时间: {datetime.now().strftime('%Y-%m-%d %H:%M')}\n",
        f"> 共 **{stats['total_questions']}** 道题 | 来自 **{stats['total_notes']}** 篇笔记\n",
        "## 分类目录\n",
    ]
    for cat_name in sorted_cats:
        fname = CATEGORY_FILENAME_MAP.get(cat_name, "others")
        count = len(by_cat[cat_name])
        lines.append(f"- [{cat_name}](by_category/{fname}.md) ({count} 题)")
    lines.append("\n---\n")
    lines.append("## 全部题目\n")

    idx = 1
    for cat_name in sorted_cats:
        questions = by_cat[cat_name]
        lines.append(f"\n## {cat_name}\n")
        questions.sort(key=_difficulty_sort_key)
        for q in questions:
            lines.append(_render_question_md(q, idx))
            idx += 1

    (output_dir / "questions.md").write_text("\n".join(lines), encoding="utf-8")
    logger.info("Exported questions.md (%d questions)", len(all_questions))

    for cat_name in sorted_cats:
        questions = by_cat[cat_name]
        fname = CATEGORY_FILENAME_MAP.get(cat_name, "others")
        questions.sort(key=_difficulty_sort_key)
        cat_lines = [
            f"# {cat_name} 面试题\n",
            f"> 共 {len(questions)} 道题 | 更新时间: {datetime.now().strftime('%Y-%m-%d %H:%M')}\n",
            "[<- 返回总览](../questions.md)\n",
            "---\n",
        ]
        for i, q in enumerate(questions, 1):
            cat_lines.append(_render_question_md(q, i))

        (category_dir / f"{fname}.md").write_text("\n".join(cat_lines), encoding="utf-8")

    logger.info("Exported %d category files", len(by_cat))


# ---------------------------------------------------------------------------
# HTML export
# ---------------------------------------------------------------------------

def _escape_html(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _diff_class(difficulty: str) -> str:
    return {"初级": "tag-diff-low", "中级": "tag-diff-mid", "高级": "tag-diff-high"}.get(difficulty, "tag-diff-mid")


def _build_card_html(q: Question, index: int) -> str:
    has_answer_cls = " has-answer" if q.answer else ""
    answer_html = ""
    if q.answer:
        gen_badge = ' <span class="tag tag-ai">AI生成</span>' if q.answer_generated else ""
        answer_html = (
            f'<button class="toggle-btn" onclick="toggleAnswer(\'ans-{index}\')">'
            f'显示答案</button>'
            f'<div class="answer" id="ans-{index}">'
            f'{gen_badge}<pre>{_escape_html(q.answer)}</pre></div>'
        )

    tags = f'<span class="tag tag-cat">{_escape_html(q.category)}</span>'
    tags += f'<span class="tag {_diff_class(q.difficulty)}">{_escape_html(q.difficulty)}</span>'
    if q.company:
        tags += f'<span class="tag tag-company">{_escape_html(q.company)}</span>'
    if q.position:
        tags += f'<span class="tag tag-company">{_escape_html(q.position)}</span>'

    source_link = ""
    if q.source_url:
        label = _source_label(q)
        source_link = (
            f'<a class="source-link" href="{_escape_html(q.source_url)}" '
            f'target="_blank" rel="noopener">查看原帖 ({label})</a>'
        )

    return (
        f'<div class="card{has_answer_cls}" data-cat="{_escape_html(q.category)}">'
        f'<div class="q-title">{index}. {_escape_html(q.question)}</div>'
        f'<div class="tags">{tags}{source_link}</div>'
        f'{answer_html}</div>'
    )


def _build_html(
    total_questions: int,
    total_notes: int,
    update_time: str,
    category_buttons: str,
    question_cards: str,
    title: str = "面试题知识库",
    subtitle: str = "",
) -> str:
    sub_html = f'<div class="subtitle">{subtitle}</div>' if subtitle else ""
    return f"""\
<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{title}</title>
<style>
  :root {{
    --bg: #f8f9fa; --card-bg: #fff; --text: #212529;
    --primary: #4361ee; --primary-light: #eef1ff;
    --border: #dee2e6; --muted: #6c757d;
    --success: #2ec4b6; --warning: #ff9f1c; --danger: #e71d36;
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    background: var(--bg); color: var(--text); line-height: 1.6; padding: 0;
  }}
  .header {{
    background: linear-gradient(135deg, var(--primary), #7209b7);
    color: #fff; padding: 2rem; text-align: center;
  }}
  .header h1 {{ font-size: 1.8rem; margin-bottom: 0.5rem; }}
  .header .stats {{ font-size: 0.95rem; opacity: 0.9; }}
  .header .subtitle {{ font-size: 0.9rem; opacity: 0.8; margin-top: 0.3rem; }}
  .container {{ max-width: 960px; margin: 0 auto; padding: 1.5rem; }}
  .toolbar {{
    display: flex; gap: 0.75rem; flex-wrap: wrap;
    margin-bottom: 1.5rem; align-items: center;
  }}
  .search-box {{
    flex: 1; min-width: 200px; padding: 0.6rem 1rem;
    border: 1px solid var(--border); border-radius: 8px;
    font-size: 0.95rem; outline: none;
  }}
  .search-box:focus {{ border-color: var(--primary); box-shadow: 0 0 0 3px var(--primary-light); }}
  .filter-btn {{
    padding: 0.4rem 0.9rem; border: 1px solid var(--border);
    border-radius: 6px; background: var(--card-bg);
    cursor: pointer; font-size: 0.85rem; transition: all 0.15s;
  }}
  .filter-btn:hover {{ border-color: var(--primary); color: var(--primary); }}
  .filter-btn.active {{ background: var(--primary); color: #fff; border-color: var(--primary); }}
  .card {{
    background: var(--card-bg); border-radius: 10px;
    padding: 1.2rem 1.5rem; margin-bottom: 1rem;
    box-shadow: 0 1px 3px rgba(0,0,0,0.06);
    border-left: 4px solid var(--primary);
  }}
  .card.has-answer {{ border-left-color: var(--success); }}
  .card .q-title {{ font-size: 1.05rem; font-weight: 600; margin-bottom: 0.5rem; }}
  .card .tags {{
    display: flex; gap: 0.4rem; flex-wrap: wrap;
    margin-bottom: 0.6rem; align-items: center;
  }}
  .tag {{
    display: inline-block; padding: 0.15rem 0.55rem;
    border-radius: 4px; font-size: 0.75rem; font-weight: 500;
  }}
  .tag-cat {{ background: var(--primary-light); color: var(--primary); }}
  .tag-diff-low {{ background: #d4edda; color: #155724; }}
  .tag-diff-mid {{ background: #fff3cd; color: #856404; }}
  .tag-diff-high {{ background: #f8d7da; color: #721c24; }}
  .tag-company {{ background: #e2e3e5; color: #383d41; }}
  .tag-ai {{ background: #e8daef; color: #6c3483; }}
  .source-link {{
    font-size: 0.8rem; color: var(--primary); text-decoration: none;
    margin-left: auto; white-space: nowrap;
  }}
  .source-link:hover {{ text-decoration: underline; }}
  .answer {{
    margin-top: 0.6rem; padding: 0.8rem 1rem;
    background: #f1f3f5; border-radius: 6px;
    font-size: 0.92rem; display: none;
  }}
  .answer.show {{ display: block; }}
  .answer pre {{
    white-space: pre-wrap; word-break: break-word;
    font-family: inherit; margin: 0;
  }}
  .toggle-btn {{
    margin-top: 0.5rem; background: none; border: none;
    color: var(--primary); cursor: pointer; font-size: 0.85rem; padding: 0;
  }}
  .toggle-btn:hover {{ text-decoration: underline; }}
  .empty {{ text-align: center; padding: 3rem; color: var(--muted); }}
  .count-badge {{ font-size: 0.8rem; color: var(--muted); margin-left: 0.3rem; }}
</style>
</head>
<body>
<div class="header">
  <h1>{title}</h1>
  <div class="stats">
    共 <strong>{total_questions}</strong> 道题 |
    来自 <strong>{total_notes}</strong> 篇笔记 |
    更新: {update_time}
  </div>
  {sub_html}
</div>
<div class="container">
  <div class="toolbar">
    <input class="search-box" id="searchBox" type="text"
           placeholder="搜索面试题..." oninput="filterCards()">
    <button class="filter-btn active" data-cat="all" onclick="setFilter(this)">
      全部<span class="count-badge">{total_questions}</span>
    </button>
    {category_buttons}
  </div>
  <div id="cardList">{question_cards}</div>
  <div class="empty" id="emptyHint" style="display:none">没有找到匹配的面试题</div>
</div>
<script>
let currentCat = 'all';
function setFilter(btn) {{
  document.querySelectorAll('.filter-btn').forEach(b => b.classList.remove('active'));
  btn.classList.add('active');
  currentCat = btn.dataset.cat;
  filterCards();
}}
function filterCards() {{
  const query = document.getElementById('searchBox').value.toLowerCase();
  const cards = document.querySelectorAll('.card');
  let visible = 0;
  cards.forEach(card => {{
    const matchCat = currentCat === 'all' || card.dataset.cat === currentCat;
    const matchText = !query || card.textContent.toLowerCase().includes(query);
    card.style.display = (matchCat && matchText) ? '' : 'none';
    if (matchCat && matchText) visible++;
  }});
  document.getElementById('emptyHint').style.display = visible === 0 ? '' : 'none';
}}
function toggleAnswer(id) {{
  const el = document.getElementById(id);
  const btn = el.previousElementSibling;
  if (el.classList.contains('show')) {{
    el.classList.remove('show'); btn.textContent = '显示答案';
  }} else {{
    el.classList.add('show'); btn.textContent = '收起答案';
  }}
}}
</script>
</body>
</html>"""


def export_html(storage: Storage, output_dir: str | Path, priority_map: dict | None = None) -> None:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    pmap = priority_map or DEFAULT_PRIORITY

    all_questions = storage.get_all_questions()
    stats = storage.get_stats()

    sorted_cats = sorted(
        stats.get("categories", []),
        key=lambda c: pmap.get(c["category"], 99),
    )

    cat_btns = [
        f'<button class="filter-btn" data-cat="{_escape_html(c["category"])}" '
        f'onclick="setFilter(this)">{_escape_html(c["category"])}'
        f'<span class="count-badge">{c["count"]}</span></button>'
        for c in sorted_cats
    ]

    cards = [_build_card_html(q, i) for i, q in enumerate(all_questions)]

    html = _build_html(
        total_questions=stats["total_questions"],
        total_notes=stats["total_notes"],
        update_time=datetime.now().strftime("%Y-%m-%d %H:%M"),
        category_buttons="\n    ".join(cat_btns),
        question_cards="\n    ".join(cards),
    )

    (output_dir / "index.html").write_text(html, encoding="utf-8")
    logger.info("Exported index.html (%d questions)", len(all_questions))


# ---------------------------------------------------------------------------
# Daily digest page
# ---------------------------------------------------------------------------

def export_daily(storage: Storage, output_dir: str | Path) -> list[Question]:
    """导出今日推送的题目为独立 HTML 页面。返回今日推送的题目列表。"""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    today_questions = storage.get_pushed_today()
    if not today_questions:
        logger.info("No questions pushed today, skipping daily export")
        return []

    cards = [_build_card_html(q, i) for i, q in enumerate(today_questions)]
    today_str = datetime.now().strftime("%Y-%m-%d")

    html = _build_html(
        total_questions=len(today_questions),
        total_notes=0,
        update_time=datetime.now().strftime("%Y-%m-%d %H:%M"),
        category_buttons="",
        question_cards="\n    ".join(cards),
        title=f"每日面试题 - {today_str}",
        subtitle="每天几道题，面试不用慌",
    )

    filename = f"daily_{today_str}.html"
    (output_dir / filename).write_text(html, encoding="utf-8")
    logger.info("Exported %s (%d questions)", filename, len(today_questions))
    return today_questions


def export_all(storage: Storage, output_dir: str | Path, priority_map: dict | None = None) -> None:
    export_markdown(storage, output_dir, priority_map)
    export_html(storage, output_dir, priority_map)
