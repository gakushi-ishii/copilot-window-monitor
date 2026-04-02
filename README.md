# Copilot Window Monitor

WSL 上で GitHub Copilot CLI のプロセスを監視し、ユーザー入力待ち（アイドル状態）を検出すると、ターミナルウィンドウを作業中のモニターに自動移動するツールです。処理再開時には元のモニターに戻します。

## 特徴

- **ターミナル非依存** — Windows Terminal / WezTerm を自動検出
- **依存なし** — Python 標準ライブラリのみ使用（WSL 上で動作）
- **非侵襲的** — ランタイムで `powershell.exe` を一時的に呼ぶだけ。Windows 側へのインストール不要

## 仕組み

1. `/proc/PID/stat` で Copilot プロセスの CPU 使用率を監視
2. アイドル検出 → `powershell.exe` 経由で Win32 API を呼び、ターミナルをユーザーの作業中モニターに移動
3. 処理再開検出 → 元のモニターにターミナルを戻す

## 動作環境

- WSL 2 (Ubuntu)
- Python 3.8+
- Windows Terminal または WezTerm
- マルチモニター環境

## 使い方

```bash
# 基本的な使い方
python3 monitor.py

# アイドル検出のしきい値を変更（デフォルト: 5秒）
python3 monitor.py --idle-seconds 8

# ターミナルを明示指定
python3 monitor.py --terminal wezterm

# ポーリング間隔を変更（デフォルト: 1秒）
python3 monitor.py --interval 1.5
```

## アーキテクチャ

```
┌─────────────────────────────────────────┐
│ WSL (Ubuntu)                            │
│                                         │
│  monitor.py                             │
│  ├── ProcessMonitor                     │
│  │   └── /proc/PID/stat を読み取り      │
│  │       CPU 使用率から idle/active 判定 │
│  ├── WindowManager                      │
│  │   └── powershell.exe 経由で          │
│  │       Win32 API ウィンドウ操作       │
│  └── MainController                     │
│      └── 状態マシン                     │
│          WATCHING → SUMMONED → WATCHING │
│                                         │
│         ┌─────────┐                     │
│         │ WSL     │  powershell.exe     │
│         │ interop │ ──────────────────► │
│         └─────────┘   Win32 API         │
└─────────────────────────────────────────┘
```

## ライセンス

MIT
