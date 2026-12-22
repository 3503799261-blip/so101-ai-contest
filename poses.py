"""Store operator-confirmed poses by device profile in the local data directory."""

import json
from pathlib import Path
from threading import RLock

from motion import MotionError


class Poses:
    def __init__(self, path):
        self.path = Path(path)
        self.lock = RLock()
        try:
            stored = json.loads(self.path.read_text(encoding="utf-8"))
            self.items = stored if isinstance(stored, dict) else {}
        except (OSError, ValueError):
            self.items = {}

    def list(self, profile):
        with self.lock:
            current = self.items.get(profile, {})
            return dict(current) if isinstance(current, dict) else {}

    def save(self, profile, name, positions):
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 32 or not name.strip().isprintable():
            raise MotionError("预设名需要 1–32 个可显示字符。")
        name = name.strip()
        with self.lock:
            current = self.list(profile)
            if name not in current and len(current) >= 24:
                raise MotionError("该设备的自定义预设已达到 24 个。")
            current[name] = positions
            updated = {**self.items, profile: current}
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_suffix(".tmp")
            temp.write_text(json.dumps(updated, ensure_ascii=False, indent=2), encoding="utf-8")
            temp.replace(self.path)
            self.items = updated
        return name
