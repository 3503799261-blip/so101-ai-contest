"""Local recording of manually guided encoder poses."""

import json
from pathlib import Path
from time import monotonic

from motion import MotionError


class Recordings:
    INTERVAL = .35
    FRAME_LIMIT = 60

    def __init__(self, path):
        self.path = Path(path)
        self.pending = None
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            self.saved = saved if isinstance(saved, dict) else {}
        except (ValueError, OSError):
            self.saved = {}

    def entries(self, scope):
        tracks = self.saved.get(scope, {})
        return tracks if isinstance(tracks, dict) else {}

    def names(self, scope):
        return list(self.entries(scope))

    def begin(self, name, position):
        if self.pending:
            raise MotionError("已在录制，请先完成当前动作。")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 32 or not name.strip().isprintable():
            raise MotionError("录制名称需要 1–32 个可显示字符。")
        now = monotonic()
        self.pending = {"name": name.strip(), "start": now, "last": now, "frames": [(0.0, position)]}

    def sample(self, position, force=False):
        item = self.pending
        if not item or len(item["frames"]) >= self.FRAME_LIMIT:
            return
        now = monotonic()
        if (force or now - item["last"] >= self.INTERVAL) and position != item["frames"][-1][1]:
            item["frames"].append((round(now - item["start"], 3), position))
            item["last"] = now

    def finish(self, scope, position):
        if not self.pending:
            raise MotionError("请先开始录制。")
        self.sample(position, force=True)
        name, frames = self.pending["name"], self.pending["frames"]
        if len(frames) < 2:
            self.pending = None
            raise MotionError("录制中没有观察到位置变化。")
        current = self.entries(scope)
        if name not in current and len(current) >= 16:
            raise MotionError("该设备最多保存 16 条录制。")
        updated = {**self.saved, scope: {**current, name: frames}}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(updated, ensure_ascii=False), encoding="utf-8")
        temporary.replace(self.path)
        self.saved = updated
        self.pending = None

    def waypoints(self, scope, name):
        rows = self.entries(scope).get(name) if isinstance(name, str) else None
        if not isinstance(rows, list) or not 2 <= len(rows) <= self.FRAME_LIMIT:
            raise MotionError("录制不存在或数据无效。")
        if any(not isinstance(row, (tuple, list)) or len(row) != 2 for row in rows):
            raise MotionError("录制格式无效。")
        return tuple(row[1] for row in rows)
