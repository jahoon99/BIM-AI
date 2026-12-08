import os
import sys
import unittest

REPO_DIR = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
if REPO_DIR not in sys.path:
    sys.path.insert(0, REPO_DIR)

from data_pipeline import checklist_ingest as ck

# 디지털목업 체크리스트: 제목, 머리글 아래 YES/NO 줄, 글자마다 띄운 소제목, ■/□ 표시
MOCKUP_ROWS = [
    (None, "디지털목업 체크리스트 (전기)"),
    (None, "업   체   명", None, None, None, "현 장 개 요"),
    (None, "검 토 항 목", None, None, None, "검 토 기 준", None, None, None, "검 토 여 부", None, "적 용 결 과\n(결과 기재)"),
    (None, None, None, None, None, None, None, None, None, "YES", "NO"),
    (None, "디 지 털 목 업 (기존 준수 여부)"),
    (None, "1. 거실 통합수구 위치기준 준수 여부", None, None, None, "거실벽체 중심, MH: 250MM", None, None, None, "■", "□", "적합"),
    (None, "2. 침실 에어컨용 콘센트 위치기준 준수 여부", None, None, None, "창측 450MM", None, None, None, "□", "■", None),
]
# BuilderHub-Q: 구분(대분류)·중분류가 병합 셀이라 아래 줄은 비어 있다
BUILDERHUB_ROWS = [
    ("■  BIM(BuilderHub-Q) 모델 체크리스트",),
    ("구분", None, "내용", "확인", "참고사항", "비고"),
    ("1. 빌딩 설정",),
    ("빌딩", "모델 파일", "전체 프로젝트 모델 파일명이 통일 되었는지 확인", "O"),
    (None, None, "층별로 모델링한 도서가 참조되었는지 확인", "0 , X", "단면도 참고"),
    (None, "공사 개요", "공사명/동명 입력이 설계개요에 맞는지 확인", "O"),
]
QUALITY_ROWS = [
    ("설계검토 체크리스트",),
    ("NO.", "모델링 공종", "검토분류", "설계오류 필수검토 유형", "발굴건수", "비고"),
    ("1", "구조", "도면상이", "각 도면간 축열 위치 일치여부 확인", "4"),
    ("2", "구조", "정보누락", "구조평면의 구조부재기호 누락 확인", None),
]
FINDING_ROWS = [
    ("■ 공동주택 디지털목업 및 도면 검토 결과 (전기)",),
    (None, "No.", "타입", "위치", "업체(본사) 검토 내용", "사진대지", "비고"),
    (None, "1-1", "144A", "거실", "거실 월패드 위치기준 미준수", None, "체크리스트6번"),
    (None, "1-2", "144A", "안방", "짧음"),
]


class ParseTest(unittest.TestCase):
    def test_mockup_items_with_yes_no_and_section(self):
        rows = [list(r) for r in MOCKUP_ROWS]
        items = ck.parse_checklist_rows(rows, ck.checklist_title(rows, "x"))
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["item"], "거실 통합수구 위치기준 준수 여부")
        self.assertEqual(items[0]["section"], "디지털목업 (기존 준수 여부)")
        self.assertEqual(items[0]["criterion"], "거실벽체 중심, MH: 250MM")
        self.assertEqual(items[0]["result"], "적합")
        self.assertEqual(items[1]["result"], "NO")  # 결과 칸이 비면 ■ 위치로 판단
        self.assertEqual(items[0]["title"], "디지털목업 체크리스트 (전기)")

    def test_builderhub_carries_merged_category(self):
        items = ck.parse_checklist_rows([list(r) for r in BUILDERHUB_ROWS], "BuilderHub-Q 모델 체크리스트")
        self.assertEqual([i["category"] for i in items], ["빌딩 > 모델 파일", "빌딩 > 모델 파일", "빌딩 > 공사 개요"])
        self.assertEqual(items[0]["section"], "1. 빌딩 설정")
        self.assertEqual(items[0]["result"], "O")
        self.assertNotIn("result", items[1])  # 빈 양식의 '0 , X'는 결과가 아니다
        self.assertEqual(items[1]["note"], "단면도 참고")

    def test_quality_checklist_counts(self):
        items = ck.parse_checklist_rows([list(r) for r in QUALITY_ROWS], "설계검토 품질 체크리스트")
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["discipline"], "구조")
        self.assertEqual(items[0]["category"], "도면상이")
        self.assertEqual(items[0]["count"], "4")

    def test_findings_sheet(self):
        f = ck.parse_finding_rows([list(r) for r in FINDING_ROWS])
        self.assertEqual(len(f), 1)
        self.assertEqual((f[0]["unit"], f[0]["room"]), ("144A", "거실"))
        self.assertEqual(ck.parse_checklist_rows([list(r) for r in FINDING_ROWS], "t"), [])


