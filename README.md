# AI Research OS Starter Kit

複数AI（Claude / Codex / Gemini 等）を安全に分業させ、データ解析・論文執筆・個人開発の再現性を高めるための汎用テンプレート＆依存ゼロツール集です。

書籍『**マルチAI研究・開発OS構築実践**』の公式コンパニオンリポジトリとして、Python 3.9+ と Node.js 20+ の標準ライブラリのみで動作します。

## 構成

```text
ai-research-os-starter/
├── templates/                  # そのままコピーして使えるMarkdown規約群
│   ├── AGENTS.md               # 全AI共通の正本ルール
│   ├── CLAUDE.md / GEMINI.md   # AGENTS.md を参照する薄い入口
│   ├── DECISIONS.md            # 意思決定ログ（D-001形式）
│   ├── EXPERIMENT_LOG.md       # 追記専用の実験・作業ノート
│   └── RESEARCH_PLAN.md        # 仮説・評価指標・ベースライン設計書
├── tools/                      # 外部パッケージ不要の軽量自動化ツール
│   ├── multi_agent_review.py   # 執筆→異系統独立レビュー→修正→再判定の状態管理CLI
│   ├── release_guard.py        # 内部コード除去・個人情報/機密検査・日英キー検証CLI
│   ├── obsidian_weekly.py      # 日誌・実験ログから週報を自動集計（手編集を保護）
│   └── desk_server.mjs         # 依存ゼロのローカル作業ハブ Web UI
└── tests/                      # 自動テスト一式
    ├── test_tools.py
    └── test_desk.mjs
```

## クイックスタート

```bash
# 1. 自動テストを実行して動作を確認
python3 -m unittest discover -s tests -p "test_*.py" -v
node --test tests/test_desk.mjs

# 2. ローカル作業ハブ（Research Desk）を起動
node tools/desk_server.mjs --workspace .
# ブラウザで http://127.0.0.1:18780/ を開く
```

## 各ツールの使い方

### 1. 独立レビュー管理 (`tools/multi_agent_review.py`)
```bash
python3 tools/multi_agent_review.py init --state .review-state.json
python3 tools/multi_agent_review.py create --state .review-state.json --id T-001 --title "特徴量前処理の検証" --author claude
python3 tools/multi_agent_review.py submit --state .review-state.json --id T-001
python3 tools/multi_agent_review.py review --state .review-state.json --id T-001 --reviewer gemini --verdict revision --major 1 --minor 2 --note "データ分割前のスケーリングを修正"
python3 tools/multi_agent_review.py status --state .review-state.json
```

### 2. 公開前サニタイズ＆検査 (`tools/release_guard.py`)
```bash
python3 tools/release_guard.py sanitize --src ./private-src --dst ./public-out --config release.json
python3 tools/release_guard.py check ./public-out --i18n ./public-out/i18n
```

### 3. 週報の自動集計 (`tools/obsidian_weekly.py`)
```bash
python3 tools/obsidian_weekly.py --daily-dir ./daily --log ./EXPERIMENT_LOG.md --out ./weekly/2026-W52.md --end-date 2026-12-27
```

## ライセンス

MIT License（[LICENSE](LICENSE) を参照）
