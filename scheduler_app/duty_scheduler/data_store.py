"""数据存储层 - 管理人员、班次规则、历史记录等数据"""

import json
import logging
from pathlib import Path
from typing import Optional
from datetime import date

logger = logging.getLogger(__name__)


class PersonnelManager:
    """人员管理器"""

    def __init__(self, data_file: Path):
        self.data_file = data_file
        self.persons: list[dict] = []
        self.load()

    def load(self):
        """从文件加载人员数据"""
        if self.data_file.exists():
            try:
                with open(self.data_file, 'r', encoding='utf-8') as f:
                    self.persons = json.load(f)
                logger.info(f"已加载 {len(self.persons)} 个人员")
            except Exception as e:
                logger.error(f"加载人员数据失败: {e}")
                self.persons = []
        else:
            self.persons = []

    def save(self):
        """保存人员数据到文件"""
        try:
            self.data_file.parent.mkdir(parents=True, exist_ok=True)
            with open(self.data_file, 'w', encoding='utf-8') as f:
                json.dump(self.persons, f, ensure_ascii=False, indent=2)
            logger.info(f"已保存 {len(self.persons)} 个人员")
        except Exception as e:
            logger.error(f"保存人员数据失败: {e}")

    def add(self, person: dict):
        """添加人员"""
        self.persons.append(person)
        self.save()

    def update(self, person_id: str, updates: dict):
        """更新人员信息"""
        for p in self.persons:
            if p["id"] == person_id:
                p.update(updates)
                self.save()
                return True
        return False

    def delete(self, person_id: str):
        """删除人员"""
        self.persons = [p for p in self.persons if p["id"] != person_id]
        self.save()

    def get(self, person_id: str) -> Optional[dict]:
        """获取指定人员"""
        for p in self.persons:
            if p["id"] == person_id:
                return p
        return None

    def active_persons(self) -> list[dict]:
        """获取所有在职人员"""
        return [p for p in self.persons if p.get("active", True)]


class DataStore:
    """数据存储中心"""

    def __init__(self, data_dir: Path = None):
        if data_dir is None:
            data_dir = Path("data")
        self.data_dir = data_dir
        self.data_dir.mkdir(parents=True, exist_ok=True)

        # 人员管理
        self.personnel = PersonnelManager(self.data_dir / "personnel.json")

    def get_history_file(self) -> Path:
        """获取历史排班文件路径"""
        return self.data_dir / "schedule_history.json"

    def load_history(self) -> list[dict]:
        """加载历史排班记录"""
        file = self.get_history_file()
        if file.exists():
            try:
                with open(file, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except Exception as e:
                logger.error(f"加载历史记录失败: {e}")
        return []

    def save_history(self, history: list[dict]):
        """保存历史排班记录"""
        try:
            with open(self.get_history_file(), 'w', encoding='utf-8') as f:
                json.dump(history, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.error(f"保存历史记录失败: {e}")
