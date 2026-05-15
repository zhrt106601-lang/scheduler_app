from __future__ import annotations
from datetime import date
from typing import Optional
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QTableWidget, QTableWidgetItem,
    QHeaderView, QMenu, QAction, QInputDialog, QAbstractItemView, QLabel, QShortcut
)
from PyQt5.QtCore import Qt, pyqtSignal, QPoint
from PyQt5.QtGui import QColor, QKeySequence
from data_manager import DataStore
from date_utils import get_shift_type, get_weekday_cn, month_dates, shift_start_time, shift_end_time, MIN_GAP_HOURS
from scheduler import ShiftSlot

COL_DATE, COL_WEEKDAY, COL_DAY_PERSON, COL_DAY_NOTE, COL_NIGHT_PERSON, COL_NIGHT_NOTE = range(6)
HEADERS = ["\u65e5\u671f", "\u661f\u671f", "\u767d\u73ed", "\u767d\u73ed\u5907\u6ce8", "\u591c\u73ed", "\u591c\u73ed\u5907\u6ce8"]
COLOR_HOLIDAY = QColor("#fce4ec")
COLOR_WEEKEND = QColor("#e8f5e9")
COLOR_WORKDAY = QColor("#ffffff")
COLOR_CONFLICT = QColor("#ffcdd2")


