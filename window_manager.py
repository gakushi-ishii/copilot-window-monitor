"""
window_manager.py - C# ヘルパー経由で仮想デスクトップ間のウィンドウ移動を行う

VDesktopHelper.exe を WSL から呼び出し、ターミナルウィンドウの
仮想デスクトップ間移動・復元を制御する。
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


@dataclass
class TerminalWindow:
    """検出されたターミナルウィンドウ情報"""
    hwnd: int
    title: str
    process_name: str
    desktop_id: str
    on_current_desktop: bool


class WindowManager:
    """C# ヘルパー経由で仮想デスクトップのウィンドウ操作を行うクラス"""

    def __init__(self, terminal_filter: Optional[str] = None, helper_path: Optional[str] = None):
        """
        Args:
            terminal_filter: 特定のターミナルのみ対象にする場合の名前 (例: "wezterm-gui")
            helper_path: VDesktopHelper.exe のパス（省略時は自動検出）
        """
        self.terminal_filter = terminal_filter
        self._helper_path = helper_path or self._find_helper()
        self._original_desktop_id: Optional[str] = None
        self._terminal_hwnd: Optional[int] = None

    def _find_helper(self) -> str:
        """VDesktopHelper.exe のパスを自動検出"""
        # スクリプトと同じディレクトリの bin/ を確認
        script_dir = Path(__file__).parent
        candidates = [
            script_dir / "bin" / "VDesktopHelper.exe",
            script_dir / "VDesktopHelper.exe",
        ]
        for path in candidates:
            if path.exists():
                return str(path)
        raise FileNotFoundError(
            "VDesktopHelper.exe が見つかりません。"
            "'cd vdesktop-helper && dotnet publish -c Release -o ../bin' を実行してください。"
        )

    def _run_helper(self, *args: str, timeout: float = 10.0) -> Optional[dict | list]:
        """C# ヘルパーを実行して JSON 結果を返す"""
        cmd = [self._helper_path] + list(args)
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                timeout=timeout,
            )
            if result.returncode == 0:
                stdout = result.stdout.decode("utf-8", errors="replace").strip()
                # WSL interop でパスが出力の先頭に付くことがある — JSON 部分だけ抽出
                json_start = stdout.find("[")
                if json_start == -1:
                    json_start = stdout.find("{")
                if json_start >= 0:
                    return json.loads(stdout[json_start:])
            return None
        except (subprocess.TimeoutExpired, FileNotFoundError, OSError, json.JSONDecodeError):
            return None

    def find_terminal_windows(self) -> list[TerminalWindow]:
        """ターミナルウィンドウを検出する"""
        args = ["list-terminals"]
        if self.terminal_filter:
            args += ["--filter", self.terminal_filter]

        data = self._run_helper(*args)
        if not data or not isinstance(data, list):
            return []

        return [
            TerminalWindow(
                hwnd=int(d["hwnd"]),
                title=str(d.get("title", "")),
                process_name=str(d["process_name"]),
                desktop_id=str(d["desktop_id"]),
                on_current_desktop=bool(d["on_current_desktop"]),
            )
            for d in data
        ]

    def is_on_current_desktop(self, hwnd: int) -> bool:
        """ウィンドウが現在の仮想デスクトップにあるか確認"""
        data = self._run_helper("check-current", str(hwnd))
        if data and isinstance(data, dict):
            return bool(data.get("on_current_desktop", False))
        return False

    def summon_terminal(self) -> bool:
        """ターミナルウィンドウを現在の仮想デスクトップに移動する"""
        terminals = self.find_terminal_windows()
        if not terminals:
            return False

        # 現在のデスクトップにないターミナルを優先
        target = None
        for t in terminals:
            if not t.on_current_desktop:
                target = t
                break

        if target is None:
            # すべて現在のデスクトップにある → 移動不要だが、追跡のため最初のターミナルを記録
            # これにより、すでに正しい位置にあるターミナルも監視対象にできる
            target = terminals[0]
            self._terminal_hwnd = target.hwnd
            self._original_desktop_id = target.desktop_id
            return True  # 移動は不要だが、ターミナルは利用可能

        self._terminal_hwnd = target.hwnd
        self._original_desktop_id = target.desktop_id

        data = self._run_helper("move-to-current", str(target.hwnd))
        if data and isinstance(data, dict):
            return bool(data.get("success", False))
        return False

    def restore_terminal(self) -> bool:
        """ターミナルウィンドウを元の仮想デスクトップに戻す"""
        if self._terminal_hwnd is None or self._original_desktop_id is None:
            return False

        data = self._run_helper(
            "move-to-desktop",
            str(self._terminal_hwnd),
            self._original_desktop_id,
        )

        success = data is not None and isinstance(data, dict) and bool(data.get("success", False))
        if success:
            self._terminal_hwnd = None
            self._original_desktop_id = None
        return success