class NamingTest(unittest.TestCase):
    def test_checklist_kind(self):
        self.assertEqual(ck.checklist_kind("공동주택 디지털목업 체크리스트_전기(84A).xlsx"), "디지털목업 체크리스트 (전기)")
        self.assertEqual(ck.checklist_kind("디지털목업 체크리스트_설비(84A).xlsx"), "디지털목업 체크리스트 (기계)")
        self.assertEqual(ck.checklist_kind("디지털목업 체크리스트 (건축)"), "디지털목업 체크리스트 (건축)")
        self.assertEqual(ck.checklist_kind("BIM(BuilderHub-Q) 모델 검토리스트_v1.1.xlsx"), "BuilderHub-Q 모델 체크리스트")
        self.assertEqual(ck.checklist_kind("A현장_00_전체_설계검토품질체크_R0.xlsx"), "설계검토 품질 체크리스트")
        self.assertEqual(ck.unit_type("체크리스트_건축(144B).xlsx"), "144B")

    def test_file_filter(self):
        base = os.path.join("P", "BF-2025", "42_X", "06 작성자료")
        self.assertTrue(ck.is_checklist_file(os.path.join(base, "260710", "디지털목업 체크리스트_건축(84A).xlsx")))
        self.assertFalse(ck.is_checklist_file(os.path.join(base, "260528_OLD_건축+MEP", "디지털목업 체크리스트_건축(84A).xlsx")))
        self.assertFalse(ck.is_checklist_file(os.path.join(base, "A_속성정보 품질 체크리스트_Rev01.xlsx")))
        self.assertFalse(ck.is_checklist_file(os.path.join(base, "첨부04) 산출기준 철근템플릿.xlsx")))
        self.assertFalse(ck.is_checklist_file(os.path.join(base, "~$디지털목업 체크리스트.xlsx")))


class CollectAndChunkTest(unittest.TestCase):
    def _parsed(self, result):
        return {"items": [{"item": "렌지후드와 화구 이격거리 기준 준수 여부", "criterion": "670MM 이상", "result": result,
                           "section": "디지털목업 (기존 준수 여부)", "title": "디지털목업 체크리스트 (기계)",
                           "sheet": "84A", "row": 17}],
                "findings": [{"unit": "84A", "room": "주방", "content": "렌지후드와 화구 이격거리 미준수", "row": 4,
                              "sheet": "디지털목업 검토"}]}

    def test_same_item_merges_and_latest_result_wins(self):
        rows = [
            ("/p/A현장/디지털목업 체크리스트_기계(84A).xlsx", 1, self._parsed("적합")),
            ("/p/A현장/디지털목업 체크리스트_기계(84A).xlsx", 2, self._parsed("부적합 / 640MM")),
            ("/p/A현장/디지털목업 체크리스트_기계(144A).xlsx", 3, self._parsed("적합")),
        ]
        items, findings = ck.collect(rows, registry=None)
        self.assertEqual(len(items), 1)
        res = items[0]["results"]
        self.assertEqual(len(res), 2)
        self.assertTrue(any(k.endswith("84A") and v.startswith("부적합") for k, v in res.items()))
        self.assertEqual(len(findings), 1)  # 차수마다 반복된 같은 지적(같은 타입·위치·내용)은 하나

        ids, docs, metas = ck.checklist_chunks(items, findings)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(all(m["chunk_type"].startswith("검토사례") for m in metas))
        item_doc = docs[0]
        self.assertIn("[BIM 체크리스트] 디지털목업 체크리스트 (기계)", item_doc)
        self.assertIn("기준: 670MM 이상", item_doc)
        self.assertLess(item_doc.index("부적합"), item_doc.index("적합;") if "적합;" in item_doc else len(item_doc))
        self.assertTrue(any(d.startswith("[BIM 체크리스트 지적사항]") for d in docs))

    def test_chunks_split_by_size(self):
        items = [{"item": "항목 {0}".format(i), "title": "T", "section": "S", "results": {}, "projects": {"P": ""},
                  "source_path": "/x.xlsx", "source_file": "x.xlsx"} for i in range(ck.ITEMS_PER_CHUNK + 3)]
        ids, docs, metas = ck.checklist_chunks(items, [])
        self.assertEqual(len(ids), 2)
        self.assertEqual(metas[0]["project"], "P")


if __name__ == "__main__":
    unittest.main()
