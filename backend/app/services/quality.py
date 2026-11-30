"""质量评估领域服务：按应报计划与去重口径计算站点完整率，签认即交付计分回执。"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.services.report_plan import ReportPlanService
from app.services.score_receipt import ScoreReceiptService
from app.store import store


class QualityService(BaseModuleService):
    MODULE = "quality"
    ENTITY = "评估记录"
    OPERATION_TERM = "签认评估"
    LIST_FIELDS = ["评估对象", "站点代码", "考核时段", "评估标准", "数据完整率", "异常次数", "评估得分", "评估人员", "评估状态", "备注说明"]
    REQUIRED_FIELDS = ["评估对象", "站点代码", "考核时段", "评估标准"]
    STATUS_ORDER = ["草稿", "待签认", "已签认", "已整改"]
    ACTION_RULES = {"签认评估": "已签认", "申诉反馈": "待签认", "提交整改": "已整改"}
    NEGATIVE_ACTIONS = []

    # ------------------------------------------------------------------
    # 完整率新口径：应报计划作分母 + 审核通过观测去重计实报
    # ------------------------------------------------------------------
    def period_completeness(self, station_code: str, period: str) -> dict[str, Any]:
        """计算站点在指定考核时段的完整率。

        分母：该站点该考核时段「已下达」应报计划中的应报时刻数；
        分子：应报时刻中至少有一条「已审核」观测的时刻数（同一站点同一时刻
        重复提交的观测只算一次实报，重传不能掩盖漏报）。
        """
        plan_svc = ReportPlanService()
        slots = plan_svc.planned_slots(station_code, period)
        observations = [
            row for row in store.rows("observation")
            if row.get("观测站点") == station_code
        ]
        filled: list[dict[str, Any]] = []
        missing: list[str] = []
        duplicates = 0
        for slot in slots:
            matched = [
                obs for obs in observations
                if str(obs.get("观测时间", "")).strip() == slot
                and obs.get("status") == "已审核"
            ]
            matched.sort(key=lambda obs: int(obs.get("id", 0)))
            if matched:
                duplicates += len(matched) - 1
                first = matched[0]
                filled.append({
                    "应报时刻": slot,
                    "观测ID": first.get("id"),
                    "观测时间": first.get("观测时间"),
                    "气温": first.get("气温"),
                    "气压": first.get("气压"),
                    "能见度": first.get("能见度"),
                    "记录状态": first.get("status"),
                    "实报份数": len(matched),
                })
            else:
                missing.append(slot)
        planned = len(slots)
        reported = len(filled)
        completeness = round(reported / planned * 100, 1) if planned else None
        return {
            "station_code": station_code,
            "period": period,
            "planned": planned,
            "reported": reported,
            "completeness": completeness,
            "filled_slots": filled,
            "missing_slots": missing,
            "duplicate_reports": duplicates,
        }

    def _station_anomaly_count(self, station_code: str) -> tuple[int, float, int]:
        """返回（异常条数, 异常率, 站点观测总数），供综合评分使用。"""
        from app.services.observation import ObservationService
        obs_svc = ObservationService()
        observations = [
            row for row in store.rows("observation")
            if row.get("观测站点") == station_code
        ]
        total_obs = len(observations)
        ids = {row["id"] for row in observations}
        anomaly_count = sum(
            1 for anomaly in obs_svc.scan_all_anomalies()
            if anomaly.get("entry_id") in ids
        )
        anomaly_rate = round(anomaly_count / max(total_obs, 1) * 100, 1)
        return anomaly_count, anomaly_rate, total_obs

    def _period_score(self, station_code: str, live: dict[str, Any]) -> float:
        """综合得分：完整率*0.5 + (100-异常率)*0.5。"""
        _, anomaly_rate, _ = self._station_anomaly_count(station_code)
        completeness = live["completeness"] or 0.0
        return round(completeness * 0.5 + max(0, 100 - anomaly_rate) * 0.5, 1)

    # ------------------------------------------------------------------
    # 计分回执：签认交付时冻结分母与观测快照
    # ------------------------------------------------------------------
    def _issue_receipt(
        self,
        *,
        station_code: str,
        period: str,
        quality_id: Any,
        live: dict[str, Any],
        score: float,
        receipt_type: str,
        original_receipt: str,
    ) -> dict[str, Any]:
        """生成计分回执并交付气象中心；回执行一经写入不再改写业务字段。"""
        rows = store.rows("score_receipt")
        next_id = max((int(row.get("id", 0)) for row in rows), default=0) + 1
        receipt_no = f"RCPT-{datetime.now():%Y%m%d}-{next_id:04d}"
        receipt = {
            "id": next_id,
            "回执编号": receipt_no,
            "评估记录": str(quality_id or ""),
            "站点代码": station_code,
            "考核时段": period,
            "应报数": str(live["planned"]),
            "实报数": str(live["reported"]),
            "数据完整率": str(live["completeness"]),
            "评估得分": str(score),
            "交付对象": "气象中心",
            "交付时间": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "回执类型": receipt_type,
            "原回执": original_receipt,
            "缺报时刻": "、".join(live["missing_slots"]),
            "重传去重": str(live["duplicate_reports"]),
            "观测快照": json.dumps(live["filled_slots"], ensure_ascii=False),
            "备注说明": (
                f"应报{live['planned']}实报{live['reported']}，"
                f"去重重传{live['duplicate_reports']}条，缺报{len(live['missing_slots'])}个时刻"
            ),
            "status": "已交付",
            "pending": False,
            "abnormal": live["reported"] < live["planned"],
        }
        rows.append(receipt)
        return receipt

    def recheck_receipt(self, receipt_id: int) -> dict[str, Any] | None:
        """值班员核对计分回执：交付快照对比当前实报，给出补评资格。

        补评资格判定：当前去重实报数超过该站点该考核时段最新一张已交付
        回执的实报数（即有迟审补齐了交付时的缺报），且应报计划仍有效。
        """
        receipt = store.find("score_receipt", receipt_id)
        if receipt is None:
            return None
        station_code = receipt.get("站点代码", "")
        period = receipt.get("考核时段", "")
        live = self.period_completeness(station_code, period)
        receipt_svc = ScoreReceiptService()
        latest = receipt_svc.latest_for(station_code, period) or receipt
        delivered_reported = int(latest.get("实报数", 0))
        delivered_missing = {
            slot for slot in str(receipt.get("缺报时刻") or "").split("、") if slot
        }
        now_filled = {slot["应报时刻"] for slot in live["filled_slots"]}
        late_filled = sorted(delivered_missing & now_filled)
        if live["planned"] == 0:
            eligible, reason = False, "该考核时段无已下达应报计划，完整率缺少分母，不能补评"
        elif live["reported"] > delivered_reported:
            eligible = True
            reason = (
                f"回执{latest.get('回执编号')}交付实报{delivered_reported}/{live['planned']}，"
                f"当前实报{live['reported']}/{live['planned']}，迟审补齐{len(late_filled)}个时刻，应办理补评"
            )
        else:
            eligible = False
            reason = (
                f"当前实报{live['reported']}/{live['planned']}未超过最新交付"
                f"（回执{latest.get('回执编号')}实报{delivered_reported}），无需补评"
            )
        requests = [
            {"申请单号": row.get("申请单号"), "申请状态": row.get("status")}
            for row in store.rows("reassess_request")
            if row.get("关联回执") == receipt.get("回执编号")
        ]
        return {
            "receipt": {
                "回执编号": receipt.get("回执编号"),
                "回执类型": receipt.get("回执类型"),
                "站点代码": station_code,
                "考核时段": period,
                "应报数": receipt.get("应报数"),
                "实报数": receipt.get("实报数"),
                "数据完整率": receipt.get("数据完整率"),
                "评估得分": receipt.get("评估得分"),
                "交付对象": receipt.get("交付对象"),
                "交付时间": receipt.get("交付时间"),
                "缺报时刻": receipt.get("缺报时刻"),
                "重传去重": receipt.get("重传去重"),
                "观测快照": json.loads(receipt.get("观测快照") or "[]"),
                "回执状态": receipt.get("status"),
            },
            "live": live,
            "迟审补齐": late_filled,
            "补评资格": "具备" if eligible else "不具备",
            "资格说明": reason,
            "在办申请": requests,
        }

    def issue_reassess_receipt(
        self, original_receipt: dict[str, Any], live: dict[str, Any]
    ) -> dict[str, Any]:
        """按原考核时段的应报计划重评并交付补评回执；原回执标记已补正但快照保留。"""
        station_code = original_receipt.get("站点代码", "")
        period = original_receipt.get("考核时段", "")
        score = self._period_score(station_code, live)
        receipt = self._issue_receipt(
            station_code=station_code,
            period=period,
            quality_id=original_receipt.get("评估记录"),
            live=live,
            score=score,
            receipt_type="补评回执",
            original_receipt=original_receipt.get("回执编号", ""),
        )
        # 原回执仅翻转状态标记，应报数/实报数/观测快照保持交付时原样，可还原。
        original_receipt["status"] = "已补正"
        quality_id = original_receipt.get("评估记录")
        quality_entry = store.find(self.MODULE, int(quality_id)) if str(quality_id).isdigit() else None
        if quality_entry is not None:
            quality_entry["数据完整率"] = str(live["completeness"])
            quality_entry["评估得分"] = str(score)
            quality_entry["备注说明"] = (
                f"{quality_entry.get('备注说明', '')}；补评回执{receipt['回执编号']}"
                f"（应报{live['planned']}实报{live['reported']}）"
            ).strip("；")
            quality_entry["abnormal"] = live["reported"] < live["planned"]
        return receipt

    # ------------------------------------------------------------------
    # 动作：签认评估即按新口径计分并交付计分回执
    # ------------------------------------------------------------------
    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        if action != "签认评估":
            return super().run_action(entry_id, action)
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if entry.get("status") == "已签认":
            return None, "评估记录已签认并交付气象中心，如需更正请通过补评申请办理"
        station_code = str(entry.get("站点代码") or "").strip()
        period = str(entry.get("考核时段") or "").strip()
        if not station_code or not period:
            return None, "评估记录缺少站点代码或考核时段，无法按应报计划计分"
        live = self.period_completeness(station_code, period)
        if live["planned"] == 0:
            return None, f"站点{station_code}在{period}无已下达应报计划，完整率缺少分母，不能签认"
        score = self._period_score(station_code, live)
        anomaly_count, _, _ = self._station_anomaly_count(station_code)
        entry["数据完整率"] = str(live["completeness"])
        entry["评估得分"] = str(score)
        entry["异常次数"] = str(anomaly_count)
        receipt = self._issue_receipt(
            station_code=station_code,
            period=period,
            quality_id=entry.get("id"),
            live=live,
            score=score,
            receipt_type="首次交付",
            original_receipt="",
        )
        note = (
            f"计分回执{receipt['回执编号']}已交付气象中心"
            f"（应报{live['planned']}实报{live['reported']}，缺报{len(live['missing_slots'])}个时刻）"
        )
        entry["备注说明"] = f"{entry.get('备注说明', '')}；{note}".strip("；")
        entry["评估状态"] = "已签认"
        entry["status"] = "已签认"
        entry["pending"] = False
        entry["abnormal"] = live["reported"] < live["planned"]
        return entry, f"{self.ENTITY}已签认评估，{note}"

    # ------------------------------------------------------------------
    # 站点级评估：有应报计划按计划口径汇总，无计划回退字段完整性口径
    # ------------------------------------------------------------------
    def evaluate_station_quality(
        self,
        station_code: str,
        anomalies: list[dict[str, Any]] | None = None,
        period: str | None = None,
    ) -> dict[str, Any]:
        """对单个站点的数据质量做多维度评分（0-100）。"""
        plan_svc = ReportPlanService()
        periods = [period] if period else plan_svc.periods_for_station(station_code)
        planned = reported = duplicates = 0
        missing_slots: list[str] = []
        for item in periods:
            result = self.period_completeness(station_code, item)
            planned += result["planned"]
            reported += result["reported"]
            duplicates += result["duplicate_reports"]
            missing_slots.extend(result["missing_slots"])
        anomaly_count, anomaly_rate, total_obs = self._station_anomaly_count(station_code)
        if planned > 0:
            completeness = round(reported / planned * 100, 1)
            basis = "应报计划"
        else:
            # 无应报计划的站点回退到字段完整性口径，保证历史报告仍可出数。
            observations = [
                r for r in store.rows("observation")
                if r.get("观测站点") == station_code
            ]
            if not observations:
                return {"station_code": station_code, "score": 100, "completeness": 100,
                        "anomaly_rate": 0, "anomaly_count": 0, "total_records": 0,
                        "level": "优", "details": "无观测记录",
                        "completeness_basis": "应报计划(无观测记录)" if planned > 0 else "字段完整性(无应报计划)",
                        "planned": planned, "reported": reported,
                        "duplicate_reports": duplicates, "missing_slots": missing_slots}
            complete = sum(
                1 for o in observations
                if o.get("气温") and o.get("气压") and o.get("能见度")
            )
            completeness = round(complete / len(observations) * 100, 1)
            basis = "字段完整性(无应报计划)"
        score = round(completeness * 0.5 + max(0, 100 - anomaly_rate) * 0.5, 1)
        if score >= 90:
            level = "优"
        elif score >= 75:
            level = "良"
        elif score >= 60:
            level = "中"
        else:
            level = "差"
        return {
            "station_code": station_code,
            "score": score,
            "completeness": completeness,
            "anomaly_rate": anomaly_rate,
            "anomaly_count": anomaly_count,
            "total_records": total_obs,
            "level": level,
            "completeness_basis": basis,
            "planned": planned,
            "reported": reported,
            "duplicate_reports": duplicates,
            "missing_slots": missing_slots,
        }

    def generate_quality_report(self) -> list[dict[str, Any]]:
        """生成全站点质量报告，按得分从低到高排列。"""
        stations = [r.get("站点代码", "") for r in store.rows("station")]
        report = [self.evaluate_station_quality(code) for code in stations if code]
        report.sort(key=lambda x: x["score"])
        return report

    def trigger_quality_alert(
        self, station_code: str, score: float, level: str
    ) -> dict[str, Any] | None:
        """当质量评分低于60分时，触发质量预警记录到预警发布模块。"""
        if score >= 60:
            return None
        notif_rows = store.rows("notification")
        next_id = max((int(r.get("id", 0)) for r in notif_rows), default=0) + 1
        alert = {
            "id": next_id,
            "预警内容": f"站点{station_code}数据质量评为'{level}'（{score}分），建议人工核查",
            "发布范围": "气象中心",
            "发布渠道": "系统通知",
            "发布时间": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "接收确认": "待确认",
            "撤销条件": "质量回升至60分以上",
            "发布状态": "待审核",
            "备注说明": f"来源:质量评估自动触发,得分={score}",
            "status": "待审核",
            "pending": True,
            "abnormal": True,
        }
        notif_rows.append(alert)
        return alert

    def batch_evaluate_and_alert(self) -> dict[str, Any]:
        """批量评估全部站点质量，对不合格的自动触发预警。返回统计。"""
        report = self.generate_quality_report()
        triggered = 0
        for item in report:
            result = self.trigger_quality_alert(item["station_code"], item["score"], item["level"])
            if result:
                triggered += 1
        # 同时创建一条评估汇总记录
        next_id = max((int(r.get("id", 0)) for r in store.rows(self.MODULE)), default=0) + 1
        summary = {
            "id": next_id,
            "评估对象": "全站点质量评估",
            "站点代码": "ALL",
            "考核时段": datetime.now().strftime("%Y-%m-%d"),
            "评估标准": "应报计划完整率+异常率综合评分",
            "数据完整率": str(round(sum(r["completeness"] for r in report) / max(len(report), 1), 1)),
            "异常次数": str(sum(r["anomaly_count"] for r in report)),
            "评估得分": str(round(sum(r["score"] for r in report) / max(len(report), 1), 1)),
            "评估人员": "自动评估系统",
            "评估状态": "已签认",
            "备注说明": f"自动触发预警{triggered}条",
            "status": "已签认",
            "pending": False,
            "abnormal": triggered > 0,
        }
        store.rows(self.MODULE).append(summary)
        return {"total_stations": len(report), "triggered_alerts": triggered, "report": report}
