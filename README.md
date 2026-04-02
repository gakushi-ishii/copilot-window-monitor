# Copilot Window Monitor

WSL 上で GitHub Copilot CLI のプロセスを監視し、ユーザー入力待ち（アイドル状態）を検出すると、ターミナルウィンドウを現在の仮想デスクトップに自動移動するツールです。処理再開時には元の仮想デスクトップに戻します。

## 特徴

- **仮想デスクトップ対応** — Windows の仮想デスクトップ間でターミナルを自動移動
- **ターミナル非依存** — Windows Terminal / WezTerm を自動検出
- **依存なし** — Python 標準ライブラリ + C# ヘルパー（.NET 8+）
- **非侵襲的** — Windows 側へのインストール不要

## 仕組み

1. `/proc/PID/stat` で Copilot プロセスの CPU 使用率を監視
2. アイドル検出 → C# ヘルパー (`VDesktopHelper.exe`) 経由で `IVirtualDesktopManager` COM API を呼び、ターミナルを現在の仮想デスクトップに移動
3. 処理再開検出 → 元の仮想デスクトップにターミナルを戻す

## 動作環境

- WSL 2 (Ubuntu)
- Python 3.8+
- .NET 8+ SDK (C# ヘルパーのビルドに必要)
- Windows Terminal または WezTerm
- Windows 仮想デスクトップ機能

## セットアップ

```bash
# 1. C# ヘルパーをビルド
cd vdesktop-helper
dotnet.exe publish -c Release -o ../bin

# 2. 動作確認
python3 monitor.py --dry-run
```

## 使い方

```bash
# 基本的な使い方（別ターミナルで実行）
python3 monitor.py

# アイドル検出のしきい値を変更（デフォルト: 5秒）
python3 monitor.py --idle-seconds 8

# ターミナルを明示指定
python3 monitor.py --terminal wezterm-gui

# ポーリング間隔を変更（デフォルト: 1秒）
python3 monitor.py --interval 1.5

# ドライラン（移動せずにログだけ出力）
python3 monitor.py --dry-run
```

## アーキテクチャ

```
┌──────────────────────────────────────────────────┐
│ WSL (Ubuntu)                                     │
│                                                  │
│  monitor.py (Python)                             │
│  ├── ProcessMonitor                              │
│  │   └── /proc/PID/stat から CPU 使用率を読取    │
│  │       → idle / active 判定                    │
│  └── WindowManager                               │
│      └── VDesktopHelper.exe を WSL interop で呼出│
│                                                  │
│  vdesktop-helper/ (C#)                           │
│  └── VDesktopHelper.exe                          │
│      └── IVirtualDesktopManager COM API          │
│          → 仮想デスクトップ間のウィンドウ移動    │
│                                                  │
│  状態マシン:                                     │
│  SEARCHING → WATCHING → SUMMONED → RETURNING     │
│                  ↑                    │           │
│                  └────────────────────┘           │
└──────────────────────────────────────────────────┘
```

## ライセンス

MIT
