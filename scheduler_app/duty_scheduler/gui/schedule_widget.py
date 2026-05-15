from __future__ import annotations

import logging
from typing import Optional

from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QTableWidget, QTableWidgetItem,
    QPushButton, QComboBox, QLabel, QHeaderView, QMessageBox
)
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QColor

from scheduler import ShiftSlot
from data_store import DataStore

logger = logging.getLogger(__name__)


class ScheduleWidget(QWidget):
    """排班结果展示与手动编辑面板。"""

    schedule_changed = pyqtSignal()

    def __init__(self, store: DataStore, parent=None):
        super().__init__(parent)
        self.store = store
        self.slots: list[ShiftSlot] = []

        # 顶部工具栏
        toolbar = QHBoxLayout()
        toolbar.addWidget(QLabel("排班结果："))
        toolbar.addStretch()

        self.btn_export = QPushButton("导出Excel")
        self.btn_export.clicked.connect(self._on_export)
        toolbar.addWidget(self.btn_export)

        # 表格
        self.table = QTableWidget()
        self.table.setColumnCount(5)
        self.table.setHorizontalHeaderLabels(["日期", "星期", "班次类型", "值班人", "备注"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.cellClicked.connect(self._on_cell_clicked)

        # 布局
        layout = QVBoxLayout(self)
        layout.addLayout(toolbar)
        layout.addWidget(self.table)

    # 公开接口

    def load_schedule(self, slots: list[ShiftSlot]):
        """加载排班结果到表格。"""
        self.slots = slots
        self.table.setRowCount(len(slots))

        for i, slot in enumerate(slots):
            date_str = slot.date.strftime("%Y-%m-%d")

            # 日期
            item_date = QTableWidgetItem(date_str)
            item_date.setFlags(item_date.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(i, 0, item_date)

            # 星期
            item_weekday = QTableWidgetItem(slot.weekday_cn)
            item_weekday.setFlags(item_weekday.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(i, 1, item_weekday)

            # 班次类型
            item_type = QTableWidgetItem(slot.shift_type)
            item_type.setFlags(item_type.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(i, 2, item_type)

            # 值班人
            person_name = self._get_person_name(slot.assigned_person_id)
            item_person = QTableWidgetItem(person_name)
            if slot.is_manual:
                item_person.setBackground(QColor(100, 150, 255, 80))
            self.table.setItem(i, 3, item_person)

            # 备注
            item_note = QTableWidgetItem(slot.note)
            self.table.setItem(i, 4, item_note)

        logger.info(f"已加载 {len(slots)} 个班次")

    def get_manual_slots(self) -> list[ShiftSlot]:
        """返回所有手动指定的班次。"""
        return [s for s in self.slots if s.is_manual]

    # 私有方法

    def _on_cell_clicked(self, row: int, col: int):
        """点击值班人列时弹出下拉框。"""
        if col != 3:
            return

        slot = self.slots[row]
        persons = self.store.personnel.active_persons()

        combo = QComboBox()
        combo.addItem("未分配", None)
        for p in persons:
            combo.addItem(p["name"], p["id"])

        if slot.assigned_person_id:
            idx = combo.findData(slot.assigned_person_id)
            if idx >= 0:
                combo.setCurrentIndex(idx)

        def on_changed(index):
            pid = combo.itemData(index)
            slot.assigned_person_id = pid
            slot.is_manual = True
            person_name = self._get_person_name(pid)
            item = QTableWidgetItem(person_name)
            item.setBackground(QColor(100, 150, 255, 80))
            self.table.setItem(row, 3, item)
            self.table.removeCellWidget(row, 3)
            self.schedule_changed.emit()

        combo.currentIndexChanged.connect(on_changed)
        self.table.setCellWidget(row, 3, combo)
        combo.showPopup()

    def _get_person_name(self, pid: Optional[str]) -> str:
        """根据ID获取姓名。"""
        if pid is None:
            return "未分配"
        p = self.store.personnel.get(pid)
        return p["name"] if p else f"未知({pid})"

    def _on_export(self):
        """导出Excel（TODO）。"""
        QMessageBox.information(self, "提示", "导出功能开发中...")
