"""
数据层：JSON读写、人员管理、历史计数、排班记录
所有JSON文件存放在exe同目录（或开发时的工作目录）
"""

import json
import shutil
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional

# ── 路径 ──────────────────────────────────────────────────────────────────────
def _data_dir() -> Path:
    """返回数据目录（exe同目录或开发时cwd）"""
    import sys
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path.cwd()


def _path(filename: str) -> Path:
    return _data_dir() / filename


def _backup(filename: str):
    """写入前备份，保留最近5个版本"""
    p = _path(filename)
    if not p.exists():
        return
    backup_dir = _data_dir() / "backups"
    backup_dir.mkdir(exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    shutil.copy2(p, backup_dir / f"{filename}.{ts}.bak")
    # 只保留最近5个备份
    baks = sorted(backup_dir.glob(f"{filename}.*.bak"))
    for old in baks[:-5]:
        old.unlink()


def _load(filename: str, default) -> any:
    p = _path(filename)
    if not p.exists():
        return default
    with open(p, "r", encoding="utf-8") as f:
        return json.load(f)


def _save(filename: str, data: any):
    _backup(filename)
    with open(_path(filename), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


# ── 常量 ──────────────────────────────────────────────────────────────────────
TAGS = {
    "female":       "女性",
    "weekend_work": "周末加班",
    "weekend_home": "周末探亲",
    "newcomer":     "新人",
    "excluded":     "排除人员",
}

CONFLICTING_TAG_PAIRS = [
    ("weekend_work", "weekend_home"),
]

HARD_TAGS = {"female", "newcomer", "excluded"}


# ── 人员管理 ──────────────────────────────────────────────────────────────────
class PersonnelManager:
    FILE = "personnel.json"

    def __init__(self):
        self._data: list[dict] = _load(self.FILE, [])

    def all(self) -> list[dict]:
        return [p for p in self._data if not self._is_excluded(p)]

    def all_including_excluded(self) -> list[dict]:
        return list(self._data)

    def active_persons(self) -> list[dict]:
        """参与排班的人员（排除'排除人员'标签）"""
        return [p for p in self._data if "excluded" not in p.get("tags", [])]

    def get(self, person_id: str) -> Optional[dict]:
        for p in self._data:
            if p["id"] == person_id:
                return p
        return None

    def add(self, name: str, tags: list[str]) -> tuple[bool, str]:
        """添加人员，返回(成功, 消息)"""
        ok, msg = self._validate_tags(tags)
        if not ok:
            return False, msg
        person = {
            "id": str(uuid.uuid4()),
            "name": name,
            "tags": tags,
        }
        self._data.append(person)
        self._save()
        return True, "添加成功"

    def update(self, person_id: str, name: str, tags: list[str]) -> tuple[bool, str]:
        ok, msg = self._validate_tags(tags)
        if not ok:
            return False, msg
        for p in self._data:
            if p["id"] == person_id:
                p["name"] = name
                p["tags"] = tags
                self._save()
                return True, "更新成功"
        return False, "未找到该人员"

    def remove(self, person_id: str) -> tuple[bool, str]:
        before = len(self._data)
        self._data = [p for p in self._data if p["id"] != person_id]
        if len(self._data) < before:
            self._save()
            return True, "删除成功"
        return False, "未找到该人员"

    def validate_all_tags(self) -> list[str]:
        """检查所有人员的标签冲突，返回警告列表"""
        warnings = []
        for p in self._data:
            tags = p.get("tags", [])
            # 女性+新人：特殊处理，不报错，但提示
            if "female" in tags and "newcomer" in tags:
                warnings.append(
                    f"[提示] {p['name']}：女性+新人，每月排1~2个工作日白班，夜班要求豁免"
                )
            for t1, t2 in CONFLICTING_TAG_PAIRS:
                if t1 in tags and t2 in tags:
                    warnings.append(
                        f"[警告] {p['name']}：{TAGS[t1]} 与 {TAGS[t2]} 冲突，"
                        f"两个软规则均忽略，按普通人处理"
                    )
        return warnings

    def _validate_tags(self, tags: list[str]) -> tuple[bool, str]:
        for t1, t2 in CONFLICTING_TAG_PAIRS:
            if t1 in tags and t2 in tags:
                return False, f"标签冲突：{TAGS[t1]} 与 {TAGS[t2]} 不能同时存在，请修正后重试"
        return True, ""

    def _is_excluded(self, p: dict) -> bool:
        return "excluded" in p.get("tags", [])

    def _save(self):
        _save(self.FILE, self._data)


# ── 月度计数 ──────────────────────────────────────────────────────────────────
class MonthlyCountManager:
    FILE = "monthly_count.json"

    def __init__(self):
        self._data: list[dict] = _load(self.FILE, [])

    def get(self, person_id: str, year: int, month: int) -> dict:
        for r in self._data:
            if r["person_id"] == person_id and r["year"] == year and r["month"] == month:
                return r
        return {
            "person_id": person_id,
            "year": year,
            "month": month,
            "day_shifts": 0,
            "night_shifts": 0,
            "is_virtual": False,
        }

    def set(self, person_id: str, year: int, month: int,
            day_shifts: int, night_shifts: int, is_virtual: bool = False):
        for r in self._data:
            if r["person_id"] == person_id and r["year"] == year and r["month"] == month:
                r["day_shifts"] = day_shifts
                r["night_shifts"] = night_shifts
                r["is_virtual"] = is_virtual
                self._save()
                return
        self._data.append({
            "person_id": person_id,
            "year": year,
            "month": month,
            "day_shifts": day_shifts,
            "night_shifts": night_shifts,
            "is_virtual": is_virtual,
        })
        self._save()

    def increment(self, person_id: str, year: int, month: int,
                  day: int = 0, night: int = 0):
        r = self.get(person_id, year, month)
        self.set(
            person_id, year, month,
            r["day_shifts"] + day,
            r["night_shifts"] + night,
            r["is_virtual"],
        )

    def month_summary(self, year: int, month: int) -> list[dict]:
        return [r for r in self._data if r["year"] == year and r["month"] == month]

    def _save(self):
        _save(self.FILE, self._data)


# ── 历史计数 ──────────────────────────────────────────────────────────────────
class HistoryCountManager:
    FILE = "history_count.json"

    def __init__(self):
        self._data: list[dict] = _load(self.FILE, [])

    def get(self, person_id: str) -> dict:
        for r in self._data:
            if r["person_id"] == person_id:
                return r
        return {
            "person_id": person_id,
            "total_day_shifts": 0,
            "total_night_shifts": 0,
            "virtual_day_shifts": 0,
        }

    def add(self, person_id: str, day: int = 0, night: int = 0, virtual: int = 0):
        r = self.get(person_id)
        self._upsert({
            "person_id": person_id,
            "total_day_shifts": r["total_day_shifts"] + day,
            "total_night_shifts": r["total_night_shifts"] + night,
            "virtual_day_shifts": r["virtual_day_shifts"] + virtual,
        })

    def _upsert(self, record: dict):
        for i, r in enumerate(self._data):
            if r["person_id"] == record["person_id"]:
                self._data[i] = record
                self._save()
                return
        self._data.append(record)
        self._save()

    def all(self) -> list[dict]:
        return list(self._data)

    def _save(self):
        _save(self.FILE, self._data)


# ── 补齐记录 ──────────────────────────────────────────────────────────────────
class MakeupRecordManager:
    FILE = "makeup_record.json"

    def __init__(self):
        self._data: list[dict] = _load(self.FILE, [])

    def add(self, person_id: str, owed_year: int, owed_month: int, owed_count: int = 1):
        self._data.append({
            "person_id": person_id,
            "owed_year": owed_year,
            "owed_month": owed_month,
            "owed_count": owed_count,
        })
        self._save()

    def get_pending(self, person_id: str) -> list[dict]:
        return [r for r in self._data if r["person_id"] == person_id]

    def clear(self, person_id: str, owed_year: int, owed_month: int):
        self._data = [
            r for r in self._data
            if not (r["person_id"] == person_id
                    and r["owed_year"] == owed_year
                    and r["owed_month"] == owed_month)
        ]
        self._save()

    def _save(self):
        _save(self.FILE, self._data)


# ── 排班记录 ──────────────────────────────────────────────────────────────────
class ScheduleManager:
    """当前月排班表，同时保存历史月份"""
    FILE = "schedule.json"

    def __init__(self):
        self._data: list[dict] = _load(self.FILE, [])

    def get_month(self, year: int, month: int) -> list[dict]:
        return [
            r for r in self._data
            if r["year"] == year and r["month"] == month
        ]

    def upsert_slot(self, year: int, month: int, date_str: str,
                    weekday: str, shift_type: str,
                    day_person_id: Optional[str] = None,
                    night_person_id: Optional[str] = None,
                    day_note: str = "",
                    night_note: str = "",
                    is_manual: bool = False):
        for r in self._data:
            if r["date"] == date_str:
                r["day_person_id"] = day_person_id
                r["night_person_id"] = night_person_id
                r["day_note"] = day_note
                r["night_note"] = night_note
                r["is_manual"] = is_manual
                self._save()
                return
        self._data.append({
            "year": year,
            "month": month,
            "date": date_str,
            "weekday": weekday,
            "shift_type": shift_type,
            "day_person_id": day_person_id,
            "night_person_id": night_person_id,
            "day_note": day_note,
            "night_note": night_note,
            "is_manual": is_manual,
        })
        self._save()

    def clear_month(self, year: int, month: int):
        self._data = [
            r for r in self._data
            if not (r["year"] == year and r["month"] == month)
        ]
        self._save()

    def get_last_shifts_before(self, person_id: str, before_date_str: str,
                                limit: int = 5) -> list[dict]:
        """获取某人在指定日期之前的最近几个班次（用于144小时检查）"""
        from datetime import date
        cutoff = date.fromisoformat(before_date_str)
        shifts = []
        for r in self._data:
            d = date.fromisoformat(r["date"])
            if d >= cutoff:
                continue
            if r.get("day_person_id") == person_id:
                shifts.append({"date": r["date"], "type": "day", "is_manual": r.get("is_manual", False)})
            if r.get("night_person_id") == person_id:
                shifts.append({"date": r["date"], "type": "night", "is_manual": r.get("is_manual", False)})
        shifts.sort(key=lambda x: x["date"], reverse=True)
        return shifts[:limit]

    def _save(self):
        _save(self.FILE, self._data)


# ── 上月末班次（首次使用导入口）────────────────────────────────────────────────
class PrevMonthShiftManager:
    """仅用于144小时计算，不计入历史总数"""
    FILE = "prev_month_shifts.json"

    def __init__(self):
        self._data: list[dict] = _load(self.FILE, [])

    def set_shifts(self, shifts: list[dict]):
        """shifts: [{"person_id": ..., "date": "YYYY-MM-DD", "type": "day"|"night"}]"""
        self._data = shifts
        _save(self.FILE, self._data)

    def get_all(self) -> list[dict]:
        return list(self._data)


# ── 统一入口 ──────────────────────────────────────────────────────────────────
class DataStore:
    """所有数据管理器的统一入口"""
    def __init__(self):
        self.personnel = PersonnelManager()
        self.monthly = MonthlyCountManager()
        self.history = HistoryCountManager()
        self.makeup = MakeupRecordManager()
        self.schedule = ScheduleManager()
        self.prev_shifts = PrevMonthShiftManager()

    def rollback(self, filename: str) -> tuple[bool, str]:
        """回滚到上一个备份版本"""
        backup_dir = _data_dir() / "backups"
        baks = sorted(backup_dir.glob(f"{filename}.*.bak"))
        if not baks:
            return False, f"没有找到 {filename} 的备份"
        latest = baks[-1]
        shutil.copy2(latest, _path(filename))
        latest.unlink()
        return True, f"已回滚到 {latest.name}"
