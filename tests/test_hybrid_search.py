import os
import sys
import tempfile
import unittest

REPO_DIR = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
if REPO_DIR not in sys.path:
    sys.path.insert(0, REPO_DIR)

from backend.hybrid_search import HybridSearcher, tokenize
from data_pipeline import vector_store as vs


class TestHybridSearch(unittest.TestCase):
    def setUp(self):
        _, self.col, _ = vs.open_collection(tempfile.mkdtemp())
        rows = [
            ("a1", "키움사옥 검토보고.pdf", "철골 SPS 구조 도서 변경사항"),
            ("a2", "키움사옥 검토보고.pdf", "버림콘크리트 수량 산출"),
            ("b1", "LH공동주택BIM실무요령.pdf", "단위세대 설계검토 시 마감 높이와 옵션 간섭을 확인한다"),
            ("c1", "상봉역 청년주택 거푸집_최종 보고서.pdf", "거푸집 BIM 수량과 하도급 기성 내역 비교"),
            ("d1", "LH공동주택BIM실무요령.pdf", "수량산출서 양식은 공종별 수량산출서 작성 기준에 따른다. 수량산출서 양식 예시"),
            ("e1", "무교다동 골조 수량산출서.xlsx", "시트 총괄 콘크리트 거푸집 철근 수량"),
        ]
        self.col.upsert(ids=[r[0] for r in rows], documents=[r[2] for r in rows],
                        metadatas=[{"file_name": r[1], "location": "p.1"} for r in rows],
                        embeddings=[[1.0, float(i), 0.5] for i in range(len(rows))])
        self.s = HybridSearcher(lambda: self.col, lambda q: None)

    def names(self, q, **kw):
        return [m["file_name"] for _, m, _ in self.s.search(q, use_dense=False, **kw)]

    def test_korean_bigrams_ignore_particles(self):
        self.assertIn("세대", tokenize("단위세대의"))
        self.assertEqual(self.names("단위세대 설계검토 중점은?")[0], "LH공동주택BIM실무요령.pdf")

    def test_project_name_in_file_name_wins(self):
        self.assertEqual(self.names("상봉역 기성 비교 결과")[0], "상봉역 청년주택 거푸집_최종 보고서.pdf")

    def test_form_query_prefers_spreadsheets(self):
        self.assertEqual(self.names("수량산출서")[0], "LH공동주택BIM실무요령.pdf")
        got = self.names("수량산출서 양식 있어?")
        self.assertEqual(got[0], "무교다동 골조 수량산출서.xlsx")
        self.assertEqual(len(got), len(set(got)))

    def test_target_files_restricts_results(self):
        got = self.names("수량", target_files=["키움사옥 검토보고.pdf"])
        self.assertTrue(got and set(got) == {"키움사옥 검토보고.pdf"})


if __name__ == "__main__":
    unittest.main()
