#!/usr/bin/env python3
"""
monitor.py - Copilot Window Monitor メインコントローラー

Copilot CLI のプロセスを監視し、ユーザー入力待ち（アイドル状態）を検出すると
ターミナルウィンドウを現在の仮想デスクトップに自動移動する。
処理再開時には元の仮想デスクトップに戻す。

Usage:
    python3 monitor.py [options]

Options:
    --idle-seconds FLOAT   アイドル判定のしきい値（デフォルト: 5）
    --interval FLOAT       ポーリング間隔（デフォルト: 1.0 秒）
    --terminal NAME        ターミナルの指定 (WindowsTerminal, wezterm-gui 等)
    --return-delay FLOAT   処理再開後にウィンドウを戻すまでの遅延（デフォルト: 2.0 秒）
    --dry-run              実際のウィンドウ移動をせずにログだけ出力
"""

from __future__ import annotations

import argparse
import signal
import sys
import time
from enum import Enum, auto

from process_monitor import ProcessMonitor
from window_manager import WindowManager


class State(Enum):
    """メインコントローラーの状態"""
    SEARCHING = auto()    # Copilot プロセスを検索中
    WATCHING = auto()     # アイドル検出を監視中
    SUMMONED = auto()     # ターミナルを現在の仮想デスクトップに移動済み
    RETURNING = auto()    # ターミナルを元の仮想デスクトップに戻す猶予期間


