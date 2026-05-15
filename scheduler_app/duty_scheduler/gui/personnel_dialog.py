from PyQt5.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QTableWidget, QTableWidgetItem,
    QPushButton, QLabel, QLineEdit, QCheckBox, QMessageBox,
    QHeaderView, QWidget, QGroupBox, QGridLayout
)
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QColor
from data_manager import DataStore, TAGS, CONFLICTING_TAG_PAIRS


class PersonnelDialog(QDialog):
    personnel_changed = pyqtSignal()

    def __init__(self, store: DataStore, parent=None):
        super().__init__(parent)
        self.store = store
        self._editing_id = None
        self.setWindowTitle("人员管理")
        self.resize(700, 500)
        self._init_ui()
        self._refresh_table()

    def _init_ui(self):
        layout = QHBoxLayout(self)

        # 左：列表
        left = QVBoxLayout()
        left.addWidget(QLabel("值班人员列表"))
        self.table = QTableWidget()
        self.table.setColumnCount(3)
        self.table.setHorizontalHeaderLabels(["姓名", "标签", "ID"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.setColumnHidden(2, True)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.selectionModel().selectionChanged.connect(self._on_select)
        left.addWidget(self.table)

        self.del_btn = QPushButton("删除选中")
        self.del_btn.setEnabled(False)
        self.del_btn.clicked.connect(self._delete_person)
        left.addWidget(self.del_btn)
        layout.addLayout(left, 2)

        # 右：编辑
        right = QVBoxLayout()
        right.addWidget(QLabel("添加 / 编辑人员"))

        form = QGroupBox()
        grid = QGridLayout(form)
        grid.addWidget(QLabel("姓名："), 0, 0)
        self.name_edit = QLineEdit()
        grid.addWidget(self.name_edit, 0, 1)

        grid.addWidget(QLabel("标签："), 1, 0, Qt.AlignTop)
        tag_widget = QWidget()
        tag_layout = QVBoxLayout(tag_widget)
        tag_layout.setContentsMargins(0, 0, 0, 0)
        self.tag_checks: dict[str, QCheckBox] = {}
        for key, label in TAGS.items():
            cb = QCheckBox(label)
            cb.stateChanged.connect(self._check_tag_conflict)
            self.tag_checks[key] = cb
            tag_layout.addWidget(cb)
        grid.addWidget(tag_widget, 1, 1)
        right.addWidget(form)

        self.conflict_label = QLabel("")
        self.conflict_label.setStyleSheet("color:red;")
        self.conflict_label.setWordWrap(True)
        right.addWidget(self.conflict_label)

        btn_row = QHBoxLayout()
        self.save_btn = QPushButton("保存")
        self.save_btn.clicked.connect(self._save_person)
        self.clear_btn = QPushButton("清空")
        self.clear_btn.clicked.connect(self._clear_form)
        btn_row.addWidget(self.save_btn)
        btn_row.addWidget(self.clear_btn)
        right.addLayout(btn_row)
        right.addStretch()
        layout.addLayout(right, 1)

    def _refresh_table(self):
        persons = self.store.personnel.all_including_excluded()
        self.table.setRowCount(len(persons))
        
        for row, p in enumerate(persons):
            tag_str = " ".join(TAGS.get(t, t) for t in p.get("tags", []))
            self.table.setItem(row, 0, QTableWidgetItem(p["name"]))
            self.table.setItem(row, 1, QTableWidgetItem(tag_str))
            self.table.setItem(row, 2, QTableWidgetItem(p["id"]))
            if "excluded" in p.get("tags", []):
                for col in range(3):
                    item = self.table.item(row, col)
                    if item:
                        item.setForeground(QColor("#aaaaaa"))

    def _on_select(self):
        rows = self.table.selectionModel().selectedRows()
        self.del_btn.setEnabled(bool(rows))
        if not rows:
            return
        pid = self.table.item(rows[0].row(), 2).text()
        person = self.store.personnel.get(pid)
        if person:
            self._editing_id = pid
            self.name_edit.setText(person["name"])
            tags = person.get("tags", [])
            for key, cb in self.tag_checks.items():
                cb.setChecked(key in tags)

    def _check_tag_conflict(self):
        selected = [k for k, cb in self.tag_checks.items() if cb.isChecked()]
        msgs = []
        for t1, t2 in CONFLICTING_TAG_PAIRS:
            if t1 in selected and t2 in selected:
                msgs.append(f"⚠ {TAGS[t1]} 与 {TAGS[t2]} 冲突，请修正后保存")
        if "female" in selected and "newcomer" in selected:
            msgs.append("ℹ 女性+新人：只排工作日白班（1~2个），夜班要求豁免")
        self.conflict_label.setText("\n".join(msgs))

    def _save_person(self):
        name = self.name_edit.text().strip()
        if not name:
            QMessageBox.warning(self, "提示", "请输入姓名")
            return
        tags = [k for k, cb in self.tag_checks.items() if cb.isChecked()]
        if self._editing_id:
            ok, msg = self.store.personnel.update(self._editing_id, name, tags)
        else:
            # 新增或删除后重新输入：自动加新人标签
            if "newcomer" not in tags:
                tags.append("newcomer")
            ok, msg = self.store.personnel.add(name, tags)
        if ok:
            self._clear_form()
            self._refresh_table()
            self.personnel_changed.emit()
        else:
            QMessageBox.critical(self, "错误", msg)

    def _delete_person(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        row = rows[0].row()
        pid = self.table.item(row, 2).text()
        name = self.table.item(row, 0).text()
        reply = QMessageBox.question(
            self, "确认删除",
            f"确定删除 {name}？\n历史数据保留，再次添加同名人员将自动标记为新人。",
            QMessageBox.Yes | QMessageBox.No
        )
        if reply == QMessageBox.Yes:
            ok, msg = self.store.personnel.remove(pid)
            if ok:
                self._clear_form()
                self._refresh_table()
                self.personnel_changed.emit()
            else:
                QMessageBox.critical(self, "错误", msg)

    def _clear_form(self):
        self._editing_id = None
        self.name_edit.clear()
        for cb in self.tag_checks.values():
            cb.setChecked(False)
        self.conflict_label.clear()
        self.table.clearSelection()
        self.del_btn.setEnabled(False)
