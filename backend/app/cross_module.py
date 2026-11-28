"""跨模块数据流引擎：将追踪、观测、普查等多源数据串联为迁徙路线、行为分析、年度总结。

真实跨模块业务链路（全部可审计、可复现）：
  1. location_record -> migration_track    : 位置数据汇聚为迁徙路线
  2. behavior_observe -> data_analysis     : 行为观测驱动行为模式分析
  3. patrol_record -> threat_assessment    : 巡护发现自动触发威胁评估
  4. population_census -> species_register : 普查数据更新物种种群数量（回执制）
  5. rescue_record -> species_register     : 救护记录关联物种分布更新
  6. tracking_device -> location_record    : 设备信号状态影响数据质量标注
  7. genetic_sample -> research_output     : 遗传分析推动研究成果产出
  8. data_analysis + others -> annual_summary : 多源汇总为年度报告

普查 -> 登记链路的核心规则：
  - 只有「已确认」普查可提交种群更新；「需重查」等跳级写入一律拒绝。
  - 目击数量严格区分「真正确认的零」与缺失/非法值，缺失值没有零值资格，
    绝不能被静默写成 0 而抹掉档案上的原确认记录。
  - 同名物种必须同时按普查区域匹配物种档案，禁止写进别区的同名档案。
  - 同一物种同一天的多份已确认调查在区域重叠处不得叠加：冲突范围撤下转复核，
    不冲突范围正常公布；普查复核清单与登记公布台账的采用范围始终一致。
"""
from __future__ import annotations

import math
import re
from datetime import datetime, date
from typing import Any

from app.services import service_for
from app.services.population_census import MISSING, parse_sighting

# 区域分隔符：支持「、，,；;/ 空格」等写法。
_REGION_SPLIT_RE = re.compile(r"[、，,；;/\s]+")
# 备注中的分区数量，如「河口6只」「河口：6 只」。
_REGION_COUNT_RE = re.compile(r"([一-龥A-Za-z0-9]{1,12})\s*[:：]?\s*(\d+)\s*只")


def _split_regions(region_text: Any) -> list[str]:
    """把普查区域/分布区域文本拆成规范化的区域名列表。"""
    if region_text is None:
        return []
    parts = _REGION_SPLIT_RE.split(str(region_text).strip())
    return [part.strip() for part in parts if part and part.strip()]


def _regions_overlap(scope: str, region_list: list[str]) -> bool:
    """判断一个采用范围（可能含多个区域）与区域列表是否有同名区域重叠。"""
    scope_regions = set(_split_regions(scope))
    return bool(scope_regions & set(region_list))


def _merge_scope_ledger(ledger: dict[str, int], incoming: dict[str, int]) -> dict[str, int]:
    """合并区域数量台账：重叠区域以新回执为准，不重叠区域累加保留。"""
    merged = dict(ledger)
    for scope, count in incoming.items():
        hit = next((key for key in merged if _regions_overlap(scope, [key])), None)
        if hit is not None:
            merged[hit] = count
        else:
            merged[scope] = count
    return merged


def _region_breakdown(census: dict[str, Any], regions: list[str]) -> dict[str, int]:
    """解析普查在各区域上的数量分布。

    优先读取备注里的分区记录（如「其中河口6只」）；没有分区记录时，
    整份数量视为普查整体范围的结果，不允许把数量摊派到未记录的子区域。
    """
    total, reason = parse_sighting(census.get("目击数量"))
    if total is MISSING:
        return {}
    breakdown: dict[str, int] = {}
    remark = str(census.get("备注说明", "") or "")
    for name, raw in _REGION_COUNT_RE.findall(remark):
        for region in regions:
            if name == region or name in region or region in name:
                breakdown[region] = int(raw)
                break
    if not breakdown:
        # 没有分区证据：整体范围作为一个采用单元。
        return {str(census.get("普查区域", "")).strip(): int(total)}
    # 备注只明确了部分区域（常见写法只标出冲突区域，如「其中河口6只」），
    # 且普查范围恰好只剩一个未分配区域时，把剩余数量归入该区域，避免数量凭空丢失。
    allocated = sum(breakdown.values())
    unnamed = [region for region in regions if region not in breakdown]
    if len(unnamed) == 1 and 0 <= allocated <= int(total):
        breakdown[unnamed[0]] = int(total) - allocated
    return breakdown


