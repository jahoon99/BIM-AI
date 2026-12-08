import datetime
import os
import sys
import unittest

REPO_DIR = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
if REPO_DIR not in sys.path:
    sys.path.insert(0, REPO_DIR)

from data_pipeline import review_list_ingest as rl
from data_pipeline import project_registry as pr

KIWOOM_HDR = ("검토", "검토번호", "차수", "검토날짜", "Case", "구분(기준도서)", "도면명", "동명", "층명", "실명", "위치",
              "대공종", "중공종", "소공종\n(부재)", "건축", "구조", "검토항목", "검토내용", "BIM 작성기준", "조치내용",
              "상태", "완료날짜", "AI용 서술", "조치결과 AI용 서술")
KIWOOM_ROW = ("설계검토", 1, "1차", datetime.datetime(2026, 3, 13), 1, "심의도서", "S-129 지상1층 구조평면도", None, "1F",
              None, "X(7-1)-8,Y3-4", "구조", "RC", "바닥", None, None, "설계오류", "DS1 슬래브 유형 평면도와 단면도 간 도면 표기 상이",
              "평면도 부재 기준 DS1 유형으로 모델 작성", "실시 검토도서 기준 조정완료", "완료", "#VALUE!", "AI 설명", "조치 설명")
ISSUE_HDR = ("주석", "주차", "날짜", "구분", "층별", "실명ID", "현황", "의견", "이슈발생부서ID", "결정사항",
             "도서반영 여부ID", "이슈유형(체크리스트)", "관련공종(대분류)ID")
ISSUE_ROW = ("", "1주", "2022-07-20", "구조", "지상1층", "", "철골보 노출", None, "", "마감 추가", "", "시공성", "철근콘크리트공사")


class ParseTest(unittest.TestCase):
    def test_kiwoom_format(self):
        rows = rl.rows_from_sheet(iter([KIWOOM_HDR, KIWOOM_ROW, (None,) * 5]))
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual(r["drawing"], "S-129 지상1층 구조평면도")
        self.assertEqual(r["floor"], "1F")
        self.assertEqual(r["grid"], "X(7-1)-8,Y3-4")
        self.assertEqual((r["discipline"], r["sub_discipline"], r["member"]), ("구조", "RC", "바닥"))
        self.assertEqual(r["issue_type"], "설계오류")
        self.assertEqual(r["date"], "2026-03-13")
        self.assertNotIn("done_date", r)  # #VALUE! 는 버린다
        self.assertEqual(r["ai_action"], "조치 설명")
        self.assertEqual(r["row"], 2)

    def test_issue_list_format_uses_situation(self):
        rows = rl.rows_from_sheet(iter([ISSUE_HDR, ISSUE_ROW]))
        self.assertEqual(rows[0]["content"], "철골보 노출")
        self.assertEqual(rows[0]["action"], "마감 추가")

    def test_header_further_down(self):
        rows = rl.rows_from_sheet(iter([("보고서",), (None,), KIWOOM_HDR, KIWOOM_ROW]))
        self.assertEqual(len(rows), 1)

    def test_no_header_no_rows(self):
        self.assertEqual(rl.rows_from_sheet(iter([("a", "b", "c"), ("1", "2", "3")])), [])

    def test_issue_type_normalized(self):
        self.assertEqual(rl.normalize_issue_type("도서일람 불일치"), "일람상이")
        self.assertEqual(rl.normalize_issue_type("정보부족"), "도서누락")
        self.assertEqual(rl.normalize_issue_type("", "", "덕트와 보 간섭"), "간섭")


class FileFilterTest(unittest.TestCase):
    def test_review_list_names(self):
        ok = "R\\BF-2026\\04_SKEP_키움\\06 작성자료\\0331\\260331_키움_검토리스트_1차_구조.xlsx"
        self.assertTrue(rl.is_review_list_file(ok))
        self.assertFalse(rl.is_review_list_file(ok.replace("0331\\", "OLD\\")))
        self.assertFalse(rl.is_review_list_file(ok.replace("0331\\", "backup\\")))
        self.assertFalse(rl.is_review_list_file("R\\06\\설계검토 품질 체크리스트_v1.1.xlsx"))
        self.assertFalse(rl.is_review_list_file("R\\06\\복사본 KT DC_00_전체_검토리스트_R0.xlsx"))
        self.assertFalse(rl.is_review_list_file("R\\06\\~$키움_검토리스트.xlsx"))


class CollectTest(unittest.TestCase):
    def setUp(self):
        self.reg = pr.Registry({"projects": [{"key": "BF-2026/04_SKEP_키움", "folder": "04_SKEP_키움", "name": "키움 파이낸스 스퀘어",
                                              "use_type": "업무·상업시설", "aliases": ["키움"]}]})
        self.old = "R\\BF-2026\\04_SKEP_키움\\06 작성자료\\1차\\키움_검토리스트.xlsx"
        self.new = "R\\BF-2026\\04_SKEP_키움\\06 작성자료\\2차\\키움_검토리스트.xlsx"
        base = {"content": "DS1 슬래브 유형 상이", "drawing": "S-129", "floor": "1F", "sheet": "설계검토", "row": 2}
        self.file_rows = [(self.new, 200.0, [dict(base, status="완료", action="조정완료")]),
                          (self.old, 100.0, [dict(base, status="진행"), dict(base, content="벽체 두께 검토 필요", row=3)])]

    def test_latest_file_wins_and_dedup(self):
        items = rl.collect_items(self.file_rows, self.reg)
        self.assertEqual(len(items), 2)
        slab = next(i for i in items if "슬래브" in i["content"])
        self.assertEqual(slab["status"], "완료")
        self.assertEqual(slab["source_path"], self.new)
        self.assertEqual(slab["project"], "키움 파이낸스 스퀘어")
        self.assertEqual(slab["use_type"], "업무·상업시설")
        self.assertEqual(slab["issue_norm"], "도서상이")

    def test_chunks(self):
        items = rl.collect_items(self.file_rows, self.reg)
        ids, docs, metas = rl.review_chunks(items, rel_root="R")
        self.assertEqual(len(ids), 2)  # 요약은 5건 이상인 묶음만
        self.assertTrue(all(i.startswith("rv_") for i in ids))
        self.assertIn("검토내용: DS1 슬래브 유형 상이", docs[0] + docs[1])
        m = metas[0]
        self.assertEqual(m["chunk_type"], rl.CHUNK_TYPE)
        self.assertEqual(m["project"], "키움 파이낸스 스퀘어")
        self.assertTrue(m["folder_path"].startswith("BF-2026/"))
        self.assertEqual(ids, rl.review_chunks(items, rel_root="R")[0])  # 다시 만들어도 같은 id

    def test_summary_chunk(self):
        items = [dict(rl.collect_items(self.file_rows, self.reg)[0], content="내용 {0}".format(n)) for n in range(6)]
        ids, docs, metas = rl.summary_chunks(items)
        self.assertEqual(len(ids), 1)
        self.assertIn("지적사항 6건", docs[0])
        self.assertEqual(metas[0]["chunk_type"], rl.SUMMARY_CHUNK_TYPE)


if __name__ == "__main__":
    unittest.main()
