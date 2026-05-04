#!/usr/bin/env python3
"""小红书面试题采集系统 — 命令行入口。

Usage:
    python run.py collect              # 采集笔记
    python run.py process              # 处理已采集数据 (OCR + LLM + 解题)
    python run.py export               # 导出 Markdown + HTML
    python run.py solve                # 为无答案题目生成答案
    python run.py daily                # 选题+推送+导出今日页面
    python run.py push                 # 仅飞书推送（不选新题）
    python run.py stats                # 查看统计信息
    python run.py run                  # 完整流水线
    python run.py daemon               # 持续采集+推送模式
    python run.py import <path>        # 从本地 JSON 导入
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

import yaml

PROJECT_ROOT = Path(__file__).parent.resolve()
sys.path.insert(0, str(PROJECT_ROOT))


def load_config() -> dict:
    config_path = PROJECT_ROOT / "config.yaml"
    if not config_path.exists():
        print(f"Error: config.yaml not found at {config_path}")
        sys.exit(1)
    with open(config_path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def setup_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    fmt = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    logging.basicConfig(level=level, format=fmt, datefmt="%H:%M:%S")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


def print_stats(stats: dict) -> None:
    try:
        from rich.console import Console
        from rich.table import Table

        console = Console()
        console.print()
        console.print("[bold]面试题知识库统计[/bold]", style="blue")
        console.print()

        table = Table(show_header=True, header_style="bold cyan")
        table.add_column("指标", style="dim")
        table.add_column("数值", justify="right")
        table.add_row("采集笔记数", str(stats["total_notes"]))
        table.add_row("已处理笔记", str(stats["processed_notes"]))
        table.add_row("面试题总数", str(stats["total_questions"]))
        table.add_row("已有答案", str(stats.get("answered_questions", "N/A")))
        table.add_row("已推送题数", str(stats.get("pushed_questions", "N/A")))
        table.add_row("最近采集", stats.get("latest_collection", "无") or "无")
        console.print(table)

        if stats.get("categories"):
            console.print()
            cat_table = Table(show_header=True, header_style="bold green")
            cat_table.add_column("分类")
            cat_table.add_column("题目数", justify="right")
            for cat in stats["categories"]:
                cat_table.add_row(cat["category"], str(cat["count"]))
            console.print(cat_table)

        console.print()
    except ImportError:
        print("\n=== 面试题知识库统计 ===")
        print(f"  采集笔记数: {stats['total_notes']}")
        print(f"  已处理笔记: {stats['processed_notes']}")
        print(f"  面试题总数: {stats['total_questions']}")
        print(f"  已有答案:   {stats.get('answered_questions', 'N/A')}")
        print(f"  已推送题数: {stats.get('pushed_questions', 'N/A')}")
        print(f"  最近采集:   {stats.get('latest_collection', '无')}")
        if stats.get("categories"):
            print("\n  分类分布:")
            for cat in stats["categories"]:
                print(f"    {cat['category']}: {cat['count']} 题")
        print()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="小红书面试题采集与整理系统",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "command",
        choices=["collect", "process", "export", "solve", "daily", "push",
                 "stats", "run", "daemon", "import"],
        help="要执行的命令",
    )
    parser.add_argument("path", nargs="?", help="import 命令的 JSON 文件/目录路径")
    parser.add_argument("-v", "--verbose", action="store_true", help="显示详细日志")
    parser.add_argument("-k", "--keyword", action="append", help="指定搜索关键词（可多次使用）")
    parser.add_argument("-n", "--count", type=int, help="daily 命令: 推送几道题")

    args = parser.parse_args()
    setup_logging(args.verbose)
    config = load_config()

    from src.scheduler import Pipeline

    pipeline = Pipeline(config, PROJECT_ROOT)

    try:
        if args.command == "collect":
            keywords = args.keyword or config.get("keywords", [])
            count = asyncio.run(pipeline.stage_collect(keywords))
            print(f"\n采集完成: 新增 {count} 篇笔记")

        elif args.command == "process":
            stats = asyncio.run(pipeline.run_process_only())
            print_stats(stats)

        elif args.command == "export":
            pipeline.stage_export()
            output_dir = PROJECT_ROOT / config.get("paths", {}).get("output_dir", "output")
            print(f"\n导出完成: {output_dir}")

        elif args.command == "solve":
            solved = pipeline.stage_solve()
            print(f"\n解题完成: 生成了 {solved} 个答案")

        elif args.command == "daily":
            if args.count:
                config.setdefault("daily_push", {})["count"] = args.count
            questions = pipeline.stage_daily_push()
            if questions:
                print(f"\n今日推送: {len(questions)} 道题")
            else:
                print("\n没有可推送的新题目")

        elif args.command == "push":
            from src.pusher import push_to_feishu
            questions = pipeline.storage.get_pushed_today()
            if not questions:
                print("\n今天没有已标记的推送题目，请先运行 daily 命令")
            else:
                webhook = config.get("daily_push", {}).get("feishu_webhook", "")
                if webhook:
                    push_to_feishu(webhook, questions)
                    print(f"\n已推送 {len(questions)} 道题到飞书")
                else:
                    print("\n未配置飞书 webhook，请在 config.yaml 中设置 daily_push.feishu_webhook")

        elif args.command == "stats":
            stats = pipeline.get_stats()
            print_stats(stats)

        elif args.command == "run":
            keywords = args.keyword or None
            stats = asyncio.run(pipeline.run_full(keywords))
            print_stats(stats)

        elif args.command == "daemon":
            from src.scheduler import run_daemon
            run_daemon(config, PROJECT_ROOT)

        elif args.command == "import":
            if not args.path:
                print("Error: import 命令需要指定 JSON 文件路径")
                sys.exit(1)
            notes = pipeline.collector.import_from_json(args.path)
            print(f"\n导入完成: {len(notes)} 篇笔记")

    except KeyboardInterrupt:
        print("\n操作已取消")
    finally:
        pipeline.close()


if __name__ == "__main__":
    main()
