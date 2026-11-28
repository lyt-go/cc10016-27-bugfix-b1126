"""种群普查 -> 物种登记 回执制同步的端到端业务测试。

覆盖题面完整剧本：
  1. 现值 20 的物种档案，分别提交空值、字符值、已确认 0：
     缺失/非法值不得当作零，档案原确认记录必须保留；确认 0 是有效零值。
  2. 同一物种同一天两份已确认调查在河口重叠：真实零与迟到补报 14（含河口 6 只）
     同时到达，重叠范围不得叠加，冲突范围撤下转复核，非冲突范围照常公布。
  3. 只有「已确认」普查可提交种群更新，「需重查」跳级写入被拒绝。
  4. 同名物种按实际普查区域对应，不能写进别区同名档案。
  5. 普查复核清单与登记公布台账的采用范围一致；待核普查有补调查入口。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.cross_module import (
    list_census_reviews,
    list_publication_ledger,
    request_census_resurvey,
    update_species_population_from_census,
    writeback_census_review,
)
from app.services.population_census import MISSING, parse_sighting
from app.services import service_for
from app.store import store


SPECIES = "黑嘴鸥"
DAY = "2026-11-28"


def _add_census(cid, region, species, count, status, remark=""):
    rows = store.rows("population_census")
    rows.append({
        "id": cid,
        "status": status,
        "pending": status != "已确认",
        "abnormal": False,
        "普查区域": region,
        "目标物种": species,
        "调查方法": "样线调查",
        "目击数量": count,
        "置信区间": "-",
        "普查人": "普查组",
        "普查日期": DAY,
        "备注说明": remark,
    })


def _add_species(sid, name, region, population):
    rows = store.rows("species_register")
    rows.append({
        "id": sid,
        "status": "已入库",
        "pending": False,
        "abnormal": False,
        "物种名称": name,
        "保护等级": "国家一级",
        "分布区域": region,
        "种群数量": population,
        "栖息地类型": "湿地",
        "登记人": "登记组",
        "登记日期": "2026-11-01",
        "备注说明": "历史确认档案",
    })


class TestSightingParsing(unittest.TestCase):
    """缺失值、字符值与确认零的解析语义。"""

    def test_none_and_empty_are_missing_not_zero(self):
        for bad in (None, "", "   "):
            value, reason = parse_sighting(bad)
            self.assertIs(value, MISSING)
            self.assertIsNotNone(reason)

    def test_character_and_negative_are_missing(self):
        for bad in ("未知", "abc", -3, -1.5, float("nan")):
            value, _ = parse_sighting(bad)
            self.assertIs(value, MISSING)

    def test_confirmed_zero_is_valid(self):
        for zero in (0, "0", 0.0):
            value, reason = parse_sighting(zero)
            self.assertEqual(value, 0)
            self.assertIsNone(reason)

    def test_positive_integer_parses(self):
        self.assertEqual(parse_sighting(14)[0], 14)
        self.assertEqual(parse_sighting("6")[0], 6)


class TestCensusReceiptFlow(unittest.TestCase):
    """完整剧本：从非法提交到冲突复核与补调查入口。"""

    def setUp(self):
        # 同名两条档案：本区域档案覆盖普查全范围，外区档案验证区域对应关系。
        _add_species(901, SPECIES, "河口、滩涂", 20)
        _add_species(902, SPECIES, "内陆湖", 20)

        census_svc = service_for("population_census")
        # 空值 / 字符值两份待确认普查。
        _add_census(910, "河口", SPECIES, None, "已普查")
        _add_census(911, "河口", SPECIES, "未知", "已普查")
        # 一份真正确认的 0（第一份河口调查）。
        _add_census(912, "河口", SPECIES, 0, "已确认", "河口全日巡查未见个体，确认真实零")
        # 迟到补报：全区域 14 只，其中河口 6 只。
        _add_census(913, "河口、滩涂", SPECIES, 14, "已确认", "迟到补报，其中河口6只、滩涂8只")
        # 需重查记录：跳级写入应被拒绝。
        _add_census(914, "河口", SPECIES, 5, "需重查")
        self.census_svc = census_svc

    def tearDown(self):
        # 清理本类写入的夹具数据与跨模块台账，保证用例间互不污染。
        for module in ("species_register", "population_census"):
            store.rows(module)[:] = [
                row for row in store.rows(module) if int(row.get("id", 0)) < 900
            ]
        store.publication_ledger.clear()
        store.review_todos.clear()

    def test_illegal_confirm_moves_to_recheck_without_zero_write(self):
        # 空值确认：不能当成零，转入需重查并带待核原因。
        entry, message = self.census_svc.run_action(910, "确认结果")
        self.assertEqual(entry["status"], "需重查")
        self.assertTrue(entry.get("待核原因"))
        self.assertIn("补调查", entry["待核原因"])
        # 字符值同样拒绝确认。
        entry2, _ = self.census_svc.run_action(911, "确认结果")
        self.assertEqual(entry2["status"], "需重查")
        self.assertIsNotNone(entry2.get("待核原因"))
        # 档案现值仍为 20，原确认记录未被抹掉。
        self.assertEqual(store.find("species_register", 901)["种群数量"], 20)

    def test_recheck_record_cannot_skip_to_population_update(self):
        result = update_species_population_from_census(914)
        self.assertIn("error", result)
        self.assertEqual(result["reason_code"], "not_confirmed")
        self.assertEqual(store.find("species_register", 901)["种群数量"], 20)

    def test_missing_value_sync_is_rejected_and_keeps_old_record(self):
        # 需重查状态先被状态闸门拦下。
        pending = store.find("population_census", 910)
        pending["status"] = "需重查"
        blocked = update_species_population_from_census(910)
        self.assertEqual(blocked["reason_code"], "not_confirmed")
        # 即便强行置为已确认送进同步入口，缺失值本身也必须拒绝而不是写零。
        pending["status"] = "已确认"
        result = update_species_population_from_census(910)
        self.assertIn("error", result)
        self.assertEqual(result["reason_code"], "missing_or_invalid_count")
        row = store.find("species_register", 901)
        self.assertEqual(row["种群数量"], 20, "缺失值不得抹去档案原确认数量")

    def test_character_value_rejected_and_old_confirmed_record_kept(self):
        # 字符值同样没有零值资格，且回查空值/非法请求后旧确认记录仍在。
        bad = store.find("population_census", 911)
        bad["status"] = "已确认"
        result = update_species_population_from_census(911)
        self.assertEqual(result["reason_code"], "missing_or_invalid_count")
        row = store.find("species_register", 901)
        self.assertEqual(row["种群数量"], 20)
        self.assertNotIn("历史确认记录", row, "被拒绝的请求不应在档案上留下采纳记录")

    def test_unknown_species_is_rejected(self):
        _add_census(916, "河口", "档案中不存在的物种", 3, "已确认")
        result = update_species_population_from_census(916)
        self.assertEqual(result["reason_code"], "species_not_found")
        self.assertEqual(len(list_publication_ledger()), 0)

    def test_confirmed_zero_is_published_for_evidence_region(self):
        result = update_species_population_from_census(912)
        self.assertNotIn("error", result)
        self.assertTrue(result["zero_confirmed"])
        self.assertEqual(result["new_population"], 0)
        self.assertEqual(result["adopted_scopes"], {"河口": 0})
        row = store.find("species_register", 901)
        self.assertEqual(row["种群数量"], 0)
        self.assertEqual(row["采用范围"], "河口")
        self.assertIn(f"普查记录#912/{result['receipt_no']}", row["普查依据"])
        # 历史确认记录里保留真实零证据。
        history = row["历史确认记录"]
        self.assertTrue(any(item["确认零值"] and item["采用范围"] == "河口" for item in history))
        # 同名的内陆湖档案不得被河口结果改动。
        self.assertEqual(store.find("species_register", 902)["种群数量"], 20)

    def test_same_name_species_region_mismatch_rejected(self):
        # 外区普查区域写进同名内陆湖档案必须拒绝。
        _add_census(915, "高山草甸", SPECIES, 7, "已确认")
        result = update_species_population_from_census(915)
        self.assertIn("error", result)
        self.assertEqual(result["reason_code"], "region_mismatch")
        self.assertEqual(store.find("species_register", 902)["种群数量"], 20)

    def _run_overlapping_surveys(self):
        """驱动两份同日重叠普查并返回第二份回执（供复核用例复用）。"""
        # 第一份：河口真实零先公布。
        first = update_species_population_from_census(912)
        self.assertEqual(first["result"], "已公布")
        # 第二份：迟到补报 14（河口 6 + 滩涂 8）同时到达。
        second = update_species_population_from_census(913)
        return first, second

    def test_overlapping_same_day_surveys_do_not_stack(self):
        first, second = self._run_overlapping_surveys()
        self.assertNotIn("error", second)
        # 河口与已公布零冲突 -> 撤下转复核；滩涂不冲突 -> 正常公布。
        self.assertEqual(second["adopted_scopes"], {"滩涂": 8})
        self.assertEqual(second["withdrawn_scopes"], {"河口": 6})
        self.assertEqual(second["result"], "部分公布")
        self.assertIn(first["receipt_no"], second["conflict_with"])
        # 数量没有在重叠处叠加：档案只接收滩涂的 8。
        row = store.find("species_register", 901)
        # 滩涂 8 入账；河口 6 撤下复核，不与已确认零叠加。
        self.assertEqual(row["种群数量"], 8)
        self.assertEqual(row["区域确认数量"], {"河口": 0, "滩涂": 8})
        self.assertEqual(row["采用范围"], "河口、滩涂")
        # 内陆湖同名档案依旧不被触碰。
        self.assertEqual(store.find("species_register", 902)["种群数量"], 20)

        # 复核清单与公布台账的采用范围必须是同一份。
        ledger = next(item for item in list_publication_ledger()
                      if item["receipt_no"] == second["receipt_no"])
        todo = next(item for item in list_census_reviews()
                    if item["id"] == second["review_todo_id"])
        self.assertEqual(ledger["adopted_scopes"], todo["adopted_scopes"])
        self.assertEqual(ledger["withdrawn_scopes"], todo["withdrawn_scopes"])
        self.assertEqual(set(todo["withdrawn_scopes"]), {"河口"})
        # 第一份回执进入复核中，但其确认零历史不被抹除。
        first_ledger = next(item for item in list_publication_ledger()
                            if item["receipt_no"] == first["receipt_no"])
        self.assertEqual(first_ledger["status"], "复核中")
        history = store.find("species_register", 901)["历史确认记录"]
        self.assertTrue(any(item.get("结果") == "撤下转复核" for item in history))
        self.assertTrue(any(item.get("确认零值") for item in history))

    def test_review_writeback_approve_resolves_conflict(self):
        _, second = self._run_overlapping_surveys()
        todo_id = second["review_todo_id"]
        result = writeback_census_review(todo_id, "复核通过", "补报影像证据充分，采纳河口6只")
        self.assertTrue(result["ok"])
        row = store.find("species_register", 901)
        # 复核通过后河口 6 替换争议零，与已公布滩涂 8 合并为 14（重叠处不叠加）。
        self.assertEqual(row["种群数量"], 14)
        self.assertEqual(row["区域确认数量"], {"河口": 6, "滩涂": 8})
        self.assertFalse(row["abnormal"])
        todo = next(item for item in list_census_reviews() if item["id"] == todo_id)
        self.assertEqual(todo["status"], "复核通过")
        ledger = next(item for item in list_publication_ledger()
                      if item["receipt_no"] == todo["receipt_no"])
        self.assertEqual(ledger["status"], "已公布")
        self.assertEqual(ledger["withdrawn_scopes"], {})

    def test_review_writeback_reject_opens_resurvey_entry(self):
        _, second = self._run_overlapping_surveys()
        todo_id = second["review_todo_id"]
        result = writeback_census_review(todo_id, "复核驳回", "河口数量仍无法核实")
        self.assertTrue(result["ok"])
        self.assertIn("resurvey_census_id", result["todo"])
        census = store.find("population_census", 913)
        self.assertEqual(census["status"], "需重查")
        resurvey = next(item for item in list_census_reviews()
                        if item["id"] == result["todo"]["resurvey_census_id"])
        self.assertEqual(resurvey["status"], "待补调查")
        self.assertEqual(resurvey["类型"], "补调查")
        # 驳回后档案仍只保留已公布的滩涂 8，冲突河口不入账。
        self.assertEqual(store.find("species_register", 901)["种群数量"], 8)

    def test_direct_resurvey_entry_for_pending_census(self):
        ticket = request_census_resurvey(911, "字符值无法解析，需现场补调查")
        self.assertEqual(ticket["status"], "待补调查")
        self.assertEqual(store.find("population_census", 911)["status"], "需重查")
        self.assertTrue(any(item["id"] == ticket["ticket_id"] for item in list_census_reviews()))

    def test_partial_region_remark_attributes_remainder_to_single_other_region(self):
        # 备注只写「其中河口6只」，剩余 8 只应归入唯一未分配的滩涂，数量不丢失。
        _add_census(917, "河口、滩涂", SPECIES, 14, "已确认", "迟到补报，其中河口6只")
        result = update_species_population_from_census(917)
        self.assertNotIn("error", result)
        self.assertEqual(sum(result["adopted_scopes"].values()), 14)
        self.assertEqual(result["adopted_scopes"].get("河口"), 6)
        self.assertEqual(result["adopted_scopes"].get("滩涂"), 8)


if __name__ == "__main__":
    unittest.main(verbosity=2)
