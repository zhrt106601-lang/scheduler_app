"""
日期工具：班次类型判断（节假日/周末/工作日）、农历计算、144小时间隔检查
"""

from datetime import date, datetime, timedelta
from typing import Optional
import zhdate

# ── 节假日判断 ────────────────────────────────────────────────────────────────

def _lunar_holiday_ranges(year: int) -> list[tuple[date, date]]:
    """
    返回指定公历年内的春节假期范围（农历腊月30~正月初六）
    可能跨两个公历年，返回所有落在该公历年内的范围
    """
    ranges = []
    # 检查上一公历年的腊月30 ~ 本公历年的正月初六
    for lunar_year in [year - 1, year]:
        try:
            # 腊月30（有些年份没有腊月30，用腊月29代替）
            try:
                start_lunar = zhdate.ZhDate(lunar_year, 12, 30)
            except Exception:
                start_lunar = zhdate.ZhDate(lunar_year, 12, 29)
            # 次年正月初六
            end_lunar = zhdate.ZhDate(lunar_year + 1, 1, 6)
            start_solar = start_lunar.to_datetime().date()
            end_solar = end_lunar.to_datetime().date()
            # 只保留与目标公历年有交集的部分
            year_start = date(year, 1, 1)
            year_end = date(year, 12, 31)
            if end_solar >= year_start and start_solar <= year_end:
                ranges.append((start_solar, end_solar))
        except Exception:
            pass
    return ranges


def is_holiday(d: date) -> bool:
    """判断是否为法定节假日班（春节/五一/国庆）"""
    # 五一：5月1日~5月5日
    if d.month == 5 and 1 <= d.day <= 5:
        return True
    # 国庆：10月1日~10月7日
    if d.month == 10 and 1 <= d.day <= 7:
        return True
    # 春节：农历腊月30~正月初六
    for start, end in _lunar_holiday_ranges(d.year):
        if start <= d <= end:
            return True
    return False


def classify_shift(d: date) -> str:
    """
    返回班次类型：'holiday' | 'weekend' | 'workday'
    判断顺序：节假日 > 周末 > 工作日
    """
    if is_holiday(d):
        return "holiday"
    # 周末班：周五夜班、周六、周日（这里只判断日期，具体白/夜在排班时区分）
    # 工作日班：周一~周四全天 + 周五白班
    # 周五比较特殊：白班=工作日，夜班=周末
    # 这里返回日期级别的分类，白/夜的区分在排班逻辑里处理
    weekday = d.weekday()  # 0=周一, 6=周日
    if weekday in (5, 6):  # 周六、周日
        return "weekend"
    if weekday == 4:  # 周五
        return "friday"  # 特殊：白班=工作日，夜班=周末
    return "workday"  # 周一~周四


def get_shift_type(d: date, is_night: bool) -> str:
    """
    返回具体班次类型（考虑周五白/夜的区别）
    返回：'holiday' | 'weekend' | 'workday'
    """
    day_class = classify_shift(d)
    if day_class == "holiday":
        return "holiday"
    if day_class == "weekend":
        return "weekend"
    if day_class == "friday":
        return "weekend" if is_night else "workday"
    return "workday"


def get_weekday_cn(d: date) -> str:
    names = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
    return names[d.weekday()]


# ── 班次时间 ──────────────────────────────────────────────────────────────────

def shift_end_time(d: date, is_night: bool) -> datetime:
    """返回班次结束时间"""
    if is_night:
        # 夜班：当天18:00开始，次日08:00结束
        return datetime(d.year, d.month, d.day, 8, 0) + timedelta(days=1)
    else:
        # 白班：当天08:00~18:00
        return datetime(d.year, d.month, d.day, 18, 0)


def shift_start_time(d: date, is_night: bool) -> datetime:
    """返回班次开始时间"""
    if is_night:
        return datetime(d.year, d.month, d.day, 18, 0)
    else:
        return datetime(d.year, d.month, d.day, 8, 0)


# ── 144小时间隔检查 ───────────────────────────────────────────────────────────

MIN_GAP_HOURS = 144


def check_gap(
    last_end: datetime,
    next_start: datetime,
) -> bool:
    """检查两个班次之间是否满足144小时间隔"""
    gap = next_start - last_end
    return gap.total_seconds() >= MIN_GAP_HOURS * 3600


def earliest_next_start(last_end: datetime) -> datetime:
    """给定上一班次结束时间，返回最早可以开始下一班次的时间"""
    return last_end + timedelta(hours=MIN_GAP_HOURS)


# ── 月份工具 ──────────────────────────────────────────────────────────────────

def month_dates(year: int, month: int) -> list[date]:
    """返回某月所有日期"""
    import calendar
    _, days = calendar.monthrange(year, month)
    return [date(year, month, d) for d in range(1, days + 1)]


def prev_month(year: int, month: int) -> tuple[int, int]:
    if month == 1:
        return year - 1, 12
    return year, month - 1


def next_month(year: int, month: int) -> tuple[int, int]:
    if month == 12:
        return year + 1, 1
    return year, month + 1