class LogWidget(QWidget):
    slot_changed = pyqtSignal()

    def __init__(self, store: DataStore, parent=None):
        super().__init__(parent)
        self.store = store
        self.year = 2026
        self.month = 6
        self._slots: list[ShiftSlot] = []
        self._undo_stack: list[list[ShiftSlot]] = []
        self._redo_stack: list[list[ShiftSlot]] = []
        self._init_ui()

    def _init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.hint_label = QLabel("")
        self.hint_label.setStyleSheet("background:#fff3cd;padding:4px;border-radius:3px;")
        self.hint_label.hide()
        layout.addWidget(self.hint_label)

        self.table = QTableWidget()
        self.table.setColumnCount(len(HEADERS))
        self.table.setHorizontalHeaderLabels(HEADERS)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._context_menu)
        self.table.itemChanged.connect(self._on_item_changed)
        self.table.itemDoubleClicked.connect(self._on_double_click)
        layout.addWidget(self.table)

        QShortcut(QKeySequence("Ctrl+Z"), self, self.undo)
        QShortcut(QKeySequence("Ctrl+Y"), self, self.redo)

    def load_month(self, year: int, month: int, slots: list[ShiftSlot]):
        self.year = year
        self.month = month
        self._slots = [self._copy(s) for s in slots]
        self._undo_stack.clear()
        self._redo_stack.clear()
        self._render()

    def get_slots(self) -> list[ShiftSlot]:
        return [self._copy(s) for s in self._slots]

    def undo(self):
        if not self._undo_stack:
            return
        self._redo_stack.append([self._copy(s) for s in self._slots])
        self._slots = self._undo_stack.pop()
        self._render()

    def redo(self):
        if not self._redo_stack:
            return
        self._undo_stack.append([self._copy(s) for s in self._slots])
        self._slots = self._redo_stack.pop()
        self._render()

    def _render(self):
        self.table.blockSignals(True)
        dates = month_dates(self.year, self.month)
        self.table.setRowCount(len(dates))
        slot_map = {(s.date, s.is_night): s for s in self._slots}
        conflicts = self._find_conflicts()

        for row, d in enumerate(dates):
            day_s = slot_map.get((d, False))
            night_s = slot_map.get((d, True))
            wday = d.weekday()
            if get_shift_type(d, False) == "holiday":
                bg = COLOR_HOLIDAY
            elif wday in (4, 5, 6):
                bg = COLOR_WEEKEND
            else:
                bg = COLOR_WORKDAY

            row_data = [
                d.strftime("%Y-%m-%d"),
                get_weekday_cn(d),
                self._pid_to_name(day_s.assigned_person_id if day_s else None),
                day_s.note if day_s else "",
                self._pid_to_name(night_s.assigned_person_id if night_s else None),
                night_s.note if night_s else "",
            ]
            for col, text in enumerate(row_data):
                item = QTableWidgetItem(text)
                item.setBackground(bg)
                item.setTextAlignment(Qt.AlignCenter)
                if col == COL_DAY_PERSON and (d, False, "person") in conflicts:
                    item.setBackground(COLOR_CONFLICT)
                    item.setToolTip(conflicts[(d, False, "person")])
                elif col == COL_NIGHT_PERSON and (d, True, "person") in conflicts:
                    item.setBackground(COLOR_CONFLICT)
                    item.setToolTip(conflicts[(d, True, "person")])
                if col in (COL_DAY_PERSON, COL_NIGHT_PERSON, COL_DAY_NOTE, COL_NIGHT_NOTE):
                    item.setFlags(item.flags() | Qt.ItemIsEditable)
                else:
                    item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                self.table.setItem(row, col, item)

        self.table.blockSignals(False)
        if conflicts:
            msgs = list(dict.fromkeys(conflicts.values()))[:3]
            self.hint_label.setText("\u26a0 " + "\uff1b".join(msgs))
            self.hint_label.show()
        else:
            self.hint_label.hide()

    def _on_item_changed(self, item: QTableWidgetItem):
        row, col = item.row(), item.column()
        if col not in (COL_DAY_PERSON, COL_NIGHT_PERSON, COL_DAY_NOTE, COL_NIGHT_NOTE):
            return
        dates = month_dates(self.year, self.month)
        if row >= len(dates):
            return
        d = dates[row]
        is_night = col in (COL_NIGHT_PERSON, COL_NIGHT_NOTE)
        is_note = col in (COL_DAY_NOTE, COL_NIGHT_NOTE)
        text = item.text().strip()
        self._push_undo()
        if is_note:
            self._set_note(d, is_night, text)
        else:
            self._set_person(d, is_night, self._name_to_pid(text))
        self.slot_changed.emit()
        self._render()

    def _on_double_click(self, item: QTableWidgetItem):
        if item.column() not in (COL_DAY_PERSON, COL_NIGHT_PERSON):
            return
        persons = self.store.personnel.active_persons()
        names = ["\uff08\u7a7a\uff09"] + [p["name"] for p in persons]
        name, ok = QInputDialog.getItem(self, "\u9009\u62e9\u5024\u73ed\u4eba\u5458", "\u8bf7\u9009\u62e9\uff1a", names, 0, False)
        if ok:
            self.table.blockSignals(True)
            item.setText("" if name == "\uff08\u7a7a\uff09" else name)
            self.table.blockSignals(False)
            self._on_item_changed(item)

    def _set_person(self, d: date, is_night: bool, pid: Optional[str]):
        for s in self._slots:
            if s.date == d and s.is_night == is_night:
                s.assigned_person_id = pid
                s.is_manual = True
                return
        self._slots.append(ShiftSlot(
            date=d, is_night=is_night,
            shift_type=get_shift_type(d, is_night),
            weekday_cn=get_weekday_cn(d),
            is_manual=True, assigned_person_id=pid,
        ))

    def _set_note(self, d: date, is_night: bool, note: str):
        for s in self._slots:
            if s.date == d and s.is_night == is_night:
                s.note = note

    def _context_menu(self, pos: QPoint):
        item = self.table.itemAt(pos)
        if not item or item.column() not in (COL_DAY_PERSON, COL_NIGHT_PERSON):
            return
        row = item.row()
        is_night = item.column() == COL_NIGHT_PERSON
        dates = month_dates(self.year, self.month)
        d = dates[row]
        menu = QMenu(self)

        def clear_slot():
            self._push_undo()
            self._set_person(d, is_night, None)
            self.slot_changed.emit()
            self._render()

        def edit_note():
            note_col = COL_NIGHT_NOTE if is_night else COL_DAY_NOTE
            ni = self.table.item(row, note_col)
            text, ok = QInputDialog.getText(self, "\u5907\u6ce8", "\u8f93\u5165\u5907\u6ce8\uff1a", text=ni.text() if ni else "")
            if ok:
                self._push_undo()
                self._set_note(d, is_night, text)
                self._render()

        menu.addAction("\u6e05\u7a7a\u6b64\u73ed\u6b21", clear_slot)
        menu.addAction("\u6dfb\u52a0/\u7f16\u8f91\u5907\u6ce8", edit_note)
        menu.exec_(self.table.viewport().mapToGlobal(pos))

    def _find_conflicts(self) -> dict:
        from collections import defaultdict
        conflicts = {}
        person_by_id = {p["id"]: p for p in self.store.personnel.active_persons()}
        person_slots: dict[str, list[ShiftSlot]] = defaultdict(list)
        for s in self._slots:
            if s.assigned_person_id:
                person_slots[s.assigned_person_id].append(s)

        for pid, slots in person_slots.items():
            person = person_by_id.get(pid)
            if not person:
                continue
            tags = person.get("tags", [])
            for s in sorted(slots, key=lambda x: (x.date, x.is_night)):
                key = (s.date, s.is_night, "person")
                if "female" in tags and s.is_night:
                    conflicts[key] = f"{person['name']}\uff1a\u5973\u6027\u4e0d\u80fd\u5024\u591c\u73ed"
                if "newcomer" in tags:
                    if s.is_night and s.weekday_cn in ("\u5468\u4e8c", "\u5468\u56db"):
                        conflicts[key] = f"{person['name']}\uff1a\u65b0\u4eba\u4e0d\u6392\u5468\u4e8c/\u5468\u56db\u591c\u73ed"
                    if s.shift_type == "weekend":
                        conflicts[key] = f"{person['name']}\uff1a\u65b0\u4eba\u4e0d\u6392\u5468\u672b\u73ed"

            sorted_slots = sorted(slots, key=lambda x: (x.date, x.is_night))
            for i in range(1, len(sorted_slots)):
                prev, curr = sorted_slots[i - 1], sorted_slots[i]
                gap_h = (shift_start_time(curr.date, curr.is_night) -
                         shift_end_time(prev.date, prev.is_night)).total_seconds() / 3600
                if gap_h < MIN_GAP_HOURS:
                    conflicts[(curr.date, curr.is_night, "person")] = (
                        f"{person['name']}\uff1a\u95f4\u9694{gap_h:.0f}h < 144h"
                    )
        return conflicts

    def _pid_to_name(self, pid: Optional[str]) -> str:
        if not pid:
            return ""
        p = self.store.personnel.get(pid)
        return p["name"] if p else "[\u672a\u77e5]"

    def _name_to_pid(self, name: str) -> Optional[str]:
        if not name:
            return None
        for p in self.store.personnel.active_persons():
            if p["name"] == name:
                return p["id"]
        return None

    def _push_undo(self):
        self._undo_stack.append([self._copy(s) for s in self._slots])
        self._redo_stack.clear()
        if len(self._undo_stack) > 50:
            self._undo_stack.pop(0)

    @staticmethod
    def _copy(s: ShiftSlot) -> ShiftSlot:
        return ShiftSlot(
            date=s.date, is_night=s.is_night, shift_type=s.shift_type,
            weekday_cn=s.weekday_cn, is_manual=s.is_manual,
            assigned_person_id=s.assigned_person_id, note=s.note,
        )