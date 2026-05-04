# 小红书面试题采集与整理系统

从小红书持续采集 Agent开发、测试开发、大模型等岗位的面试题，自动识别图片中的文字，用 LLM 结构化提取面试题和答案，生成可浏览的知识库。

## 功能

- 自动搜索小红书面试相关笔记（基于 xiaohongshu-crawler MCP）
- OCR 识别图片中的文字内容（基于 imgocr / PaddleOCR v5）
- LLM 结构化提取面试题、答案、分类、难度
- 自动去重（笔记级 + 问题级文本相似度）
- 导出 Markdown 知识库 + HTML 浏览页
- 支持定时持续采集

## 快速开始

```bash
# 1. 安装依赖
pip install -r requirements.txt

# 2. 配置
#    编辑 config.yaml，填入 LLM API Key
#    或设置环境变量 OPENAI_API_KEY

# 3. 确保 xiaohongshu-crawler 已安装
pip install xiaohongshu-crawler

# 4. 单次采集
python run.py collect

# 5. 处理数据（OCR + LLM 提取）
python run.py process

# 6. 导出知识库
python run.py export

# 7. 查看统计
python run.py stats

# 8. 持续采集模式
python run.py daemon
```

## 项目结构

```
├── config.yaml          # 配置文件
├── run.py               # 入口脚本
├── src/
│   ├── collector.py     # 数据采集（MCP客户端）
│   ├── ocr_processor.py # 图片OCR处理
│   ├── llm_extractor.py # LLM结构化提取
│   ├── storage.py       # SQLite存储层
│   ├── dedup.py         # 去重逻辑
│   ├── exporter.py      # Markdown/HTML导出
│   └── scheduler.py     # 定时调度
├── data/
│   ├── xhs_interview.db # SQLite数据库
│   ├── images/          # 图片缓存
│   └── raw/             # 原始JSON
└── output/
    ├── questions.md     # 面试题总览
    ├── by_category/     # 分类文件
    └── index.html       # HTML浏览页
```

## 注意事项

- xiaohongshu-crawler 首次运行需扫码登录，登录态会自动持久化
- 采集频率请保守设置，避免账号风险
- LLM API 费用：每篇笔记约 1-3K tokens
