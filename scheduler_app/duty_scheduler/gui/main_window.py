from __future__ import annotations
import logging
from datetime import date
import openpyxl
from PyQt5.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
    QLabel, QSpinBox, QComboBox, QFileDialog, QMessageBox,
    QSplitter, QTabWidget, QProgressBar, QShortcut
)
from PyQt5.QtCore import Qt, QThread, pyqtSignal, QObject
from PyQt5.QtGui import QKeySequence
from data_manager import DataStore
from date_utils import get_shift_type, get_weekday_cn, month_dates
from scheduler import Scheduler, ShiftSlot, ScheduleResult
from gui.schedule_widget import ScheduleWidget
from gui.stats_panel import StatsPanel
from gui.personnel_dialog import PersonnelDialog
from gui.log_widget import LogWidget

logger = logging.getLogger(__name__)


# ── 后台排班线程 ──────────────────────────────────────────────────────────────

class _Worker(QObject):
    finished = pyqtSignal(object)
    progress = pyqtSignal(int)
    error = pyqtSignal(str)

    def __init__(self, scheduler: Scheduler, manual_slots: list[ShiftSlot]):
        super().__init__()
        self.scheduler = scheduler
        self.manual_slots = manual_slots

    def run(self):
        try:
            result = self.scheduler.generate(
                manual_slots=self.manual_slots,
                progress_callback=self.progress.emit,
            )
            self.finished.emit(result)
        except Exception as e:
            logger.exception("排班异常")
            self.error.emit(str(e))


