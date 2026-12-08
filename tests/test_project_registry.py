import os
import sys
import unittest

REPO_DIR = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
if REPO_DIR not in sys.path:
    sys.path.insert(0, REPO_DIR)

from data_pipeline import project_registry as pr

ROOT = "R"
TREE = {
    "R": ["BF-2025", "BF-2026", "BF-DB"],
    "R/BF-2025": ["06_SK에코플랜트_구로 데이터센터 신축공사", "99_발주처명_복사해서 폴더 쓰세요"],
    "R/BF-2026": ["04_SKEP_키움 파이낸스 스퀘어", "10_SKEP_노량진2 재정비 촉진구역 주택재개발 정비사업",
                  "78_SKEP_오류DC", "95_SKEP_구조 보강보수 영상 제작"],
}


def _ld(p):
    return TREE[p.replace("\\", "/")]


def _isdir(p):
    return True


class RegistryTest(unittest.TestCase):
    def setUp(self):
        data = pr.build_registry(ROOT, {"04_SKEP_키움 파이낸스 스퀘어": {"aliases": ["키움"]}}, listdir=_ld, isdir=_isdir)
        self.reg = pr.Registry(data)

    def test_split_and_use(self):
        self.assertEqual(pr.split_project_dir("04_SKEP_키움 파이낸스 스퀘어"), ("04", "SKEP", "키움 파이낸스 스퀘어"))
        self.assertEqual(pr.guess_use_type("구로 데이터센터 신축공사"), "데이터센터")
        self.assertEqual(pr.guess_use_type("오류DC"), "데이터센터")
        self.assertEqual(pr.guess_use_type("노량진2 재정비 촉진구역 주택재개발"), "공동주택")
        self.assertEqual(pr.guess_use_type("키움 파이낸스 스퀘어"), "업무·상업시설")

    def test_template_folders_skipped(self):
        self.assertEqual(len(self.reg), 5)

    def test_excluded_folder_dropped(self):
        data = pr.build_registry(ROOT, {"78_SKEP_오류DC": {"exclude": True}}, listdir=_ld, isdir=_isdir)
        reg = pr.Registry(data)
        self.assertEqual(len(reg), 4)
        self.assertEqual(reg.match_text("오류DC 검토"), [])
        self.assertTrue(reg.is_excluded("R\\BF-2026\\78_SKEP_오류DC\\06 작성자료\\검토리스트.xlsx"))
        self.assertFalse(reg.is_excluded("R/BF-2026/04_SKEP_키움 파이낸스 스퀘어/06 작성자료/a.xlsx"))

    def test_generic_words_are_not_aliases(self):
        p = next(p for p in self.reg.projects if p["folder"].startswith("95_"))
        self.assertNotIn("구조", p["aliases"])
        self.assertEqual(self.reg.match_text("구조 도면 오류 사례"), [])

    def test_query_filters(self):
        names, uses = self.reg.query_filters("키움 구조 검토 사례 알려줘")
        self.assertEqual(names, ["키움 파이낸스 스퀘어"])
        names, uses = self.reg.query_filters("노량진 토목 간섭")
        self.assertEqual(names, ["노량진2 재정비 촉진구역 주택재개발 정비사업"])
        names, uses = self.reg.query_filters("데이터센터 구조 도면에서 자주 나온 오류")
        self.assertEqual(names, [])
        self.assertEqual(uses, ["데이터센터"])

    def test_tag_from_path_and_text(self):
        path = "R\\BF-2026\\04_SKEP_키움 파이낸스 스퀘어\\06 작성자료\\a.xlsx"
        self.assertEqual(self.reg.tag(path=path), ("키움 파이낸스 스퀘어", "업무·상업시설"))
        self.assertEqual(self.reg.tag(text="구로데이터센터_BIM 검토보고서.pdf"), ("구로 데이터센터 신축공사", "데이터센터"))
        self.assertEqual(self.reg.tag(text="LH 지침.pdf", fallback_use="공동주택"), ("", "공동주택"))

    def test_normalize_use(self):
        self.assertEqual(pr.normalize_use("업무시설, 창고시설"), "업무·상업시설")
        self.assertEqual(pr.normalize_use("일반건축"), "")


if __name__ == "__main__":
    unittest.main()
