from __future__ import annotations

import logging
from datetime import date
from typing import Optional

from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QTableWidget, QTableWidgetItem,
    QHeaderView, QLabel
)
from PyQt5.QtCore import Qt

logger = logging.getLogger(__name__)


class StatsPanel(QWidget):
    """统计面板：显示每人排班次数、工作量等"""

    def __init__(self, store, parent=None):
        self.store = store
        super().__init__(parent)
        self.setup_ui()

    def setup_ui(self):
        layout = QVBoxLayout(self)

        # 标题
        title = QLabel("统计信息")
        title.setStyleSheet("font-size: 14px; font-weight: bold;")
        layout.addWidget(title)

        # 统计表格
        self.table = QTableWidget()
        self.table.setColumnCount(4)
        self.table.setHorizontalHeaderLabels(["姓名", "白班次数", "夜班次数", "总次数"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        layout.addWidget(self.table)

    def update_stats(self, slots: list):
        """根据排班结果更新统计"""
        stats = {}
        
        for slot in slots:
            if not slot.assigned_person_id:
                continue
            
            pid = slot.assigned_person_id
            if pid not in stats:
                stats[pid] = {"name": "", "day": 0, "night": 0}
            
            if slot.is_night:
                stats[pid]["night"] += 1
            else:
                stats[pid]["day"] += 1

        # 填充表格
        self.table.setRowCount(len(stats))
        for i, (pid, data) in enumerate(stats.items()):
            self.table.setItem(i, 0, QTableWidgetItem(data["name"]))
            self.table.setItem(i, 1, QTableWidgetItem(str(data["day"])))
            self.table.setItem(i, 2, QTableWidgetItem(str(data["night"])))
            total = data["day"] + data["night"]
            self.table.setItem(i, 3, QTableWidgetItem(str(total)))
