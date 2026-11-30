"""计分回执领域服务：签认评估时生成并交付气象中心的完整率计分凭证。

回执在交付瞬间冻结应报数（分母）、实报数与观测快照，之后任何迟审、
重传或补评都不改写已交付回执，保证气象中心能还原交付时的口径。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class ScoreReceiptService(BaseModuleService):
    MODULE = "score_receipt"
    ENTITY = "计分回执"
    OPERATION_TERM = "核对回执"
    LIST_FIELDS = [
        "回执编号", "评估记录", "站点代码", "考核时段", "应报数", "实报数",
        "数据完整率", "评估得分", "交付对象", "交付时间", "回执类型", "原回执",
        "缺报时刻", "重传去重", "备注说明",
    ]
    REQUIRED_FIELDS = ["回执编号", "站点代码", "考核时段", "应报数", "实报数"]
    STATUS_ORDER = ["已交付", "已补正", "已作废"]
    # 回执由签认/补评流程系统生成，不提供人工动作，保证交付快照不被改写。
    ACTION_RULES: dict[str, str] = {}
    NEGATIVE_ACTIONS: list[str] = []

    def find_by_number(self, receipt_no: str) -> dict[str, Any] | None:
        """按回执编号查找计分回执。"""
        for row in store.rows(self.MODULE):
            if row.get("回执编号") == receipt_no:
                return row
        return None

    def receipts_for(self, station_code: str, period: str) -> list[dict[str, Any]]:
        """返回站点在指定考核时段的全部回执，按生成顺序排列。"""
        return [
            row for row in store.rows(self.MODULE)
            if row.get("站点代码") == station_code and row.get("考核时段") == period
        ]

    def latest_for(self, station_code: str, period: str) -> dict[str, Any] | None:
        """返回站点在指定考核时段最新生成的一张回执（补评回执会排在首次交付之后）。"""
        receipts = self.receipts_for(station_code, period)
        if not receipts:
            return None
        return max(receipts, key=lambda row: int(row.get("id", 0)))
