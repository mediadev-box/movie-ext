"""极简 5 字段 cron 解析（分 时 日 月 周）。

不引入第三方依赖（requirements 只有 fastapi/uvicorn/httpx）。
支持语法：``*``、``*/n``、``a``、``a-b``、``a-b/s``、``a/n``、逗号列表。
周日可用 0 或 7。

语义与标准 cron 一致：日（DOM）与周（DOW）都不为 ``*`` 时取 **或** 关系。
时间一律按本机本地时间（naive datetime）解释。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import FrozenSet, List, Tuple

__all__ = ["CronError", "Cron", "parse", "validate"]

# (名称, 下界, 上界)
_FIELD_SPECS: Tuple[Tuple[str, int, int], ...] = (
    ("minute", 0, 59),
    ("hour", 0, 23),
    ("day", 1, 31),
    ("month", 1, 12),
    ("weekday", 0, 7),
)

# 跳跃推进的迭代上限（正常表达式几十步内命中）
_MAX_ITERATIONS = 20000


class CronError(ValueError):
    """cron 表达式非法。"""


def _parse_int(text: str, low: int, high: int, name: str) -> int:
    try:
        value = int(text)
    except (TypeError, ValueError):
        raise CronError(f"{name} 字段含非数字：{text!r}") from None
    if value < low or value > high:
        raise CronError(f"{name} 字段越界：{value}（允许 {low}-{high}）")
    return value


def _parse_field(expr: str, low: int, high: int, name: str) -> FrozenSet[int]:
    expr = (expr or "").strip()
    if not expr:
        raise CronError(f"{name} 字段为空")
    values = set()
    for part in expr.split(","):
        part = part.strip()
        if not part:
            raise CronError(f"{name} 字段含空项")
        step = 1
        base = part
        if "/" in part:
            base, _, step_text = part.partition("/")
            step = _parse_int(step_text, 1, high or 1, name)
            if step <= 0:
                raise CronError(f"{name} 步长必须为正：{step_text!r}")
        if base == "*":
            start, end = low, high
        elif "-" in base:
            left, _, right = base.partition("-")
            start = _parse_int(left, low, high, name)
            end = _parse_int(right, low, high, name)
            if end < start:
                raise CronError(f"{name} 区间倒置：{base!r}")
        else:
            start = _parse_int(base, low, high, name)
            # "5/10" 语义：从 5 开始每 10 单位，直到上界
            end = high if step > 1 else start
        values.update(range(start, end + 1, step))
    if not values:
        raise CronError(f"{name} 字段未产生有效取值")
    return frozenset(values)


class Cron:
    """解析后的 cron 表达式。"""

    __slots__ = ("expr", "minutes", "hours", "days", "months", "weekdays",
                 "_dom_any", "_dow_any")

    def __init__(self, expr: str) -> None:
        raw = (expr or "").strip()
        if not raw:
            raise CronError("cron 表达式为空")
        parts = raw.split()
        if len(parts) != 5:
            raise CronError(
                f"cron 需要 5 个字段（分 时 日 月 周），当前 {len(parts)} 个：{raw!r}"
            )
        parsed: List[FrozenSet[int]] = []
        for part, (name, low, high) in zip(parts, _FIELD_SPECS):
            parsed.append(_parse_field(part, low, high, name))
        self.expr = raw
        self.minutes, self.hours, self.days, self.months, self.weekdays = parsed
        # 7 与 0 等价（周日）
        if 7 in self.weekdays:
            self.weekdays = self.weekdays | {0}
        self._dom_any = parts[2].strip() == "*"
        self._dow_any = parts[4].strip() == "*"

    # -- 匹配 --------------------------------------------------------------
    @staticmethod
    def _cron_dow(moment: datetime) -> int:
        # Python: 周一=0..周日=6；cron: 周日=0，周一=1..周六=6
        return (moment.weekday() + 1) % 7

    def _day_match(self, moment: datetime) -> bool:
        day_ok = moment.day in self.days
        dow_ok = self._cron_dow(moment) in self.weekdays
        if self._dom_any and self._dow_any:
            return True
        if self._dom_any:
            return dow_ok
        if self._dow_any:
            return day_ok
        # 两者都受限：标准 cron 取“或”
        return day_ok or dow_ok

    def matches(self, moment: datetime) -> bool:
        if moment.minute not in self.minutes:
            return False
        if moment.hour not in self.hours:
            return False
        if moment.month not in self.months:
            return False
        return self._day_match(moment)

    # -- 推算 --------------------------------------------------------------
    def next_after(self, moment: datetime) -> datetime | None:
        """返回严格晚于 ``moment`` 的下一个触发分钟；找不到返回 None。

        按字段跳跃推进（月 → 日 → 时 → 分），不做逐分钟暴力扫描，
        每月 1 号 / 每年固定日期这类稀疏表达式也能在几十步内命中。
        """
        cursor = moment.replace(second=0, microsecond=0) + timedelta(minutes=1)
        for _ in range(_MAX_ITERATIONS):
            if cursor.month not in self.months:
                if cursor.month == 12:
                    cursor = cursor.replace(
                        year=cursor.year + 1, month=1, day=1, hour=0, minute=0
                    )
                else:
                    cursor = cursor.replace(
                        month=cursor.month + 1, day=1, hour=0, minute=0
                    )
                continue
            if not self._day_match(cursor):
                cursor = (cursor + timedelta(days=1)).replace(hour=0, minute=0)
                continue
            if cursor.hour not in self.hours:
                cursor = (cursor + timedelta(hours=1)).replace(minute=0)
                continue
            if cursor.minute not in self.minutes:
                cursor = cursor + timedelta(minutes=1)
                continue
            return cursor
        return None

    def describe(self) -> str:
        return self.expr

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<Cron {self.expr!r}>"


_CACHE: dict[str, Cron | None] = {}


def parse(expr: str) -> Cron:
    """解析并缓存；非法表达式抛 :class:`CronError`。"""
    raw = (expr or "").strip()
    if raw not in _CACHE:
        try:
            _CACHE[raw] = Cron(raw)
        except CronError:
            _CACHE[raw] = None
    cached = _CACHE[raw]
    if cached is None:
        # 重新解析一次以抛出具体错误信息
        raise CronError(f"cron 表达式非法：{raw!r}")
    return cached


def validate(expr: str) -> Tuple[bool, str]:
    """校验表达式，返回 (是否合法, 说明)。不缓存异常细节。"""
    try:
        Cron(expr or "")
        return True, ""
    except CronError as exc:
        return False, str(exc)
