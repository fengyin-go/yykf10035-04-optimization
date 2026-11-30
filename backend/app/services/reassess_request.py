"""补评申请领域服务：迟审补齐缺报后，凭计分回执申请回到原评估时段重评。"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.services.score_receipt import ScoreReceiptService
from app.store import store


class ReassessRequestService(BaseModuleService):
    MODULE = "reassess_request"
    ENTITY = "补评申请"
    OPERATION_TERM = "受理申请"
    LIST_FIELDS = ["申请单号", "关联回执", "站点代码", "考核时段", "申请原因", "申请人", "受理人", "补评回执", "备注说明"]
    REQUIRED_FIELDS = ["关联回执", "申请人"]
    STATUS_ORDER = ["草稿", "待受理", "已受理", "已办结"]
    ACTION_RULES = {"提交申请": "待受理", "受理申请": "已受理", "办理补评": "已办结", "退回申请": "草稿"}
    NEGATIVE_ACTIONS = ["退回申请"]

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        """登记补评申请：按关联回执补全站点与考核时段，并带上实报数依据。"""
        receipt_no = str(values.get("关联回执") or "").strip()
        receipt = ScoreReceiptService().find_by_number(receipt_no)
        if receipt is None:
            return None, [f"关联回执({receipt_no or '空'})不存在，无法登记补评申请"]
        values = dict(values)
        values["站点代码"] = receipt.get("站点代码")
        values["考核时段"] = receipt.get("考核时段")
        entry, missing = super().create_entry(values)
        if entry is None:
            return None, missing
        entry["申请单号"] = f"RA-{datetime.now():%Y%m%d}-{entry['id']:04d}"
        if not str(entry.get("申请原因") or "").strip():
            entry["申请原因"] = self._eligibility(entry)[1]
        return entry, []

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action == "提交申请":
            if entry.get("status") != "草稿":
                return None, f"补评申请当前为「{entry.get('status')}」，不能重复提交"
            entry["申请原因"] = self._eligibility(entry)[1]
            return self._transit(entry, action)
        if action == "受理申请":
            if entry.get("status") != "待受理":
                return None, f"补评申请当前为「{entry.get('status')}」，须先提交再受理"
            eligible, reason = self._eligibility(entry)
            if not eligible:
                return None, f"不予受理：{reason}"
            entry["受理人"] = str(entry.get("受理人") or "").strip() or "补审值班员"
            return self._transit(entry, action, suffix=f"，{reason}")
        if action == "办理补评":
            if entry.get("status") != "已受理":
                return None, "补评申请须先受理，才能回到相应评估时段办理补评"
            return self._settle(entry)
        if action == "退回申请":
            if entry.get("status") != "待受理":
                return None, f"补评申请当前为「{entry.get('status')}」，不能退回"
            return self._transit(entry, action)
        return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

    # ------------------------------------------------------------------
    # 内部：资格校验、状态流转、办结补评
    # ------------------------------------------------------------------
    def _transit(
        self, entry: dict[str, Any], action: str, suffix: str = ""
    ) -> tuple[dict[str, Any], str]:
        target = self.ACTION_RULES[action]
        entry["status"] = target
        entry["申请状态"] = target
        entry["pending"] = target != self.STATUS_ORDER[-1]
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        return entry, f"{self.ENTITY}已{action}{suffix}"

    def _linked_receipt(self, entry: dict[str, Any]) -> dict[str, Any] | None:
        return ScoreReceiptService().find_by_number(str(entry.get("关联回执") or ""))

    def _eligibility(self, entry: dict[str, Any]) -> tuple[bool, str]:
        """凭计分回执判断是否还该办理补评：当前实报须超过最新交付实报。"""
        from app.services import SERVICES
        receipt = self._linked_receipt(entry)
        if receipt is None:
            return False, f"关联回执({entry.get('关联回执')})不存在"
        quality_svc = SERVICES["quality"]
        station_code = receipt.get("站点代码", "")
        period = receipt.get("考核时段", "")
        live = quality_svc.period_completeness(station_code, period)
        latest = ScoreReceiptService().latest_for(station_code, period) or receipt
        delivered = int(latest.get("实报数", 0))
        if live["planned"] == 0:
            return False, f"站点{station_code}在{period}无已下达应报计划，完整率缺少分母"
        if live["reported"] <= delivered:
            return False, (
                f"回执{latest.get('回执编号')}交付实报{delivered}/{live['planned']}，"
                f"当前实报{live['reported']}/{live['planned']}，无迟审补齐，无需补评"
            )
        return True, (
            f"回执{latest.get('回执编号')}交付实报{delivered}/{live['planned']}，"
            f"当前实报{live['reported']}/{live['planned']}，迟审补齐，具备补评资格"
        )

    def _settle(self, entry: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        """回到原评估时段按原应报计划重评，交付补评回执并办结申请。"""
        from app.services import SERVICES
        receipt = self._linked_receipt(entry)
        if receipt is None:
            return None, f"关联回执({entry.get('关联回执')})不存在，无法办理补评"
        quality_svc = SERVICES["quality"]
        station_code = receipt.get("站点代码", "")
        period = receipt.get("考核时段", "")
        live = quality_svc.period_completeness(station_code, period)
        if live["planned"] == 0:
            return None, f"站点{station_code}在{period}的应报计划已失效，无法按原考核标准补评"
        new_receipt = quality_svc.issue_reassess_receipt(receipt, live)
        entry["补评回执"] = new_receipt["回执编号"]
        note = (
            f"补评回执{new_receipt['回执编号']}已交付气象中心"
            f"（应报{live['planned']}实报{live['reported']}）"
        )
        entry["备注说明"] = f"{entry.get('备注说明', '')}；{note}".strip("；")
        entry["status"] = "已办结"
        entry["申请状态"] = "已办结"
        entry["pending"] = False
        entry["abnormal"] = False
        return entry, f"{self.ENTITY}已办理补评，{note}"
