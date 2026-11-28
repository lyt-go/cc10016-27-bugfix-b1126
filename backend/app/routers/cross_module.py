"""跨模块数据流API：暴露位置→迁徙、观测→分析、巡护→威胁、普查→登记回执等链路。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.cross_module import (
    analyze_behavior_for_data_analysis,
    build_annual_summary,
    build_migration_from_locations,
    check_device_signal_for_locations,
    link_genetic_to_research,
    link_rescue_to_species,
    list_census_reviews,
    list_publication_ledger,
    request_census_resurvey,
    trigger_threat_from_patrol,
    update_species_population_from_census,
    writeback_census_review,
)

router = APIRouter(prefix="/api/cross", tags=["跨模块数据流"])


class ReviewPayload(BaseModel):
    review_result: str = Field(..., description="复核通过 / 复核驳回")
    note: str = ""


class ResurveyPayload(BaseModel):
    reason: str = ""


# 业务拒绝原因 -> HTTP 状态码：待核/未确认属前置条件不满足（422），记录不存在（404）。
_REJECT_STATUS = {
    "not_confirmed": 422,
    "missing_or_invalid_count": 422,
    "region_mismatch": 422,
    "species_not_found": 422,
    "already_closed": 422,
    "bad_result": 422,
    "not_found": 404,
}


def _raise_if_error(result: dict) -> None:
    if "error" in result:
        raise HTTPException(
            status_code=_REJECT_STATUS.get(result.get("reason_code"), 400),
            detail=result["error"],
        )


@router.get("/migration/from-locations")
def get_migration_from_locations(track_individual: str):
    """将位置记录聚合为迁徙路线。"""
    result = build_migration_from_locations(track_individual)
    if "error" in result:
        raise HTTPException(status_code=404, detail=result["error"])
    return result


@router.get("/analysis/from-behavior")
def get_analysis_from_behavior(species_name: str):
    """从行为观测数据生成行为模式分析。"""
    result = analyze_behavior_for_data_analysis(species_name)
    if "error" in result:
        raise HTTPException(status_code=404, detail=result["error"])
    return result


@router.post("/threat/from-patrol/{patrol_id}")
def create_threat_from_patrol(patrol_id: int):
    """根据巡护记录自动创建威胁评估。"""
    result = trigger_threat_from_patrol(patrol_id)
    if "error" in result:
        raise HTTPException(status_code=400, detail=result["error"])
    return result


@router.post("/species/from-census/{census_id}")
def update_species_from_census(census_id: int):
    """将一份已确认普查按采用范围同步更新到物种登记，并返回种群更新回执。"""
    result = update_species_population_from_census(census_id)
    _raise_if_error(result)
    return result


@router.get("/census/reviews")
def get_census_reviews():
    """普查复核清单：冲突复核待办与补调查入口。"""
    return {"items": list_census_reviews(), "total": len(list_census_reviews())}


@router.get("/census/publication-ledger")
def get_publication_ledger():
    """登记公布台账：每份普查回执的实际采用范围。"""
    items = list_publication_ledger()
    return {"items": items, "total": len(items)}


@router.post("/census/reviews/{todo_id}/writeback")
def writeback_review(todo_id: int, payload: ReviewPayload):
    """登记组把复核结果回写到普查待办。"""
    result = writeback_census_review(todo_id, payload.review_result, payload.note)
    _raise_if_error(result)
    return result


@router.post("/census/{census_id}/resurvey")
def create_resurvey(census_id: int, payload: ResurveyPayload):
    """给待核普查返回补调查入口。"""
    result = request_census_resurvey(census_id, payload.reason)
    _raise_if_error(result)
    return result


@router.post("/species/from-rescue/{rescue_id}")
def link_species_from_rescue(rescue_id: int):
    """将救护记录关联到物种档案。"""
    result = link_rescue_to_species(rescue_id)
    if "error" in result:
        raise HTTPException(status_code=404, detail=result["error"])
    return result


@router.get("/locations/from-device")
def check_locations_by_device(device_code: str):
    """根据设备信号状态标注异常位置数据。"""
    result = check_device_signal_for_locations(device_code)
    if "error" in result:
        raise HTTPException(status_code=404, detail=result["error"])
    return result


@router.post("/research/from-genetic/{sample_id}")
def create_research_from_genetic(sample_id: int):
    """将遗传样本送检结果创建为研究成果。"""
    result = link_genetic_to_research(sample_id)
    if "error" in result:
        raise HTTPException(status_code=400, detail=result["error"])
    return result


@router.get("/annual-summary")
def get_annual_summary(year: int):
    """汇总全年多源数据生成年度总结。"""
    result = build_annual_summary(year)
    return result


@router.get("/overview/data-quality")
def get_data_quality_overview():
    """全系统数据质量概览：各模块异常率、完整性评估等。"""
    from app.services import service_for

    modules = [
        "species_register", "tracking_device", "location_record", "behavior_observe",
        "habitat_survey", "population_census", "migration_track", "rescue_record",
        "genetic_sample", "patrol_record", "photo_archive", "research_output",
        "threat_assessment", "equipment_mgmt", "public_education",
        "cooperation_project", "data_analysis", "annual_summary",
    ]
    quality = {}
    for mod in modules:
        svc = service_for(mod)
        if svc:
            snap = svc.domain_snapshot()
            total = snap["count"]
            abnormal = snap["abnormal"]
            quality[mod] = {
                "entity": snap["entity"],
                "total": total,
                "abnormal": abnormal,
                "quality": "正常" if total == 0 or abnormal / total < 0.3 else "需关注",
                "by_status": snap["by_status"],
            }

    total_all = sum(v["total"] for v in quality.values())
    total_abnormal = sum(v["abnormal"] for v in quality.values())

    return {
        "overall_quality": "正常" if total_all == 0 or total_abnormal / total_all < 0.2 else "需关注",
        "total_records": total_all,
        "total_abnormal": total_abnormal,
        "modules": quality,
    }
