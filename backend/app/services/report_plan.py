"""应报计划领域服务：维护各站点各考核时段的应报时刻，作为完整率计分的唯一分母。"""
from __future__ import annotations

from app.services.base import BaseModuleService
from app.store import store


class ReportPlanService(BaseModuleService):
    MODULE = "report_plan"
    ENTITY = "应报计划"
    OPERATION_TERM = "下达计划"
    LIST_FIELDS = ["站点代码", "考核时段", "应报时刻", "计划来源", "备注说明"]
    REQUIRED_FIELDS = ["站点代码", "考核时段", "应报时刻"]
    STATUS_ORDER = ["草稿", "待下达", "已下达", "已作废"]
    ACTION_RULES = {"下达计划": "已下达", "调整计划": "草稿", "作废计划": "已作废"}
    NEGATIVE_ACTIONS = ["作废计划"]

    def planned_slots(self, station_code: str, period: str) -> list[str]:
        """返回站点在指定考核时段内已下达的应报时刻（去重排序），即完整率分母。

        只有「已下达」状态的计划才计入分母；草稿/待下达/已作废一律不算。
        """
        slots = {
            str(row.get("应报时刻", "")).strip()
            for row in store.rows(self.MODULE)
            if row.get("站点代码") == station_code
            and str(row.get("考核时段", "")).strip() == period
            and row.get("status") == "已下达"
        }
        return sorted(slot for slot in slots if slot)

    def periods_for_station(self, station_code: str) -> list[str]:
        """列出站点全部已下达计划覆盖的考核时段，供站点级汇总评估使用。"""
        periods = {
            str(row.get("考核时段", "")).strip()
            for row in store.rows(self.MODULE)
            if row.get("站点代码") == station_code and row.get("status") == "已下达"
        }
        return sorted(period for period in periods if period)
