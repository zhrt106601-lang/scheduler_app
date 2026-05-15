"""
排班核心逻辑：使用 OR-Tools CP-SAT 求解
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Optional

from ortools.sat.python import cp_model

from data_manager import DataStore
from date_utils import (
    get_shift_type, get_weekday_cn, month_dates,
    shift_end_time, shift_start_time, MIN_GAP_HOURS,
    prev_month,
)

logger = logging.getLogger(__name__)


@dataclass
class ShiftSlot:
    date: date
    is_night: bool
    shift_type: str  # 'holiday' | 'weekend' | 'workday'
    weekday_cn: str
    is_manual: bool = False
    assigned_person_id: Optional[str] = None
    note: str = ""


@dataclass
class ScheduleResult:
    slots: list[ShiftSlot]
    violations: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    success: bool = True


class Scheduler:
    def __init__(self, store: DataStore, year: int, month: int):
        self.store = store
        self.year = year
        self.month = month
        self.persons = store.personnel.active_persons()
        # 过滤排除人员
        self.persons = [p for p in self.persons if "excluded" not in p.get("tags", [])]

    # ── 公开入口 ──────────────────────────────────────────────────────────────

    def generate(
        self,
        manual_slots: Optional[list[ShiftSlot]] = None,
        progress_callback=None,
    ) -> ScheduleResult:
        """
        生成排班。
        manual_slots: 已人工导入的节假日排班（不检查规则）
        progress_callback: fn(int) 进度0~100
        """
        warnings = self.store.personnel.validate_all_tags()
        manual_slots = manual_slots or []

        # 构建所有需要自动排班的槽位
        all_dates = month_dates(self.year, self.month)
        manual_map: dict[tuple[date, bool], ShiftSlot] = {
            (s.date, s.is_night): s for s in manual_slots
        }

        auto_slots: list[ShiftSlot] = []
        for d in all_dates:
            for is_night in (False, True):
                key = (d, is_night)
                if key in manual_map:
                    continue  # 已人工排班，跳过
                st = get_shift_type(d, is_night)
                auto_slots.append(ShiftSlot(
                    date=d,
                    is_night=is_night,
                    shift_type=st,
                    weekday_cn=get_weekday_cn(d),
                ))

        if progress_callback:
            progress_callback(10)
        last_shifts = self._get_last_shifts_before_month()

        if progress_callback:
            progress_callback(20)

        result = self._solve(auto_slots, manual_slots, last_shifts, progress_callback)
        result.warnings = warnings + result.warnings
        return result

    # ── CP-SAT 求解 ───────────────────────────────────────────────────────────

    def _solve(
        self,
        auto_slots: list[ShiftSlot],
        manual_slots: list[ShiftSlot],
        last_shifts: dict[str, list[dict]],
        progress_callback=None,
    ) -> ScheduleResult:
        model = cp_model.CpModel()
        violations: list[str] = []
        warnings: list[str] = []

        person_ids = [p["id"] for p in self.persons]
        person_by_id = {p["id"]: p for p in self.persons}
        n_slots = len(auto_slots)
        n_persons = len(person_ids)

        if n_slots == 0:
            logger.info("本月所有班次均已人工排班，无需自动排班")
            return ScheduleResult(slots=manual_slots, success=True)

        if n_persons == 0:
            return ScheduleResult(
                slots=[], success=False,
                violations=["没有可用的值班人员，请先添加人员"]
            )

        logger.info(f"开始求解：{self.year}年{self.month}月，"
                    f"{n_slots}个自动槽位，{n_persons}名人员")

        # ── 决策变量：assign[s][p] = 1 表示槽位s由人员p值班 ──────────────────
        assign = {}
        for s in range(n_slots):
            for p_idx, pid in enumerate(person_ids):
                assign[(s, p_idx)] = model.NewBoolVar(f"assign_s{s}_p{p_idx}")

        # ── 硬规则1：每个槽位恰好一人 ─────────────────────────────────────────
        for s in range(n_slots):
            model.AddExactlyOne(assign[(s, p_idx)] for p_idx in range(n_persons))

        # ── 硬规则2：标签约束 ─────────────────────────────────────────────────
        for s, slot in enumerate(auto_slots):
            for p_idx, pid in enumerate(person_ids):
                person = person_by_id[pid]
                tags = person.get("tags", [])
                forbidden = False
                reason = ""

                # 排除人员（理论上已过滤，双重保险）
                if "excluded" in tags:
                    forbidden = True
                    reason = "排除人员"

                # 女性+新人：只排工作日白班
                elif "female" in tags and "newcomer" in tags:
                    if slot.is_night or slot.shift_type != "workday":
                        forbidden = True
                        reason = "女性新人只排工作日白班"

                # 女性：只排白班
                elif "female" in tags:
                    if slot.is_night:
                        forbidden = True
                        reason = "女性只排白班"

                # 新人：不排周二/周四夜班，不排周末班
                if "newcomer" in tags and not forbidden:
                    if slot.is_night and slot.weekday_cn in ("周二", "周四"):
                        forbidden = True
                        reason = "新人不排周二/周四夜班"
                    if slot.shift_type == "weekend":
                        forbidden = True
                        reason = "新人不排周末班"

                # 周末探亲（软规则，但在约束里先加，后面可松弛）
                # 这里用软约束处理，不在硬规则里禁止

                if forbidden:
                    model.Add(assign[(s, p_idx)] == 0)
                    logger.debug(f"禁止：{person['name']} → 槽位{slot.date}/{slot.is_night}，原因：{reason}")

        # ── 硬规则3：144小时间隔 ──────────────────────────────────────────────
        # 构建每人的所有班次（手工+自动）的时间线
        # 手工班次已固定，自动班次用变量表示
        # 对自动槽位两两之间加约束

        # 先计算每个槽位的开始/结束时间
        slot_start = [shift_start_time(s.date, s.is_night) for s in auto_slots]
        slot_end = [shift_end_time(s.date, s.is_night) for s in auto_slots]

        # 手工班次的结束时间（固定）
        manual_ends: dict[str, list[datetime]] = {pid: [] for pid in person_ids}
        for ms in manual_slots:
            if ms.assigned_person_id and ms.assigned_person_id in manual_ends:
                manual_ends[ms.assigned_person_id].append(
                    shift_end_time(ms.date, ms.is_night)
                )
        # 上月末班次
        for pid in person_ids:
            for sh in last_shifts.get(pid, []):
                d = date.fromisoformat(sh["date"])
                manual_ends[pid].append(shift_end_time(d, sh["type"] == "night"))

        gap_seconds = MIN_GAP_HOURS * 3600

        for p_idx, pid in enumerate(person_ids):
            # 自动槽位之间的间隔
            for s1 in range(n_slots):
                for s2 in range(s1 + 1, n_slots):
                    diff = abs((slot_start[s2] - slot_end[s1]).total_seconds())
                    if diff < gap_seconds:
                        # 两个槽位时间太近，不能同时分配给同一人
                        model.Add(
                            assign[(s1, p_idx)] + assign[(s2, p_idx)] <= 1
                        )

            # 手工/上月班次 vs 自动槽位
            for fixed_end in manual_ends[pid]:
                for s in range(n_slots):
                    diff = (slot_start[s] - fixed_end).total_seconds()
                    if diff < gap_seconds:
                        model.Add(assign[(s, p_idx)] == 0)
                        logger.debug(
                            f"144h约束：{person_by_id[pid]['name']} "
                            f"不能值 {auto_slots[s].date}/"
                            f"{'夜' if auto_slots[s].is_night else '白'}班"
                        )

        if progress_callback:
            progress_callback(40)

        # ── 新人硬规则：每月固定1白+1夜（女性新人豁免夜班要求）────────────────
        newcomer_day_vars: dict[str, list] = {}
        newcomer_night_vars: dict[str, list] = {}

        for p_idx, pid in enumerate(person_ids):
            person = person_by_id[pid]
            tags = person.get("tags", [])
            if "newcomer" not in tags:
                continue

            is_female_newcomer = "female" in tags

            day_vars = [assign[(s, p_idx)] for s, slot in enumerate(auto_slots)
                        if not slot.is_night]
            night_vars = [assign[(s, p_idx)] for s, slot in enumerate(auto_slots)
                          if slot.is_night]

            # 统计手工班次中该新人已有的白/夜班数
            manual_day = sum(
                1 for ms in manual_slots
                if ms.assigned_person_id == pid and not ms.is_night
            )
            manual_night = sum(
                1 for ms in manual_slots
                if ms.assigned_person_id == pid and ms.is_night
            )

            newcomer_day_vars[pid] = day_vars
            newcomer_night_vars[pid] = night_vars

            # 白班：固定1个（含手工）
            target_day = max(0, 1 - manual_day)
            if day_vars:
                model.Add(sum(day_vars) == target_day)
            elif target_day > 0:
                violations.append(f"{person['name']}（新人）：本月无可用白班槽位")

            # 夜班：固定1个（含手工），女性新人豁免
            if not is_female_newcomer:
                target_night = max(0, 1 - manual_night)
                if night_vars:
                    model.Add(sum(night_vars) == target_night)
                elif target_night > 0:
                    violations.append(
                        f"{person['name']}（新人）：本月无可用夜班槽位，"
                        f"已降级为只排白班"
                    )
            else:
                # 女性新人：1~2个工作日白班
                if day_vars:
                    model.Add(sum(day_vars) >= max(0, 1 - manual_day))
                    model.Add(sum(day_vars) <= max(0, 2 - manual_day))

        # ── 软规则变量（用于目标函数）────────────────────────────────────────
        # 周末探亲违规
        weekend_home_violations = []
        # 周末加班违规
        weekend_work_violations = []

        for p_idx, pid in enumerate(person_ids):
            person = person_by_id[pid]
            tags = person.get("tags", [])

            # 跳过冲突标签（已在validate_all_tags里警告）
            has_conflict = ("weekend_work" in tags and "weekend_home" in tags)
            if has_conflict:
                continue

            # 周末探亲：只排工作日班（软）
            if "weekend_home" in tags:
                for s, slot in enumerate(auto_slots):
                    if slot.shift_type != "workday":
                        v = model.NewBoolVar(f"wh_viol_s{s}_p{p_idx}")
                        model.Add(assign[(s, p_idx)] <= v)
                        weekend_home_violations.append(v)

            # 周末加班：每月至少1个周末班（软）
            if "weekend_work" in tags:
                weekend_slots = [
                    assign[(s, p_idx)]
                    for s, slot in enumerate(auto_slots)
                    if slot.shift_type == "weekend"
                ]
                manual_weekend = sum(
                    1 for ms in manual_slots
                    if ms.assigned_person_id == pid
                    and ms.shift_type == "weekend"
                )
                if weekend_slots and manual_weekend == 0:
                    v = model.NewBoolVar(f"ww_viol_p{p_idx}")
                    model.Add(sum(weekend_slots) >= 1).OnlyEnforceIf(v.Not())
                    weekend_work_violations.append(v)

        if progress_callback:
            progress_callback(55)

        # ── 公平规则：每人每月1~3班，目标2班 ────────────────────────────────
        # 非新人参与公平规则
        total_vars: dict[str, any] = {}
        fairness_penalty_vars = []

        for p_idx, pid in enumerate(person_ids):
            person = person_by_id[pid]
            tags = person.get("tags", [])
            if "newcomer" in tags:
                continue

            all_auto = [assign[(s, p_idx)] for s in range(n_slots)]
            manual_count = sum(
                1 for ms in manual_slots if ms.assigned_person_id == pid
            )

            total_auto = model.NewIntVar(0, n_slots, f"total_auto_p{p_idx}")
            model.Add(total_auto == sum(all_auto))
            total_vars[pid] = (total_auto, manual_count)

            # 硬下限：至少0个自动班（总计至少1班，但手工可能已满足）
            # 软上限：总计不超过3班
            total_combined = total_auto  # 加上manual_count后判断
            # 1~3班约束（软，用惩罚变量）
            lo = max(0, 1 - manual_count)
            hi = max(0, 3 - manual_count)
            model.Add(total_auto >= 0)
            model.Add(total_auto <= max(hi, 0))

            # 目标2班的偏差
            target = max(0, 2 - manual_count)
            dev = model.NewIntVar(0, n_slots, f"dev_p{p_idx}")
            model.AddAbsEquality(dev, total_auto - target)
            fairness_penalty_vars.append(dev)

        # ── 历史公平：男性白班/夜班总数均衡 ──────────────────────────────────
        history_penalty_vars = []
        male_persons = [
            (p_idx, pid) for p_idx, pid in enumerate(person_ids)
            if "female" not in person_by_id[pid].get("tags", [])
            and "newcomer" not in person_by_id[pid].get("tags", [])
        ]

        if len(male_persons) >= 2:
            hist_day = []
            hist_night = []
            for p_idx, pid in male_persons:
                h = self.store.history.get(pid)
                auto_day = sum(
                    assign[(s, p_idx)] for s, slot in enumerate(auto_slots)
                    if not slot.is_night
                )
                auto_night = sum(
                    assign[(s, p_idx)] for s, slot in enumerate(auto_slots)
                    if slot.is_night
                )
                manual_day_count = sum(
                    1 for ms in manual_slots
                    if ms.assigned_person_id == pid and not ms.is_night
                )
                manual_night_count = sum(
                    1 for ms in manual_slots
                    if ms.assigned_person_id == pid and ms.is_night
                )
                total_day = model.NewIntVar(0, 9999, f"hist_day_{p_idx}")
                total_night = model.NewIntVar(0, 9999, f"hist_night_{p_idx}")
                model.Add(total_day == h["total_day_shifts"] + manual_day_count + auto_day)
                model.Add(total_night == h["total_night_shifts"] + manual_night_count + auto_night)
                hist_day.append(total_day)
                hist_night.append(total_night)

            # 最大-最小差值最小化
            max_day = model.NewIntVar(0, 9999, "max_hist_day")
            min_day = model.NewIntVar(0, 9999, "min_hist_day")
            max_night = model.NewIntVar(0, 9999, "max_hist_night")
            min_night = model.NewIntVar(0, 9999, "min_hist_night")
            model.AddMaxEquality(max_day, hist_day)
            model.AddMinEquality(min_day, hist_day)
            model.AddMaxEquality(max_night, hist_night)
            model.AddMinEquality(min_night, hist_night)
            day_spread = model.NewIntVar(0, 9999, "day_spread")
            night_spread = model.NewIntVar(0, 9999, "night_spread")
            model.Add(day_spread == max_day - min_day)
            model.Add(night_spread == max_night - min_night)
            history_penalty_vars.extend([day_spread, night_spread])

        if progress_callback:
            progress_callback(65)

        # ── 补齐记录优先 ──────────────────────────────────────────────────────
        makeup_bonus_vars = []
        for p_idx, pid in enumerate(person_ids):
            pending = self.store.makeup.get_pending(pid)
            if not pending:
                continue
            person = person_by_id[pid]
            tags = person.get("tags", [])
            if "newcomer" in tags:
                continue
            all_auto = [assign[(s, p_idx)] for s in range(n_slots)]
            if all_auto:
                bonus = model.NewBoolVar(f"makeup_bonus_p{p_idx}")
                model.Add(sum(all_auto) >= 1).OnlyEnforceIf(bonus)
                makeup_bonus_vars.append(bonus)

        # ── 目标函数 ──────────────────────────────────────────────────────────
        # 优先级（权重）：
        # 1. 软规则违规（周末探亲/周末加班）权重最低
        # 2. 公平规则（月度均衡）中等权重
        # 3. 历史均衡 中等权重
        # 4. 补齐奖励

        objective_terms = []

        # 软规则违规惩罚
        for v in weekend_home_violations:
            objective_terms.append((v, 100))
        for v in weekend_work_violations:
            objective_terms.append((v, 100))

        # 公平规则偏差惩罚
        for v in fairness_penalty_vars:
            objective_terms.append((v, 50))

        # 历史均衡惩罚
        for v in history_penalty_vars:
            objective_terms.append((v, 30))

        # 补齐奖励（最大化，转为最小化负值）
        for v in makeup_bonus_vars:
            objective_terms.append((v, -200))

        if objective_terms:
            model.Minimize(
                sum(w * v for v, w in objective_terms)
            )

        if progress_callback:
            progress_callback(70)

        # ── 求解 ──────────────────────────────────────────────────────────────
        solver = cp_model.CpSolver()
        solver.parameters.max_time_in_seconds = 30.0
        solver.parameters.num_search_workers = 4
        solver.parameters.log_search_progress = True

        logger.info("CP-SAT 开始求解...")
        status = solver.Solve(model)
        logger.info(f"求解状态：{solver.StatusName(status)}")
        logger.info(f"目标值：{solver.ObjectiveValue()}")

        if progress_callback:
            progress_callback(90)

        if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            return ScheduleResult(
                slots=manual_slots,
                success=False,
                violations=["求解失败：无法找到满足所有硬规则的排班方案，"
                            "请检查人员数量和标签设置"],
            )

        # ── 提取结果 ──────────────────────────────────────────────────────────
        result_slots = list(manual_slots)
        for s, slot in enumerate(auto_slots):
            for p_idx, pid in enumerate(person_ids):
                if solver.Value(assign[(s, p_idx)]) == 1:
                    slot.assigned_person_id = pid
                    result_slots.append(slot)
                    logger.info(
                        f"排班：{slot.date} {'夜' if slot.is_night else '白'}班 "
                        f"→ {person_by_id[pid]['name']}"
                    )
                    break

        # 检查软规则违规情况并记录警告
        for v in weekend_home_violations:
            if solver.Value(v) == 1:
                warnings.append("周末探亲软规则被打破（人员不足导致）")
                break
        for v in weekend_work_violations:
            if solver.Value(v) == 1:
                warnings.append("周末加班软规则被打破（人员不足导致）")
                break

        result_slots.sort(key=lambda x: (x.date, x.is_night))

        if progress_callback:
            progress_callback(100)

        return ScheduleResult(
            slots=result_slots,
            violations=violations,
            warnings=warnings,
            success=True,
        )

    # ── 辅助方法 ──────────────────────────────────────────────────────────────

    def _get_last_shifts_before_month(self) -> dict[str, list[dict]]:
        """获取每人在本月之前的最近班次（用于144小时检查）"""
        result: dict[str, list[dict]] = {}
        first_day = f"{self.year}-{self.month:02d}-01"

        for p in self.persons:
            pid = p["id"]
            # 先查排班记录
            shifts = self.store.schedule.get_last_shifts_before(pid, first_day, limit=3)
            # 再查上月末手工导入
            prev_shifts = [
                s for s in self.store.prev_shifts.get_all()
                if s["person_id"] == pid
            ]
            all_shifts = shifts + prev_shifts
            all_shifts.sort(key=lambda x: x["date"], reverse=True)
            result[pid] = all_shifts[:3]

        return result

    def commit_result(self, result: ScheduleResult):
        """将排班结果写入数据库并更新计数"""
        if not result.success:
            return

        self.store.schedule.clear_month(self.year, self.month)

        for slot in result.slots:
            pid = slot.assigned_person_id
            self.store.schedule.upsert_slot(
                year=self.year,
                month=self.month,
                date_str=slot.date.isoformat(),
                weekday=slot.weekday_cn,
                shift_type=slot.shift_type,
                day_person_id=pid if not slot.is_night else None,
                night_person_id=pid if slot.is_night else None,
                is_manual=slot.is_manual,
            )

        # 更新月度计数
        from collections import defaultdict
        counts: dict[str, dict] = defaultdict(lambda: {"day": 0, "night": 0})
        for slot in result.slots:
            pid = slot.assigned_person_id
            if not pid:
                continue
            if slot.is_night:
                counts[pid]["night"] += 1
            else:
                counts[pid]["day"] += 1

        for p in self.persons:
            pid = p["id"]
            c = counts[pid]
            self.store.monthly.set(pid, self.year, self.month, c["day"], c["night"])
            self.store.history.add(pid, day=c["day"], night=c["night"])

            # 补齐记录
            total = c["day"] + c["night"]
            if total == 1:
                self.store.makeup.add(pid, self.year, self.month, 1)
            elif total == 0:
                # 虚拟白班
                self.store.monthly.set(pid, self.year, self.month, 0, 0, is_virtual=True)
                self.store.history.add(pid, virtual=1)

            # 清除已补齐的记录
            pending = self.store.makeup.get_pending(pid)
            if total >= 2 and pending:
                for rec in pending:
                    self.store.makeup.clear(pid, rec["owed_year"], rec["owed_month"])

        logger.info(f"{self.year}年{self.month}月排班已写入数据库")


        # 获取上月末班