class MonitorController:
    """メインコントローラー — 状態マシンで全体を制御"""

    def __init__(
        self,
        idle_seconds: float = 5.0,
        interval: float = 1.0,
        terminal: str | None = None,
        return_delay: float = 2.0,
        dry_run: bool = False,
    ):
        self.process_monitor = ProcessMonitor(
            idle_threshold_seconds=idle_seconds,
            cpu_delta_threshold=5,
        )
        self.window_manager = WindowManager(terminal_filter=terminal)
        self.interval = interval
        self.return_delay = return_delay
        self.dry_run = dry_run
        self.idle_seconds = idle_seconds

        self.state = State.SEARCHING
        self._running = True
        self._return_timer_start: float | None = None
        self._last_process_search: float = 0
        self._process_search_interval: float = 10.0  # プロセス再検索間隔

        signal.signal(signal.SIGINT, self._handle_signal)
        signal.signal(signal.SIGTERM, self._handle_signal)

    def _handle_signal(self, signum: int, frame) -> None:
        """シグナルハンドラー"""
        self._running = False
        self._log("シャットダウン中...")

    def _log(self, msg: str) -> None:
        """ステータスメッセージを出力"""
        state_emoji = {
            State.SEARCHING: "🔍",
            State.WATCHING: "👀",
            State.SUMMONED: "📌",
            State.RETURNING: "↩️ ",
        }
        emoji = state_emoji.get(self.state, "  ")
        timestamp = time.strftime("%H:%M:%S")
        print(f"  {emoji} [{timestamp}] {msg}", flush=True)

    def run(self) -> None:
        """メインループ"""
        self._print_header()

        while self._running:
            try:
                self._tick()
                time.sleep(self.interval)
            except KeyboardInterrupt:
                break

        # クリーンアップ：ターミナルが移動済みなら元に戻す
        if self.state in (State.SUMMONED, State.RETURNING):
            self._log("ターミナルを元の仮想デスクトップに戻しています...")
            if not self.dry_run:
                self.window_manager.restore_terminal()
        print("\n  👋 終了しました")

    def _print_header(self) -> None:
        """起動時のヘッダーを表示"""
        print()
        print("  ╔═══════════════════════════════════════════╗")
        print("  ║   🖥️  Copilot Window Monitor              ║")
        print("  ╠═══════════════════════════════════════════╣")
        print(f"  ║  アイドル検出:  {self.idle_seconds:>5.1f} 秒                ║")
        print(f"  ║  ポーリング:    {self.interval:>5.1f} 秒                ║")
        print(f"  ║  戻り遅延:      {self.return_delay:>5.1f} 秒                ║")
        term = self.window_manager.terminal_filter or "自動検出"
        print(f"  ║  ターミナル:    {term:<20s}     ║")
        if self.dry_run:
            print("  ║  モード:        ドライラン (移動なし)     ║")
        print("  ╠═══════════════════════════════════════════╣")
        print("  ║  Ctrl+C で終了                            ║")
        print("  ╚═══════════════════════════════════════════╝")
        print()

    def _tick(self) -> None:
        """1 ポーリングサイクルの処理"""
        if self.state == State.SEARCHING:
            self._handle_searching()
        elif self.state == State.WATCHING:
            self._handle_watching()
        elif self.state == State.SUMMONED:
            self._handle_summoned()
        elif self.state == State.RETURNING:
            self._handle_returning()

    def _handle_searching(self) -> None:
        """Copilot プロセスを検索する"""
        now = time.monotonic()
        if now - self._last_process_search < self._process_search_interval:
            return

        self._last_process_search = now
        procs = self.process_monitor.find_copilot_processes()

        if procs:
            names = ", ".join(f"{p.name}(PID:{p.pid})" for p in procs[:3])
            self._log(f"Copilot プロセス検出: {names}")
            self.state = State.WATCHING
            self.process_monitor.reset()
        else:
            self._log("Copilot プロセスを探しています...")

    def _handle_watching(self) -> None:
        """アイドル状態を監視する"""
        # 定期的にプロセスリストを更新
        now = time.monotonic()
        if now - self._last_process_search >= self._process_search_interval:
            self._last_process_search = now
            procs = self.process_monitor.find_copilot_processes()
            if not procs:
                self._log("Copilot プロセスが終了しました。再検索します...")
                self.state = State.SEARCHING
                return

        cpu_state = self.process_monitor.check_state()

        if cpu_state is None:
            # サンプル不足（初回は None を返す）— 次のサイクルを待つ
            return

        if cpu_state == "idle":
            idle_dur = self.process_monitor.get_idle_duration()
            self._log(f"アイドル検出 ({idle_dur:.1f}秒) → ターミナルを現在の仮想デスクトップに移動します")
            if self.dry_run:
                self._log("[DRY RUN] ウィンドウ移動をスキップ")
                self.state = State.SUMMONED
            else:
                if self.window_manager.summon_terminal():
                    self._log("✅ ターミナルを現在の仮想デスクトップに移動しました")
                    self.state = State.SUMMONED
                else:
                    self._log("ターミナルの移動に失敗（すでに同じ仮想デスクトップ or ウィンドウ未検出）")

    def _handle_summoned(self) -> None:
        """ターミナル移動済み — 処理再開を監視"""
        # プロセスの再検索
        now = time.monotonic()
        if now - self._last_process_search >= self._process_search_interval:
            self._last_process_search = now
            procs = self.process_monitor.find_copilot_processes()
            if not procs:
                self._log("Copilot プロセスが終了しました。ターミナルを元の仮想デスクトップに戻します...")
                if not self.dry_run:
                    self.window_manager.restore_terminal()
                self.state = State.SEARCHING
                return

        cpu_state = self.process_monitor.check_state()

        if cpu_state == "active":
            self._log("処理再開を検出 → 戻り遅延を開始")
            self._return_timer_start = time.monotonic()
            self.state = State.RETURNING

    def _handle_returning(self) -> None:
        """処理再開後の猶予期間"""
        if self._return_timer_start is None:
            self.state = State.WATCHING
            return

        elapsed = time.monotonic() - self._return_timer_start

        # 猶予期間中に再びアイドルになったら移動したまま維持
        cpu_state = self.process_monitor.check_state()
        if cpu_state == "idle":
            self._log("猶予期間中に再アイドル → 移動を維持")
            self._return_timer_start = None
            self.state = State.SUMMONED
            return

        if elapsed >= self.return_delay:
            self._log("ターミナルを元の仮想デスクトップに戻します")
            if self.dry_run:
                self._log("[DRY RUN] 復元をスキップ")
            else:
                if self.window_manager.restore_terminal():
                    self._log("✅ ターミナルを元の仮想デスクトップに戻しました")
                else:
                    self._log("⚠️  ターミナルの復元に失敗")
            self._return_timer_start = None
            self.process_monitor.reset()
            self.state = State.WATCHING


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Copilot Window Monitor — WSL でCopilot のアイドル検出とターミナル自動移動",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--idle-seconds",
        type=float,
        default=5.0,
        help="アイドル判定のしきい値（秒）（デフォルト: 5.0）",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=1.0,
        help="ポーリング間隔（秒）（デフォルト: 1.0）",
    )
    parser.add_argument(
        "--terminal",
        type=str,
        default=None,
        help="ターミナルの指定 (WindowsTerminal, wezterm 等)",
    )
    parser.add_argument(
        "--return-delay",
        type=float,
        default=2.0,
        help="処理再開後にウィンドウを戻すまでの遅延（秒）（デフォルト: 2.0）",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="実際のウィンドウ移動をせずにログだけ出力",
    )

    args = parser.parse_args()

    controller = MonitorController(
        idle_seconds=args.idle_seconds,
        interval=args.interval,
        terminal=args.terminal,
        return_delay=args.return_delay,
        dry_run=args.dry_run,
    )
    controller.run()


if __name__ == "__main__":
    main()
