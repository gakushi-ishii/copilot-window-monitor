"""
process_monitor.py - Copilot プロセスの CPU 使用率を監視し idle/active 状態を判定する

/proc/PID/stat から utime + stime を読み取り、サンプリング間隔ごとの
CPU 時間差分でアイドル判定を行う。
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


@dataclass
class CpuSample:
    """CPU 使用率のスナップショット"""
    timestamp: float
    total_cpu_ticks: int  # utime + stime の合計


@dataclass
class ProcessInfo:
    """検出された Copilot プロセス情報"""
    pid: int
    name: str
    cmdline: str


class ProcessMonitor:
    """Copilot プロセスの CPU 使用率を監視するクラス"""

    # /proc/PID/stat のフィールド位置 (0-indexed)
    # field 13 = utime, field 14 = stime
    UTIME_INDEX = 13
    STIME_INDEX = 14

    def __init__(self, idle_threshold_seconds: float = 5.0, cpu_delta_threshold: int = 5):
        """
        Args:
            idle_threshold_seconds: この秒数以上 CPU が低活動ならアイドルと判定
            cpu_delta_threshold: 1 サンプリング間隔あたりのCPU ticks 差分がこの値以下ならアイドル
        """
        self.idle_threshold_seconds = idle_threshold_seconds
        self.cpu_delta_threshold = cpu_delta_threshold

        self._copilot_pids: list[int] = []
        self._last_sample: Optional[CpuSample] = None
        self._idle_start: Optional[float] = None
        self._clock_ticks_per_sec = os.sysconf("SC_CLK_TCK")

    def find_copilot_processes(self) -> list[ProcessInfo]:
        """現在実行中の copilot プロセスを検索する"""
        results: list[ProcessInfo] = []
        proc_path = Path("/proc")

        for entry in proc_path.iterdir():
            if not entry.name.isdigit():
                continue
            pid = int(entry.name)
            try:
                cmdline_path = entry / "cmdline"
                cmdline = cmdline_path.read_text().replace("\x00", " ").strip()
                comm_path = entry / "comm"
                comm = comm_path.read_text().strip()

                if self._is_copilot_process(comm, cmdline):
                    results.append(ProcessInfo(pid=pid, name=comm, cmdline=cmdline))
            except (PermissionError, FileNotFoundError, ProcessLookupError):
                continue

        self._copilot_pids = [p.pid for p in results]
        return results

    def _is_copilot_process(self, comm: str, cmdline: str) -> bool:
        """copilot 関連プロセスかどうか判定"""
        if "copilot" in comm.lower():
            return True
        # node で copilot を実行しているケース
        if comm in ("node", "node.exe") and "copilot" in cmdline.lower():
            return True
        return False

    def read_cpu_ticks(self, pid: int) -> Optional[int]:
        """指定 PID の CPU ticks (utime + stime) を /proc/PID/stat から読み取る"""
        try:
            stat_path = Path(f"/proc/{pid}/stat")
            stat_content = stat_path.read_text()

            # comm フィールドは括弧で囲まれている: pid (comm) state ...
            # 括弧の中にスペースが含まれる可能性があるので、最後の ) 以降を分割
            close_paren = stat_content.rfind(")")
            if close_paren == -1:
                return None

            fields_after_comm = stat_content[close_paren + 2:].split()
            # fields_after_comm[0] = state (index 2 in full stat)
            # utime = index 13 in full stat → offset 11 in fields_after_comm
            # stime = index 14 in full stat → offset 12 in fields_after_comm
            utime = int(fields_after_comm[11])
            stime = int(fields_after_comm[12])
            return utime + stime
        except (FileNotFoundError, ProcessLookupError, IndexError, ValueError):
            return None

    def sample_total_cpu(self) -> Optional[CpuSample]:
        """全 copilot プロセスの合計 CPU ticks をサンプリング"""
        if not self._copilot_pids:
            return None

        total = 0
        alive_pids = []
        for pid in self._copilot_pids:
            ticks = self.read_cpu_ticks(pid)
            if ticks is not None:
                total += ticks
                alive_pids.append(pid)

        self._copilot_pids = alive_pids

        if not alive_pids:
            return None

        return CpuSample(timestamp=time.monotonic(), total_cpu_ticks=total)

    def check_state(self) -> Optional[str]:
        """
        CPU 状態を判定する。

        Returns:
            "idle" - アイドル状態（しきい値を超えて低活動）
            "active" - アクティブ状態
            None - 判定不能（サンプル不足またはプロセスなし）
        """
        current = self.sample_total_cpu()
        if current is None:
            self._last_sample = None
            self._idle_start = None
            return None

        if self._last_sample is None:
            self._last_sample = current
            return None

        # CPU ticks の差分を計算
        delta_ticks = current.total_cpu_ticks - self._last_sample.total_cpu_ticks
        delta_time = current.timestamp - self._last_sample.timestamp
        self._last_sample = current

        is_low_activity = delta_ticks <= self.cpu_delta_threshold

        now = time.monotonic()

        if is_low_activity:
            if self._idle_start is None:
                self._idle_start = now
            idle_duration = now - self._idle_start
            if idle_duration >= self.idle_threshold_seconds:
                return "idle"
            return "active"  # まだしきい値に達していない
        else:
            self._idle_start = None
            return "active"

    def get_idle_duration(self) -> float:
        """現在のアイドル継続時間（秒）を返す"""
        if self._idle_start is None:
            return 0.0
        return time.monotonic() - self._idle_start

    def reset(self):
        """状態をリセットする"""
        self._last_sample = None
        self._idle_start = None
