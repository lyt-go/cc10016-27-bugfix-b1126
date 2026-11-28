"""种群普查领域服务。

关键业务约束：
- 目击数量必须严格区分「真正确认的零」与「缺失/无法解析的值」：
  缺失值没有零值资格，不能被静默写成 0。
- 只有「已确认」状态的普查结果才能驱动物种登记的种群更新；
  「需重查」记录跳级提交必须拒绝并给出待核原因。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store

# 哨兵：表示目击数量缺失或非法，区别于合法的整数 0。
MISSING = object()


def parse_sighting(value: Any) -> tuple[Any, str | None]:
    """解析目击数量，返回 ``(数量, 待核原因)``。

    - 合法非负整数（含 0）：返回 ``(整数, None)``，0 是真正确认的零值。
    - 空值、无法解析的字符、负数等：返回 ``(MISSING, 待核原因)``，
      调用方不得把 MISSING 当作 0 写入任何档案。
    """
    if value is None:
        return MISSING, "目击数量缺失（空值），需补调查核实"
    if isinstance(value, bool):
        return MISSING, "目击数量为非法布尔值，需补调查核实"
    if isinstance(value, int):
        if value < 0:
            return MISSING, "目击数量为负数，属非法值需核查"
        return value, None
    if isinstance(value, float):
        if value != value or value < 0:
            return MISSING, "目击数量为非法数值，需补调查核实"
        if float(value).is_integer():
            return int(value), None
        return MISSING, "目击数量为非整数值，需补调查核实"
    text = str(value).strip()
    if text == "":
        return MISSING, "目击数量缺失（空值），需补调查核实"
    try:
        parsed = int(text)
    except ValueError:
        return MISSING, f"目击数量「{text}」无法解析为整数，需补调查核实"
    if parsed < 0:
        return MISSING, "目击数量为负数，属非法值需核查"
    return parsed, None


class PopulationCensusService(BaseModuleService):
    MODULE = "population_census"
    ENTITY = "普查记录"
    OPERATION_TERM = "执行普查"
    LIST_FIELDS = ["普查区域", "目标物种", "调查方法", "目击数量", "置信区间", "普查人", "普查日期", "备注说明"]
    REQUIRED_FIELDS = ["普查区域", "目标物种", "调查方法"]
    STATUS_ORDER = ["待普查", "已普查", "已确认", "需重查"]
    ACTION_RULES = {"执行普查": "已普查", "确认结果": "已确认", "申请重查": "需重查"}
    NEGATIVE_ACTIONS = []

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

        if action == "确认结果":
            count, reason = parse_sighting(entry.get("目击数量"))
            if count is MISSING:
                # 缺失/非法值不能确认为零：直接转入需重查并留下待核原因。
                entry["status"] = "需重查"
                entry["pending"] = True
                entry["abnormal"] = True
                entry["待核原因"] = reason
                return entry, f"普查记录 {entry_id} 无法确认：{reason}，已转入需重查"
            # 规范化为整数（含合法 0），清掉历史待核标记。
            entry["目击数量"] = count
            entry.pop("待核原因", None)
            entry["status"] = target
            entry["pending"] = target != self.STATUS_ORDER[-1]
            entry["abnormal"] = action in self.NEGATIVE_ACTIONS
            return entry, f"{self.ENTITY}已{action}"

        entry["status"] = target
        entry["pending"] = target != self.STATUS_ORDER[-1]
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        return entry, f"{self.ENTITY}已{action}"