# ── 主窗口 ────────────────────────────────────

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.store = DataStore()
        self.current_year = 2026
        self.current_month = 6
        self._pending_result: ScheduleResult | None = None
        self._manual_slots: list[ShiftSlot] = []
        self._thread: QThread | None = None
        self._worker: _Worker | None = None

        self.setWindowTitle("值班排班系统")
        self.resize(1280, 800)
        self._build_ui()
        self._check_startup_warnings()

    # ── UI构建 ────────────────────────────────────────────────────────────────

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(6, 6, 6, 6)
        main_layout.setSpacing(6)

        # 工具栏行
        toolbar = QHBoxLayout()
        toolbar.setSpacing(6)

        toolbar.addWidget(QLabel("年份："))
        self.year_spin = QSpinBox()
        self.year_spin.setRange(2026, 2035)
        self.year_spin.setValue(self.current_year)
        toolbar.addWidget(self.year_spin)

        toolbar.addWidget(QLabel("月份："))
        self.month_combo = QComboBox()
        for m in range(1, 13):
            self.month_combo.addItem(f"{m}月", m)
        self.month_combo.setCurrentIndex(self.current_month - 1)
        toolbar.addWidget(self.month_combo)

        toolbar.addSpacing(12)

        self.gen_btn = QPushButton("▶ 自动排班")
        self.gen_btn.setStyleSheet(
            "background:#1976d2;color:white;padding:4px 14px;border-radius:4px;"
        )
        self.gen_btn.clicked.connect(self._start_generate)
        toolbar.addWidget(self.gen_btn)

        self.confirm_btn = QPushButton("✔ 确认并保存")
        self.confirm_btn.setEnabled(False)
        self.confirm_btn.setStyleSheet(
            "background:#388e3c;color:white;padding:4px 14px;border-radius:4px;"
        )
        self.confirm_btn.clicked.connect(self._confirm_result)
        toolbar.addWidget(self.confirm_btn)

        toolbar.addSpacing(12)

        btn_defs = [
            ("👤 人员管理",     self._open_personnel),
            ("📥 导入历史排班", self._import_history),
            ("📅 导入节假日排班", self._import_holiday),
            ("⏮ 导入上月末班次", self._import_prev_month),
            ("📤 导出Excel",    self._export_excel),
            ("↩ 回滚数据库",    self._rollback_db),
        ]
        for label, slot in btn_defs:
            btn = QPushButton(label)
            btn.clicked.connect(slot)
            toolbar.addWidget(btn)

        toolbar.addSpacing(12)
        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedWidth(180)
        self.progress_bar.setVisible(False)
        toolbar.addWidget(self.progress_bar)
        toolbar.addStretch()
        main_layout.addLayout(toolbar)

        # 主分割区
        splitter = QSplitter(Qt.Horizontal)

        left_tabs = QTabWidget()
        self.schedule_widget = ScheduleWidget(self.store)
        self.schedule_widget.schedule_changed.connect(self._on_slot_changed)
        left_tabs.addTab(self.schedule_widget, "排班表")

        self.stats_panel = StatsPanel(self.store)
        left_tabs.addTab(self.stats_panel, "统计")
        splitter.addWidget(left_tabs)

        self.log_widget = LogWidget(self.store)

        splitter.addWidget(self.log_widget)
        splitter.setSizes([920, 320])
        main_layout.addWidget(splitter)

        self.statusBar().showMessage("就绪")

        # 信号连接
        self.year_spin.valueChanged.connect(self._on_month_changed)
        self.month_combo.currentIndexChanged.connect(self._on_month_changed)

        # 全局快捷键
        QShortcut(QKeySequence("Ctrl+Z"), self, self.schedule_widget.undo)
        QShortcut(QKeySequence("Ctrl+Y"), self, self.schedule_widget.redo)

        self._load_current_month()

    # ── 月份切换 ──────────────────────────────────────────────────────────────

    def _on_month_changed(self):
        self.current_year = self.year_spin.value()
        self.current_month = self.month_combo.currentData()
        self._load_current_month()

    def _load_current_month(self):
        y, m = self.current_year, self.current_month
        records = self.store.schedule.get_month(y, m)
        slots: list[ShiftSlot] = []
        for r in records:
            d = date.fromisoformat(r["date"])
            for is_night, pid_key, note_key in (
                (False, "day_person_id",   "day_note"),
                (True,  "night_person_id", "night_note"),
            ):
                slots.append(ShiftSlot(
                    date=d,
                    is_night=is_night,
                    shift_type=r.get("shift_type", get_shift_type(d, is_night)),
                    weekday_cn=r.get("weekday", get_weekday_cn(d)),
                    is_manual=r.get("is_manual", False),
                    assigned_person_id=r.get(pid_key),
                    note=r.get(note_key, ""),
                ))
        self.schedule_widget.load_month(y, m, slots)
        self.stats_panel.set_month(y, m)
        self.confirm_btn.setEnabled(False)
        self._pending_result = None
        self.statusBar().showMessage(f"已加载 {y}年{m}月")

    # ── 自动排班 ──────────────────────────────────────────────────────────────

    def _start_generate(self):
        if self._thread and self._thread.isRunning():
            QMessageBox.warning(self, "提示", "排班正在进行中，请稍候")
            return

        persons = self.store.personnel.active_persons()
        if not persons:
            QMessageBox.warning(self, "提示", "没有可用人员，请先在人员管理中添加人员")
            return

        # 当前表格中已手工标记的槽位作为固定约束
        self._manual_slots = [
            s for s in self.schedule_widget.get_slots() if s.is_manual
        ]

        scheduler = Scheduler(self.store, self.current_year, self.current_month)
        self._worker = _Worker(scheduler, self._manual_slots)
        self._thread = QThread()
        self._worker.moveToThread(self._thread)

        self._thread.started.connect(self._worker.run)
        self._worker.finished.connect(self._on_generate_finished)
        self._worker.error.connect(self._on_generate_error)
        self._worker.progress.connect(self._on_progress)
        self._worker.finished.connect(self._thread.quit)
        self._worker.error.connect(self._thread.quit)

        self.gen_btn.setEnabled(False)
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(True)
        logger.info(f"开始自动排班：{self.current_year}年{self.current_month}月")
        self._thread.start()

    def _on_progress(self, value: int):
        self.progress_bar.setValue(value)

    def _on_generate_finished(self, result: ScheduleResult):
        self.gen_btn.setEnabled(True)
        self.progress_bar.setVisible(False)

        if not result.success:
            for v in result.violations:
                logger.error(v)
            QMessageBox.critical(
                self, "排班失败",
                "排班失败，请查看日志：\n" + "\n".join(result.violations)
            )
            return

        for w in result.warnings:
            logger.warning(w)
        for v in result.violations:
            logger.warning(f"[软规则违反] {v}")

        self._pending_result = result
        self.schedule_widget.load_month(
            self.current_year, self.current_month, result.slots
        )
        self.confirm_btn.setEnabled(True)
        logger.info("排班预览已生成，请检查后点击「确认并保存」")
        self.statusBar().showMessage(
            f"排班预览已生成（{self.current_year}年{self.current_month}月），"
            f"请确认后保存"
        )

    def _on_generate_error(self, msg: str):
        self.gen_btn.setEnabled(True)
        self.progress_bar.setVisible(False)
        QMessageBox.critical(self, "排班异常", f"发生异常：\n{msg}")

    def _confirm_result(self):
        if not self._pending_result:
            return
        reply = QMessageBox.question(
            self, "确认保存",
            f"确认保存 {self.current_year}年{self.current_month}月 排班表？\n"
            "保存前将自动备份当前数据。",
            QMessageBox.Yes | QMessageBox.No
        )
        if reply != QMessageBox.Yes:
            return

        # 将表格中的手工修改合并回 pending_result
        current_slots = self.schedule_widget.get_slots()
        scheduler = Scheduler(self.store, self.current_year, self.current_month)
        self._pending_result.slots = current_slots
        scheduler.commit_result(self._pending_result)

        self.confirm_btn.setEnabled(False)
        self._pending_result = None
        self.stats_panel.set_month(self.current_year, self.current_month)
        logger.info(f"{self.current_year}年{self.current_month}月排班已保存")
        self.statusBar().showMessage("排班已保存")
        QMessageBox.information(self, "保存成功", "排班表已保存到数据库")

    def _on_slot_changed(self):
        # 手工修改后，如果有待确认结果，同步更新
        if self._pending_result:
            self._pending_result.slots = self.schedule_widget.get_slots()

    # ── 人员管理 ──────────────────────────────────────────────────────────────

    def _open_personnel(self):
        dlg = PersonnelDialog(self.store, self)
        dlg.personnel_changed.connect(self._on_personnel_changed)
        dlg.exec_()

    def _on_personnel_changed(self):
        self.schedule_widget._render()
        self.stats_panel.set_month(self.current_year, self.current_month)
        logger.info("人员信息已更新")

    # ── 导入：历史排班表 ──────────────────────────────────────────────────────
    # 支持两种格式：
    # 格式A（四列Excel）：日期 | 星期 | 白班姓名 | 夜班姓名
    # 格式B（带空格手工表）：日期 | 白班姓名（空格分隔多人取第一个）| 夜班姓名

    def _import_history(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择历史排班表", "", "Excel文件 (*.xlsx *.xls)"
        )
        if not path:
            return
        try:
            wb = openpyxl.load_workbook(path, data_only=True)
            ws = wb.active
            imported = 0
            errors = []
            for row_idx, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
                row = [str(c).strip() if c is not None else "" for c in row]
                if not any(row):
                    continue
                try:
                    result = self._parse_history_row(row)
                    if result:
                        self._apply_history_row(result)
                        imported += 1
                except Exception as e:
                    errors.append(f"第{row_idx}行：{e}")

            msg = f"导入完成，共{imported}行"
            if errors:
                msg += f"\n以下行有错误：\n" + "\n".join(errors[:10])
            logger.info(msg)
            QMessageBox.information(self, "导入结果", msg)
            self._load_current_month()
        except Exception as e:
            logger.error(f"导入历史排班表失败：{e}")
            QMessageBox.critical(self, "导入失败", str(e))

    def _parse_history_row(self, row: list[str]) -> dict | None:
        """解析一行，返回 {date_str, day_name, night_name} 或 None"""
        if len(row) < 2:
            return None
        date_str = row[0].strip()
        if not date_str:
            return None
        # 尝试解析日期
        for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y年%m月%d日"):
            try:
                d = date.strptime(date_str, fmt) if hasattr(date, 'strptime') else \
                    __import__('datetime').datetime.strptime(date_str, fmt).date()
                date_str = d.isoformat()
                break
            except ValueError:
                continue
        else:
            raise ValueError(f"无法解析日期：{date_str}")

        if len(row) >= 4:
            # 格式A：日期 | 星期 | 白班 | 夜班
            day_name = row[2].split()[0] if row[2] else ""
            night_name = row[3].split()[0] if row[3] else ""
        elif len(row) == 3:
            # 格式B：日期 | 白班 | 夜班
            day_name = row[1].split()[0] if row[1] else ""
            night_name = row[2].split()[0] if row[2] else ""
        else:
            return None

        return {"date_str": date_str, "day_name": day_name, "night_name": night_name}

    def _apply_history_row(self, parsed: dict):
        date_str = parsed["date_str"]
        d = date.fromisoformat(date_str)
        y, m = d.year, d.month

        for is_night, name in ((False, parsed["day_name"]), (True, parsed["night_name"])):
            if not name:
                continue
            pid = self._ensure_person(name)
            self.store.schedule.upsert_slot(
                year=y, month=m,
                date_str=date_str,
                weekday=get_weekday_cn(d),
                shift_type=get_shift_type(d, is_night),
                day_person_id=pid if not is_night else None,
                night_person_id=pid if is_night else None,
                is_manual=True,
            )
            # 更新历史计数
            self.store.history.add(pid, day=0 if is_night else 1,
                                   night=1 if is_night else 0)

    def _ensure_person(self, name: str) -> str:
        """确保人员存在，不存在则新建并打新人标签，返回person_id"""
        for p in self.store.personnel.all_including_excluded():
            if p["name"] == name:
                return p["id"]
        # 新人
        ok, msg = self.store.personnel.add(name, ["newcomer"])
        if not ok:
            raise ValueError(f"添加人员失败：{msg}")
        for p in self.store.personnel.all_including_excluded():
            if p["name"] == name:
                logger.info(f"新人员已添加：{name}（自动标记新人）")
                return p["id"]
        raise ValueError(f"添加人员后找不到：{name}")

    # ── 导入：节假日排班表 ────────────────────────────────────────────────────

    def _import_holiday(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择节假日排班表", "", "Excel文件 (*.xlsx *.xls)"
        )
        if not path:
            return
        try:
            wb = openpyxl.load_workbook(path, data_only=True)
            ws = wb.active
            imported = 0
            errors = []
            for row_idx, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
                row = [str(c).strip() if c is not None else "" for c in row]
                if not any(row):
                    continue
                try:
                    result = self._parse_history_row(row)
                    if result:
                        self._apply_history_row(result)
                        imported += 1
                        # 标记为节假日手工槽位
                        d = date.fromisoformat(result["date_str"])
                        for is_night, name in (
                            (False, result["day_name"]),
                            (True,  result["night_name"])
                        ):
                            if name:
                                pid = self._ensure_person(name)
                                self._manual_slots.append(ShiftSlot(
                                    date=d, is_night=is_night,
                                    shift_type=get_shift_type(d, is_night),
                                    weekday_cn=get_weekday_cn(d),
                                    is_manual=True,
                                    assigned_person_id=pid,
                                ))
                except Exception as e:
                    errors.append(f"第{row_idx}行：{e}")

            msg = f"节假日排班导入完成，共{imported}行"
            if errors:
                msg += "\n" + "\n".join(errors[:10])
            logger.info(msg)
            QMessageBox.information(self, "导入结果", msg)
            self._load_current_month()
        except Exception as e:
            logger.error(f"导入节假日排班表失败：{e}")
            QMessageBox.critical(self, "导入失败", str(e))

    # ── 导入：上月末班次 ──────────────────────────────────────────────────────

    def _import_prev_month(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择上月末班次文件", "", "Excel文件 (*.xlsx *.xls)"
        )
        if not path:
            return
        try:
            wb = openpyxl.load_workbook(path, data_only=True)
            ws = wb.active
            shifts = []
            errors = []
            for row_idx, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
                row = [str(c).strip() if c is not None else "" for c in row]
                if not any(row):
                    continue
                try:
                    result = self._parse_history_row(row)
                    if not result:
                        continue
                    d = date.fromisoformat(result["date_str"])
                    for is_night, name in (
                        (False, result["day_name"]),
                        (True,  result["night_name"])
                    ):
                        if name:
                            pid = self._ensure_person(name)
                            shifts.append({
                                "person_id": pid,
                                "date": d.isoformat(),
                                "type": "night" if is_night else "day",})
                except Exception as e:
                    errors.append(f"第{row_idx}行：{e}")

            self.store.prev_shifts.set_shifts(shifts)
            msg = f"上月末班次导入完成，共{len(shifts)}条记录"
            if errors:
                msg += "\n" + "\n".join(errors[:10])
            logger.info(msg)
            QMessageBox.information(self, "导入结果", msg)
        except Exception as e:
            logger.error(f"导入上月末班次失败：{e}")
            QMessageBox.critical(self, "导入失败", str(e))

    # ── 导出Excel ─────────────────────────────────────────────────────────────

    def _export_excel(self):
        y, m = self.current_year, self.current_month
        default_name = f"排班表_{y}年{m:02d}月.xlsx"
        path, _ = QFileDialog.getSaveFileName(
            self, "导出排班表", default_name, "Excel文件 (*.xlsx)"
        )
        if not path:
            return
        try:
            slots = self.schedule_widget.get_slots()
            slot_map = {(s.date, s.is_night): s for s in slots}
            dates = month_dates(y, m)

            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = f"{y}年{m}月排班表"

            # 标题行
            headers = ["日期", "星期", "班次类型", "白班", "白班备注", "夜班", "夜班备注"]
            ws.append(headers)
            from openpyxl.styles import PatternFill, Font, Alignment
            header_font = Font(bold=True)
            for cell in ws[1]:
                cell.font = header_font
                cell.alignment = Alignment(horizontal="center")

            fill_holiday = PatternFill("solid", fgColor="FCE4EC")
            fill_weekend = PatternFill("solid", fgColor="E8F5E9")

            type_cn = {"holiday": "节假日", "weekend": "周末", "workday": "工作日", "friday": "周五"}

            for d in dates:
                day_s = slot_map.get((d, False))
                night_s = slot_map.get((d, True))
                shift_type = get_shift_type(d, False)
                row = [
                    d.strftime("%Y-%m-%d"),
                    get_weekday_cn(d),
                    type_cn.get(shift_type, shift_type),
                    self._pid_to_name(day_s.assigned_person_id if day_s else None),
                    day_s.note if day_s else "",
                    self._pid_to_name(night_s.assigned_person_id if night_s else None),
                    night_s.note if night_s else "",
                ]
                ws.append(row)
                excel_row = ws[ws.max_row]
                fill = None
                if shift_type == "holiday":
                    fill = fill_holiday
                elif d.weekday() in (4, 5, 6):
                    fill = fill_weekend
                if fill:
                    for cell in excel_row:
                        cell.fill = fill
                for cell in excel_row:
                    cell.alignment = Alignment(horizontal="center")

            # 列宽
            for col, width in zip("ABCDEFG", [14, 8, 10, 12, 16, 12, 16]):
                ws.column_dimensions[col].width = width

            wb.save(path)
            logger.info(f"排班表已导出：{path}")
            QMessageBox.information(self, "导出成功", f"已保存到：\n{path}")
        except Exception as e:
            logger.error(f"导出失败：{e}")
            QMessageBox.critical(self, "导出失败", str(e))

    def _pid_to_name(self, pid: str | None) -> str:
        if not pid:
            return ""
        p = self.store.personnel.get(pid)
        return p["name"] if p else ""

    # ── 回滚数据库 ────────────────────────────────────────────────────────────

    def _rollback_db(self):
        files = ["personnel.json", "schedule.json", "monthly_count.json",
                 "history_count.json", "makeup_record.json"]
        items = [f for f in files]
        from PyQt5.QtWidgets import QInputDialog
        filename, ok = QInputDialog.getItem(
            self, "回滚数据库", "选择要回滚的文件：", items, 0, False
        )
        if not ok:
            return
        reply = QMessageBox.question(
            self, "确认回滚",
            f"确定将 {filename} 回滚到上一个备份版本？\n此操作不可撤销。",
            QMessageBox.Yes | QMessageBox.No
        )
        if reply != QMessageBox.Yes:
            return
        ok, msg = self.store.rollback(filename)
        if ok:
            # 重新加载数据
            self.store = DataStore()
            self.schedule_widget.store = self.store
            self.stats_panel.store = self.store
            self._load_current_month()
            logger.info(f"回滚成功：{msg}")
            QMessageBox.information(self, "回滚成功", msg)
        else:
            QMessageBox.warning(self, "回滚失败", msg)

    # ── 启动检查 ──────────────────────────────────────────────────────────────

    def _check_startup_warnings(self):
        warnings = self.store.personnel.validate_all_tags()
        for w in warnings:
            logger.warning(w)
        if warnings:
            self.statusBar().showMessage(
                f"⚠ 有{len(warnings)}条人员标签警告，请查看日志"
            )
