import os
import sys
import unittest

REPO_DIR = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
if REPO_DIR not in sys.path:
    sys.path.insert(0, REPO_DIR)

from backend import file_delivery as fd

NAS = "\\\\172.17.100.2\\Data\\PROJECT\\01_BIMFACTORY\\BF-DB\\99 bf_ai_assistant"


class WantsFilesTest(unittest.TestCase):
    def test_file_requests(self):
        q = "사내에서 공동주택 디지털목업이나, 공동주택 단위세대 작업한 레빗파일이랑 관련 자료있으면 찾아서 제공해줘"
        self.assertTrue(fd.wants_files(q))
        self.assertTrue(fd.wants_model_files(q))
        self.assertTrue(fd.wants_files("LH 지침 pdf 보내줘"))
        self.assertTrue(fd.wants_files("2024 문 패밀리 파일 주세요"))

    def test_plain_questions(self):
        self.assertFalse(fd.wants_files("간섭검토 절차 알려줘"))
        self.assertFalse(fd.wants_files("LOD 300이 뭐야?"))
        self.assertFalse(fd.wants_model_files("간섭검토 절차 알려줘"))


class AttachmentLineTest(unittest.TestCase):
    def test_split(self):
        ans = "*결론*\n• 항목 [a.pdf p.1]\n\n[[첨부]] 단위세대_84A.rvt ; 금호건설_청주사직_단위세대 디지털목업_59C.pdf"
        clean, names = fd.split_attachment_line(ans)
        self.assertNotIn("[[첨부]]", clean)
        self.assertTrue(clean.endswith("[a.pdf p.1]"))
        self.assertEqual(names, ["단위세대_84A.rvt", "금호건설_청주사직_단위세대 디지털목업_59C.pdf"])

    def test_bold_or_bullet_wrapped(self):
        clean, names = fd.split_attachment_line("답\n*[[첨부]]: a.rvt | b.pdf*")
        self.assertEqual(names, ["a.rvt", "b.pdf"])
        self.assertEqual(clean, "답")

    def test_none(self):
        clean, names = fd.split_attachment_line("답만 있음")
        self.assertEqual((clean, names), ("답만 있음", []))


class ModelSearchTest(unittest.TestCase):
    RECS = [
        {"file_name": "청주사직_단위세대_84B.rvt", "project_name": "금호건설", "rel_path": "99_bf_archive/BIM_File_Folder/공동주택/청주사직_단위세대_84B.rvt",
         "server_path": NAS + "\\a\\청주사직_단위세대_84B.rvt", "size_mb": 80},
        {"file_name": "데이터센터_골조.rvt", "project_name": "DC", "rel_path": "x/데이터센터_골조.rvt", "server_path": "p2", "size_mb": 300},
        {"file_name": "문_외여닫이.rfa", "project_name": "공통", "rel_path": "x/공동주택/문_외여닫이.rfa", "server_path": "p3"},
        {"file_name": "금호건설_청주사직_단위세대 디지털목업_59C.pdf", "server_path": "p4"},
    ]

    def test_finds_matching_model_only(self):
        got = fd.search_model_files(self.RECS, ["공동주택", "단위세대", "레빗파일", "자료"])
        self.assertEqual([r["file_name"] for r in got], ["청주사직_단위세대_84B.rvt"])

    def test_generic_words_do_not_match_everything(self):
        self.assertEqual(fd.search_model_files(self.RECS, ["레빗", "파일", "rvt"]), [])

    def test_format(self):
        txt = fd.format_model_results(fd.search_model_files(self.RECS, ["단위세대"]))
        self.assertIn("파일명: 청주사직_단위세대_84B.rvt", txt)
        self.assertIn("사내서버 경로: " + NAS, txt)
        self.assertIn("찾지", fd.format_model_results([]) + "찾지")


class ModelDisciplineTest(unittest.TestCase):
    KIWOOM = [{"file_name": n, "server_path": "p/" + n} for n in (
        "A_SK에코플랜트_키움 파이낸스스퀘어.rvt", "S_SK에코플랜트_키움 파이낸스스퀘어.rvt",
        "C_SK에코플랜트_키움 파이낸스스퀘어.rvt", "C_SK에코플랜트_키움 파이낸스스퀘어_부대토목.rvt",
        "BF_SM_프로젝트 패밀리 (2024).rvt")]

    def test_discipline_from_name(self):
        self.assertEqual(fd.model_discipline("A_SK에코플랜트_키움 파이낸스스퀘어.rvt"), "건축")
        self.assertEqual(fd.model_discipline("S_SK에코플랜트_키움 파이낸스스퀘어.rvt"), "구조")
        self.assertEqual(fd.model_discipline("C_SK에코플랜트_키움 파이낸스스퀘어.rvt"), "토목")
        self.assertEqual(fd.model_discipline("C_SK에코플랜트_키움 파이낸스스퀘어_부대토목.rvt"), "부대토목")
        self.assertEqual(fd.model_discipline("재료 라이브러리(2024).rvt"), "")

    def test_all_four_for_project(self):
        got = [r["file_name"] for r in fd.search_model_files(self.KIWOOM, ["키움", "레빗", "파일"])]
        self.assertEqual(len(got), 4)
        self.assertNotIn("BF_SM_프로젝트 패밀리 (2024).rvt", got)

    def test_discipline_ranks_first(self):
        got = fd.search_model_files(self.KIWOOM, ["키움", "구조", "모델"])
        self.assertEqual(got[0]["file_name"], "S_SK에코플랜트_키움 파이낸스스퀘어.rvt")
        got = fd.search_model_files(self.KIWOOM, ["키움", "부대토목"])
        self.assertEqual(got[0]["file_name"], "C_SK에코플랜트_키움 파이낸스스퀘어_부대토목.rvt")

    def test_format_shows_discipline(self):
        txt = fd.format_model_results(fd.search_model_files(self.KIWOOM, ["키움", "구조"]))
        self.assertIn("공종: 구조", txt)


class ResolveAndPlanTest(unittest.TestCase):
    def test_resolve_prefers_context_paths_and_tagged_names(self):
        ctx = "- 파일명: x | 사내서버 경로: {0}\\01_프로젝트_산출물\\[금호건설_공동주택_일반공법] 금호건설_59C.pdf\n".format(NAS)
        paths = fd.paths_in_context(ctx)
        file_map = {"84B.rvt": "Z:/84B.rvt", "금호건설_59C.pdf": "Z:/other.pdf"}
        got = fd.resolve_files(["금호건설_59C.pdf", "84B.rvt", "없는파일.rvt"], paths, file_map, exists=lambda p: True)
        self.assertEqual(got[0], ("금호건설_59C.pdf", paths[0]))
        self.assertEqual(got[1], ("84B.rvt", "Z:/84B.rvt"))
        self.assertEqual(len(got), 2)

    def test_resolve_skips_missing_files(self):
        self.assertEqual(fd.resolve_files(["a.rvt"], [], {"a.rvt": "Z:/a.rvt"}, exists=lambda p: False), [])

    def test_plan_uploads_by_size(self):
        sizes = {"a": 10, "b": 150, "c": 95, "d": 5}
        files = [(k, k) for k in "abcd"]
        up, big = fd.plan_uploads(files, max_file_mb=100, max_total_mb=100,
                                  getsize=lambda p: sizes[p] * 1024 * 1024)
        self.assertEqual([u[0] for u in up], ["a", "d"])
        self.assertEqual([b[0] for b in big], ["b", "c"])


if __name__ == "__main__":
    unittest.main()