def _next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(r.get("id", 0)) for r in rows), default=0) + 1


def _append_history(row: dict[str, Any], entry: dict[str, Any]) -> None:
    """追加确认历史，绝不覆盖或抹掉档案上的原确认记录。"""
    row.setdefault("历史确认记录", [])
    row["历史确认记录"].append(entry)


def build_migration_from_locations(track_individual: str) -> dict[str, Any]:
    """从 location_record 表为该追踪个体聚合位置数据，生成迁徙路线信息。"""
    loc_svc = service_for("location_record")
    if not loc_svc:
        return {"error": "位置记录服务未就绪"}
    from app.store import store
    all_locs = [
        row for row in store.rows("location_record")
        if row.get("设备编号", "").startswith(track_individual[:4]) or track_individual in str(row.get("设备编号", ""))
    ]
    if not all_locs:
        return {"error": f"未找到追踪个体 {track_individual} 的位置数据", "location_count": 0}

    lats = []
    lngs = []
    for row in all_locs:
        coord = str(row.get("经纬度", "")).replace("°", ",").replace(" ", "")
        parts = coord.split(",")
        try:
            if len(parts) >= 2:
                lats.append(float(parts[0].strip()))
                lngs.append(float(parts[1].strip()))
        except (ValueError, IndexError):
            continue

    if len(lats) < 2:
        return {"error": f"位置数据不足以计算迁徙路线，至少需要2个有效坐标点", "location_count": len(lats)}

    start_lat, start_lng = lats[0], lngs[0]
    end_lat, end_lng = lats[-1], lngs[-1]
    mid_lat, mid_lng = lats[len(lats) // 2], lngs[len(lats) // 2]

    total_distance = sum(
        _haversine_distance(lats[i], lngs[i], lats[i + 1], lngs[i + 1])
        for i in range(len(lats) - 1)
    )

    start_region = f"({start_lat:.2f},{start_lng:.2f})"
    mid_region = f"({mid_lat:.2f},{mid_lng:.2f})"
    end_region = f"({end_lat:.2f},{end_lng:.2f})"

    records_sorted = sorted(all_locs, key=lambda r: str(r.get("记录时间", "")))
    time_start = records_sorted[0].get("记录时间", "") if records_sorted else ""
    time_end = records_sorted[-1].get("记录时间", "") if records_sorted else ""

    return {
        "track_individual": track_individual,
        "start_region": start_region,
        "via_region": mid_region,
        "end_region": end_region,
        "distance_km": round(total_distance, 2),
        "location_count": len(all_locs),
        "record_period": f"{time_start} 至 {time_end}",
        "source_records": [r["id"] for r in records_sorted],
    }


def analyze_behavior_for_data_analysis(species_name: str) -> dict[str, Any]:
    """从 behavior_observe 抽取指定物种行为类型与频次统计，供数据分析模块使用。"""
    from app.store import store
    observations = [
        row for row in store.rows("behavior_observe")
        if species_name in str(row.get("观测对象", ""))
    ]
    if not observations:
        return {"error": f"未找到物种 {species_name} 的行为观测数据", "observation_count": 0}

    behavior_types: dict[str, int] = {}
    total_individuals = 0
    for row in observations:
        btype = str(row.get("行为类型", "未分类"))
        behavior_types[btype] = behavior_types.get(btype, 0) + 1
        try:
            total_individuals += int(row.get("参与个体数", 0))
        except (ValueError, TypeError):
            pass

    dominant_behavior = max(behavior_types, key=behavior_types.get) if behavior_types else "未知"

    return {
        "species": species_name,
        "observation_count": len(observations),
        "behavior_distribution": behavior_types,
        "dominant_behavior": dominant_behavior,
        "total_participants": total_individuals,
        "avg_group_size": round(total_individuals / len(observations), 2) if observations else 0,
        "source_record_ids": [r["id"] for r in observations],
    }


def trigger_threat_from_patrol(patrol_id: int) -> dict[str, Any]:
    """当巡护记录发现威胁时，自动创建对应的威胁评估条目。"""
    from app.store import store
    patrol = store.find("patrol_record", patrol_id)
    if not patrol:
        return {"error": f"巡护记录 {patrol_id} 不存在"}
    threat_type = str(patrol.get("威胁类型", ""))
    finding = str(patrol.get("发现情况", ""))
    if not threat_type or threat_type in ("无", "正常", "安全"):
        return {"error": f"巡护记录 {patrol_id} 无明确威胁类型", "threat_type": threat_type}

    rows = store.rows("threat_assessment")
    new_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1
    assessment = {
        "id": new_id,
        "评估对象": str(patrol.get("巡护路线", "")),
        "威胁类别": threat_type,
        "威胁程度": "中",
        "影响范围": finding,
        "缓解建议": f"基于巡护发现：{finding}，建议开展专项评估",
        "评估人": str(patrol.get("巡护人员", "系统")),
        "评估日期": str(patrol.get("巡护日期", date.today().isoformat())),
        "备注说明": f"由巡护记录 #{patrol_id} 自动触发",
        "status": "待评估",
        "pending": True,
        "abnormal": bool(patrol.get("abnormal")),
    }
    rows.append(assessment)
    return {"created": True, "assessment_id": new_id, "assessment": assessment}


# ---------------------------------------------------------------------------
# 种群普查 -> 物种登记：回执制同步
# ---------------------------------------------------------------------------

def _find_target_species(species_name: str, census_regions: list[str]):
    """按「同名 + 普查区域落在分布区域内」双重条件定位物种档案。

    返回 ``(精确同名档案, 区域匹配档案)``，避免把结果写进别区的同名档案。
    """
    from app.store import store
    exact_rows = [
        row for row in store.rows("species_register")
        if str(row.get("物种名称", "")).strip() == species_name.strip()
    ]
    matched_rows: list[dict[str, Any]] = []
    for row in exact_rows:
        row_regions = _split_regions(row.get("分布区域"))
        if any(_regions_overlap(region, row_regions) for region in census_regions):
            matched_rows.append(row)
    return exact_rows, matched_rows


def update_species_population_from_census(census_id: int) -> dict[str, Any]:
    """将一份已确认普查按实际采用范围同步到物种登记，并出具种群更新回执。

    同步规则见模块文档字符串。返回的回执明确区分：
    已公布/部分公布的确认数量（含确认零）、撤下转复核的冲突范围、
    以及被拒绝请求的待核原因。
    """
    from app.store import store

    census = store.find("population_census", census_id)
    if not census:
        return {"error": f"普查记录 {census_id} 不存在", "reason_code": "not_found"}

    species_name = str(census.get("目标物种", "")).strip()
    census_regions = _split_regions(census.get("普查区域"))
    census_date = str(census.get("普查日期", ""))

    # 规则 1：只有已经确认结果的普查才可以提交种群更新。
    if census.get("status") != "已确认":
        return {
            "error": (
                f"普查记录 {census_id} 当前状态为「{census.get('status')}」，"
                "只有已确认结果的普查才能提交种群更新"
            ),
            "reason_code": "not_confirmed",
            "census_id": census_id,
            "census_status": census.get("status"),
            "new_population": None,
            "updated_species_ids": [],
        }

    # 规则 2：缺失/非法值没有零值资格，不能抹去档案原确认记录。
    count, invalid_reason = parse_sighting(census.get("目击数量"))
    if count is MISSING:
        return {
            "error": f"普查记录 {census_id} {invalid_reason}，缺失值不得按零写入物种登记",
            "reason_code": "missing_or_invalid_count",
            "census_id": census_id,
            "new_population": None,
            "updated_species_ids": [],
        }

    exact_rows, matched_rows = _find_target_species(species_name, census_regions)

    # 规则 3：同名物种必须按实际普查区域对应，禁止跨区写入同名档案。
    if exact_rows and not matched_rows:
        candidates = "、".join(
            f"#{row['id']}（{row.get('分布区域', '未标注区域')}）" for row in exact_rows
        )
        return {
            "error": (
                f"普查区域「{census.get('普查区域')}」与同名物种档案 {candidates} "
                "的分布区域均不对应，拒绝跨区写入同名档案"
            ),
            "reason_code": "region_mismatch",
            "census_id": census_id,
            "species_name": species_name,
            "new_population": None,
            "updated_species_ids": [],
        }
    if not exact_rows:
        return {
            "error": f"物种「{species_name}」在物种登记中没有档案，无法受理普查记录 {census_id}",
            "reason_code": "species_not_found",
            "census_id": census_id,
            "species_name": species_name,
            "new_population": None,
            "updated_species_ids": [],
        }

    breakdown = _region_breakdown(census, census_regions) or {
        str(census.get("普查区域", "")).strip(): int(count)
    }
    zero_confirmed = int(count) == 0

    # 规则 4：同一物种同一天的已确认调查在重叠区域冲突，重叠处不得叠加。
    adopted_scopes: dict[str, int] = {}
    withdrawn_scopes: dict[str, int] = {}
    conflict_receipts: list[str] = []
    for region, region_count in breakdown.items():
        conflict = None
        for ledger in store.publication_ledger:
            ledger_scopes = list(ledger.get("adopted_scopes", {}).keys())
            if (
                ledger.get("species_name") == species_name
                and str(ledger.get("census_date")) == census_date
                and ledger.get("census_id") != census_id
                and _regions_overlap(region, ledger_scopes)
            ):
                conflict = ledger
                break
        if conflict is None:
            adopted_scopes[region] = region_count
        else:
            withdrawn_scopes[region] = region_count
            conflict_receipts.append(conflict["receipt_no"])
            # 历史已确认结果不抹除，只标记为争议中、等待复核结论。
            conflict.setdefault("contested_scopes", [])
            if region not in conflict["contested_scopes"]:
                conflict["contested_scopes"].append(region)
            conflict["status"] = "复核中"

    updated_ids: list[int] = []
    receipt_no = f"RCP-{len(store.publication_ledger) + 1:04d}"
    now = datetime.now().isoformat(timespec="seconds")

    for row in matched_rows:
        row_regions = _split_regions(row.get("分布区域"))
        row_adopted = {r: c for r, c in adopted_scopes.items() if _regions_overlap(r, row_regions)}
        if row_adopted:
            # 登记员用回执接收有效数量：按区域台账逐区入账，
            # 新公布的非重叠区域与既有确认区域累加，重叠冲突区域不叠加。
            adopted_ledger = _merge_scope_ledger(row.get("区域确认数量", {}), row_adopted)
            row["区域确认数量"] = adopted_ledger
            row["种群数量"] = sum(adopted_ledger.values())
            row["采用范围"] = "、".join(adopted_ledger.keys())
            row["普查依据"] = f"普查记录#{census_id}/{receipt_no}"
            row["status"] = "已更新"
            row["pending"] = True
            updated_ids.append(row["id"])
            for region, region_count in row_adopted.items():
                _append_history(row, {
                    "receipt_no": receipt_no,
                    "census_id": census_id,
                    "普查日期": census_date,
                    "采用范围": region,
                    "确认数量": region_count,
                    "确认零值": region_count == 0,
                    "结果": "已采纳",
                    "时间": now,
                })
        if any(_regions_overlap(region, row_regions) for region in withdrawn_scopes):
            # 冲突范围撤下：保留档案上的原确认数量，仅挂复核标记。
            row["pending"] = True
            row["abnormal"] = True
            row["普查依据"] = f"普查记录#{census_id}/{receipt_no}"
            for region, region_count in withdrawn_scopes.items():
                if _regions_overlap(region, row_regions):
                    _append_history(row, {
                        "receipt_no": receipt_no,
                        "census_id": census_id,
                        "普查日期": census_date,
                        "采用范围": region,
                        "确认数量": region_count,
                        "结果": "撤下转复核",
                        "冲突回执": conflict_receipts,
                        "时间": now,
                    })

    # 出具公布回执（登记公布台账）。
    if adopted_scopes and withdrawn_scopes:
        result = "部分公布"
        ledger_status = "复核中"
    elif adopted_scopes:
        result = "已公布"
        ledger_status = "已公布"
    else:
        result = "撤下转复核"
        ledger_status = "复核中"

    review_todo_id = None
    if withdrawn_scopes:
        review_todo_id = _next_id(store.review_todos)
        store.review_todos.append({
            "id": review_todo_id,
            "类型": "冲突复核",
            "receipt_no": receipt_no,
            "census_id": census_id,
            "species_name": species_name,
            "census_date": census_date,
            # 复核清单与公布台账的采用范围必须是同一份。
            "adopted_scopes": dict(adopted_scopes),
            "withdrawn_scopes": dict(withdrawn_scopes),
            "conflict_with": conflict_receipts,
            "status": "待复核",
            "reason": f"与已公布回执 {'、'.join(conflict_receipts)} 在同一区域同日存在冲突，重叠范围不叠加",
            "note": "",
        })

    ledger_entry = {
        "id": _next_id(store.publication_ledger),
        "receipt_no": receipt_no,
        "census_id": census_id,
        "species_name": species_name,
        "census_date": census_date,
        "census_status": "已确认",
        "count_result": int(count),
        "zero_confirmed": zero_confirmed,
        "adopted_scopes": adopted_scopes,
        "withdrawn_scopes": withdrawn_scopes,
        "species_ids": updated_ids,
        "basis": f"普查记录#{census_id}（{census_date}）",
        "result": result,
        "status": ledger_status,
        "conflict_with": conflict_receipts,
        "review_todo_id": review_todo_id,
        "created_at": now,
    }
    store.publication_ledger.append(ledger_entry)
    census["回执编号"] = receipt_no

    return {
        "accepted": True,
        "receipt_no": receipt_no,
        "census_id": census_id,
        "species_name": species_name,
        "census_date": census_date,
        "zero_confirmed": zero_confirmed,
        "new_population": int(count),
        "adopted_scopes": adopted_scopes,
        "withdrawn_scopes": withdrawn_scopes,
        "conflict_with": conflict_receipts,
        "result": result,
        "review_todo_id": review_todo_id,
        "updated_species_ids": updated_ids,
        "matched_count": len(matched_rows),
        "ledger_entry": ledger_entry,
    }


def writeback_census_review(todo_id: int, review_result: str, note: str = "") -> dict[str, Any]:
    """登记组把复核结论回写到普查复核待办，并按结论处理撤下范围。"""
    from app.store import store

    todo = next((item for item in store.review_todos if int(item.get("id", 0)) == todo_id), None)
    if todo is None:
        return {"error": f"普查复核待办 {todo_id} 不存在", "reason_code": "not_found"}
    if todo.get("status") != "待复核":
        return {
            "error": f"复核待办 {todo_id} 已办结（{todo.get('status')}），不能重复回写",
            "reason_code": "already_closed",
        }

    review_result = str(review_result).strip()
    if review_result not in ("复核通过", "复核驳回"):
        return {"error": "复核结论只支持「复核通过」或「复核驳回」", "reason_code": "bad_result"}

    todo["status"] = review_result
    todo["note"] = note
    now = datetime.now().isoformat(timespec="seconds")
    census = store.find("population_census", todo["census_id"])

    if review_result == "复核驳回":
        # 驳回意味着这份普查需重新调查，给待核普查返回补调查入口。
        resurvey = request_census_resurvey(todo["census_id"], f"复核驳回：{note or '数量冲突未解除'}")
        todo["resurvey_census_id"] = resurvey.get("ticket_id")
        if census is not None:
            census["复核结论"] = "复核驳回，需补调查"
    else:
        if census is not None:
            census["复核结论"] = f"复核通过：{note or '冲突范围采纳补报结果'}"
        # 复核通过：把撤下范围按补报数量重新接收入账（替换而非叠加）。
        _, matched_rows = _find_target_species(
            todo["species_name"], list(todo["withdrawn_scopes"].keys())
        )
        for row in matched_rows:
            row_regions = _split_regions(row.get("分布区域"))
            accepted = {r: c for r, c in todo["withdrawn_scopes"].items() if _regions_overlap(r, row_regions)}
            if accepted:
                adopted_ledger = _merge_scope_ledger(row.get("区域确认数量", {}), accepted)
                row["区域确认数量"] = adopted_ledger
                row["种群数量"] = sum(adopted_ledger.values())
                row["采用范围"] = "、".join(adopted_ledger.keys())
                row["普查依据"] = f"普查记录#{todo['census_id']}/{todo['receipt_no']}/复核通过"
                row["abnormal"] = False
                row["pending"] = True
                for region, region_count in accepted.items():
                    _append_history(row, {
                        "receipt_no": todo["receipt_no"],
                        "census_id": todo["census_id"],
                        "普查日期": todo["census_date"],
                        "采用范围": region,
                        "确认数量": region_count,
                        "结果": "复核通过后采纳",
                        "时间": now,
                    })
        # 同步解除公布台账与历史回执上的争议标记。
        for ledger in store.publication_ledger:
            if ledger.get("receipt_no") == todo["receipt_no"]:
                ledger["adopted_scopes"] = {**ledger["adopted_scopes"], **todo["withdrawn_scopes"]}
                ledger["withdrawn_scopes"] = {}
                ledger["status"] = "已公布"
                ledger["result"] = "已公布"
            if todo["receipt_no"] in ledger.get("conflict_with", []) or set(ledger.get("contested_scopes", [])) & set(todo["withdrawn_scopes"]):
                ledger["status"] = "已公布"
                ledger["contested_scopes"] = [
                    region for region in ledger.get("contested_scopes", [])
                    if region not in todo["withdrawn_scopes"]
                ]

    return {
        "ok": True,
        "todo_id": todo_id,
        "review_result": review_result,
        "census_id": todo["census_id"],
        "receipt_no": todo["receipt_no"],
        "adopted_scopes": todo["adopted_scopes"],
        "withdrawn_scopes": todo["withdrawn_scopes"],
        "todo": todo,
    }


def request_census_resurvey(census_id: int, reason: str) -> dict[str, Any]:
    """为待核普查创建补调查入口，普查记录回到「需重查」。"""
    from app.store import store

    census = store.find("population_census", census_id)
    if census is None:
        return {"error": f"普查记录 {census_id} 不存在", "reason_code": "not_found"}

    reason = str(reason).strip() or "目击数量待核，需补充调查"
    census["status"] = "需重查"
    census["pending"] = True
    census["abnormal"] = True
    census["待核原因"] = reason

    ticket_id = _next_id(store.review_todos)
    ticket = {
        "id": ticket_id,
        "类型": "补调查",
        "receipt_no": census.get("回执编号", ""),
        "census_id": census_id,
        "species_name": str(census.get("目标物种", "")),
        "census_date": str(census.get("普查日期", "")),
        "adopted_scopes": {},
        "withdrawn_scopes": {},
        "conflict_with": [],
        "status": "待补调查",
        "reason": reason,
        "note": "",
    }
    store.review_todos.append(ticket)
    census["补调查入口"] = ticket_id
    return {"ticket_id": ticket_id, "census_id": census_id, "status": "待补调查", "reason": reason, "ticket": ticket}


def list_publication_ledger() -> list[dict[str, Any]]:
    """登记公布台账：每条回执及其实际采用范围。"""
    from app.store import store
    return list(store.publication_ledger)


def list_census_reviews() -> list[dict[str, Any]]:
    """普查复核清单：冲突复核待办与补调查入口。"""
    from app.store import store
    return list(store.review_todos)


def link_rescue_to_species(rescue_id: int) -> dict[str, Any]:
    """救护记录与物种登记建立关联，更新物种档案中的分布信息。"""
    from app.store import store
    rescue = store.find("rescue_record", rescue_id)
    if not rescue:
        return {"error": f"救护记录 {rescue_id} 不存在"}

    species_name = str(rescue.get("救护对象", ""))
    location = str(rescue.get("发现地点", ""))
    rescue_status = str(rescue.get("康复状态", ""))

    species_rows = store.rows("species_register")
    matched = [r for r in species_rows if species_name in str(r.get("物种名称", ""))]
    updated_ids = []
    for row in matched:
        if location:
            row["分布区域"] = f'{row.get("分布区域", "")} [救护: {location}]'
        row["pending"] = True
        updated_ids.append(row["id"])

    return {
        "rescue_id": rescue_id,
        "species_name": species_name,
        "rescue_location": location,
        "rescue_status": rescue_status,
        "linked_species_ids": updated_ids,
        "matched_count": len(matched),
    }


def check_device_signal_for_locations(device_code: str) -> dict[str, Any]:
    """检查设备信号状态，标注异常位置数据。"""
    from app.store import store
    device = None
    for row in store.rows("tracking_device"):
        if str(row.get("设备编号", "")) == device_code:
            device = row
            break
    if not device:
        return {"error": f"设备 {device_code} 不存在"}

    device_status = str(device.get("status", ""))
    battery = str(device.get("电池续航", ""))

    locs = [
        row for row in store.rows("location_record")
        if str(row.get("设备编号", "")) == device_code
    ]

    abnormal_count = 0
    for row in locs:
        if device_status in ("已回收", "待部署") or "低" in battery:
            row["status"] = "异常数据"
            row["abnormal"] = True
            row["pending"] = False
            abnormal_count += 1

    return {
        "device_code": device_code,
        "device_status": device_status,
        "battery": battery,
        "linked_locations": len(locs),
        "marked_abnormal": abnormal_count,
        "signal_issue": device_status in ("已回收", "待部署"),
    }


def link_genetic_to_research(sample_id: int) -> dict[str, Any]:
    """将遗传样本送检结果关联到研究成果模块。"""
    from app.store import store
    sample = store.find("genetic_sample", sample_id)
    if not sample:
        return {"error": f"遗传样本 {sample_id} 不存在"}

    if sample.get("status") != "已送检":
        return {"error": f"样本 {sample_id} 尚未送检，当前状态：{sample.get('status')}"}

    species = str(sample.get("来源个体", ""))
    sample_type = str(sample.get("样本类型", ""))

    rows = store.rows("research_output")
    new_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1
    output = {
        "id": new_id,
        "成果标题": f"{species}遗传分析报告",
        "研究主题": f"{species}种群遗传多样性",
        "作者团队": str(sample.get("采集人", "研究组")),
        "发表渠道": "内部研究报告",
        "发表年份": str(date.today().year),
        "引用次数": "0",
        "登记人": str(sample.get("采集人", "")),
        "备注说明": f"基于遗传样本 #{sample_id}（{sample_type}）分析",
        "status": "待登记",
        "pending": True,
        "abnormal": False,
    }
    rows.append(output)
    return {"created": True, "research_id": new_id, "research_output": output}


def build_annual_summary(year: int) -> dict[str, Any]:
    """汇总全年追踪、观测、普查、救护、研究成果等多源数据，生成年度总结信息。"""
    from app.store import store

    def _count(module: str, status_filter: str | None = None) -> int:
        rows = store.rows(module)
        if status_filter:
            return sum(1 for r in rows if r.get("status") == status_filter)
        return len(rows)

    def _sum_field(module: str, field: str) -> int:
        total = 0
        for row in store.rows(module):
            try:
                total += int(row.get(field, 0))
            except (ValueError, TypeError):
                pass
        return total

    # 汇总各模块年度数据
    species_count = _count("species_register")
    device_count = _count("tracking_device")
    location_count = _count("location_record")
    observation_count = _count("behavior_observe")
    census_count = _count("population_census", "已确认")
    rescue_count = _count("rescue_record", "已放归")
    migration_count = _count("migration_track", "已验证")
    genetic_count = _count("genetic_sample", "已入库")
    patrol_count = _count("patrol_record", "已审阅")
    research_count = _count("research_output", "已发表")
    threat_count = _count("threat_assessment", "已签发")

    # 自动创建年度总结记录
    rows = store.rows("annual_summary")
    new_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1
    existing = [r for r in rows if str(r.get("报告年份", "")) == str(year)]
    if existing:
        summary = existing[0]
    else:
        species_list = [r.get("物种名称", "") for r in store.rows("species_register") if r.get("物种名称")]
        main_findings = (
            f"{year}年累计追踪{location_count}条位置数据，"
            f"记录{observation_count}次行为观测，完成{census_count}次种群普查，"
            f"救护放归{rescue_count}个体，验证{genetic_count}份遗传样本。"
        )
        total_data = species_count + location_count + observation_count + census_count + rescue_count + genetic_count
        summary = {
            "id": new_id,
            "报告年份": str(year),
            "覆盖物种": "、".join(species_list[:5]) if species_list else "全物种",
            "主要发现": main_findings,
            "数据总量": str(total_data),
            "保护建议": f"根据{threat_count}项威胁评估，建议加强巡护与栖息地保护",
            "编制人": "系统汇总",
            "报告状态": "编制中",
            "备注说明": f"自动汇总{year}年度数据，含{species_count}个物种、{device_count}台设备",
            "status": "编制中",
            "pending": True,
            "abnormal": False,
        }
        rows.append(summary)

    return {
        "year": year,
        "summary": {
            "species": species_count,
            "devices": device_count,
            "locations": location_count,
            "observations": observation_count,
            "confirmed_census": census_count,
            "released_rescues": rescue_count,
            "verified_migrations": migration_count,
            "stored_genetic": genetic_count,
            "reviewed_patrols": patrol_count,
            "published_research": research_count,
            "issued_threats": threat_count,
        },
        "annual_summary_entry": summary,
    }


def _haversine_distance(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """计算两点球面距离（km），Haversine 公式。"""
    R = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlng / 2) ** 2
    )
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return R * c
