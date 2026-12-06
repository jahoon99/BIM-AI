import os
import sys
import shutil
import tempfile
import unittest

REPO_DIR = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
if REPO_DIR not in sys.path:
    sys.path.insert(0, REPO_DIR)

from data_pipeline import storage_sorter as ss


def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


class TestClassify(unittest.TestCase):
    def check(self, name, expected, site="", review=False):
        target, _, needs_review = ss.classify(name, site)
        self.assertEqual(target, expected, name)
        self.assertEqual(needs_review, review, name)

    def test_rules(self):
        self.check("A현장_BIM 검토보고서.pdf", ss.F04)
        self.check("A현장_BIM 검토보고서 리스트_통합본.xlsx", ss.F05)
        self.check("A현장_검토보고_버림콘 수량 산출.pdf", ss.F04)
        self.check("A현장_설계 물량보고서_Rev01.pdf", ss.F06)
        self.check("A현장_골조수량산출서_R0.xlsx", ss.F06)
        self.check("A현장_BIM 기성내역서 비교.xlsx", ss.F06)
        self.check("2610 A현장 월간보고서.xlsx", ss.F04)
        self.check("A현장_업무현황보고서_240531.pdf", ss.F04)
        self.check("A현장_시퀀스 View.pdf", ss.F08)
        self.check("A현장_기술제안서_최종.pdf", ss.F08)
        self.check("A현장 공정 영상.mp4", ss.F08)
        self.check("A현장_ISSUE List.xlsx", ss.F05)
        self.check("B사_트림블커넥트 BCF 토픽 활용 프로세스.pdf", ss.F03)
        self.check("A현장_견적서.xlsx", ss.F07)
        self.check("A현장_ACC 2D.pdf", ss.F04)
        self.check("모델.rvt", ss.BIMFILE)

    def test_image_goes_to_project_subfolder(self):
        self.check("01_구조.jpg", ss.IMAGE_DIR + "/현장명", site="발주처_현장명")
        self.check("01_구조.jpg", ss.IMAGE_DIR + "/KT 경북 클라우드_DC", site="CJ대한통운_KT 경북 클라우드_DC")
        self.check("01_구조.jpg", ss.IMAGE_DIR + "/현장명만", site="현장명만")
        self.check("01_구조.jpg", ss.IMAGE_DIR, site="", review=True)

    def test_uncertain_cases_need_review(self):
        self.check("모델 패밀리.rfa", ss.FAMILY_DIR, review=True)
        self.check("메모.zip", "", review=True)
        self.check("무제.pdf", ss.F04, review=True)
        self.check("발표자료.pdf", ss.F08, site="C사_공정시뮬레이션", review=True)

    def test_site_folder_skips_year(self):
        self.assertEqual(ss.site_folder_of("2024년/A사_현장/파일.pdf"), "A사_현장")
        self.assertEqual(ss.site_folder_of("2025/파일.pdf"), "")
        self.assertEqual(ss.site_folder_of("파일.pdf"), "")


class TestPlanAndApply(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.archive = os.path.join(self.root, "99_bf_archive")
        self.inbox = os.path.join(self.archive, "00_storage")
        for d in (ss.F04, ss.F05, ss.F06, ss.F08):
            os.makedirs(os.path.join(self.archive, *d.split("/")))
        _write(os.path.join(self.archive, *ss.F04.split("/"), "기존 보고서.pdf"), b"same-bytes")
        _write(os.path.join(self.archive, *ss.F04.split("/"), "이름겹침 보고서.pdf"), b"old-version")
        site = os.path.join(self.inbox, "2026년", "A사_현장")
        _write(os.path.join(site, "A현장_검토보고서.pdf"), b"report")
        _write(os.path.join(site, "A현장_검토리스트.xlsx"), b"list")
        _write(os.path.join(site, "사본_보고서.pdf"), b"same-bytes")
        _write(os.path.join(site, "이름겹침 보고서.pdf"), b"new-version")
        _write(os.path.join(site, "01_뷰.jpg"), b"image")
        _write(os.path.join(site, "알수없음.zip"), b"zip")
        _write(os.path.join(site, "Thumbs.db"), b"x")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def by_name(self, rows):
        return {os.path.basename(r["원본"]): r for r in rows}

    def test_plan_changes_nothing_and_flags_review(self):
        before = sorted(ss._list_files(self.archive))
        rows = ss.build_plan(self.root)
        self.assertEqual(sorted(ss._list_files(self.archive)), before)
        r = self.by_name(rows)
        self.assertEqual(len(rows), 6)
        self.assertEqual((r["A현장_검토보고서.pdf"]["판단"], r["A현장_검토보고서.pdf"]["실행"]), (ss.ACTION_MOVE, "Y"))
        self.assertEqual(r["A현장_검토리스트.xlsx"]["대상폴더"], ss.F05)
        self.assertEqual(r["사본_보고서.pdf"]["판단"], ss.ACTION_DUP)
        self.assertEqual(r["사본_보고서.pdf"]["동일본"], ss.F04 + "/기존 보고서.pdf")
        self.assertEqual((r["이름겹침 보고서.pdf"]["판단"], r["이름겹침 보고서.pdf"]["실행"]), (ss.ACTION_REVIEW, "N"))
        self.assertEqual(r["01_뷰.jpg"]["대상폴더"], ss.IMAGE_DIR + "/현장")
        self.assertEqual(r["01_뷰.jpg"]["새폴더"], ss.IMAGE_DIR + "/현장")
        self.assertEqual(r["알수없음.zip"]["실행"], "N")

    def test_plan_roundtrip_and_apply(self):
        rows = ss.build_plan(self.root)
        xlsx, md = ss.write_plan(rows, self.root, stamp="test")
        self.assertTrue(os.path.isfile(md))
        self.assertEqual(ss.latest_plan(self.root), xlsx)
        rows = ss.load_plan(xlsx)
        res = ss.apply_plan(rows, self.root)

        f04 = os.path.join(self.archive, *ss.F04.split("/"))
        self.assertTrue(os.path.isfile(os.path.join(f04, "A현장_검토보고서.pdf")))
        self.assertTrue(os.path.isfile(os.path.join(self.archive, *ss.F05.split("/"), "A현장_검토리스트.xlsx")))
        self.assertTrue(os.path.isfile(os.path.join(self.archive, *ss.IMAGE_DIR.split("/"), "현장", "01_뷰.jpg")))
        with open(os.path.join(f04, "이름겹침 보고서.pdf"), "rb") as f:
            self.assertEqual(f.read(), b"old-version")
        site = os.path.join(self.inbox, "2026년", "A사_현장")
        self.assertFalse(os.path.exists(os.path.join(site, "사본_보고서.pdf")))
        self.assertTrue(os.path.isfile(os.path.join(site, "이름겹침 보고서.pdf")))
        self.assertTrue(os.path.isfile(os.path.join(site, "알수없음.zip")))
        self.assertEqual((res["moved"], res["deleted"], res["skipped"]), (3, 1, []))
        self.assertTrue(os.path.isfile(res["log_path"]))

    def test_user_edit_in_excel_is_applied(self):
        from openpyxl import load_workbook
        xlsx, _ = ss.write_plan(ss.build_plan(self.root), self.root, stamp="edit")
        wb = load_workbook(xlsx)
        ws = wb.active
        for row in ws.iter_rows(min_row=2):
            if row[3].value.endswith("알수없음.zip"):
                row[1].value = "Y"
                row[4].value = ss.F08
            if row[3].value.endswith("A현장_검토보고서.pdf"):
                row[1].value = "N"
        wb.save(xlsx)
        res = ss.apply_plan(ss.load_plan(xlsx), self.root)
        f08 = os.path.join(self.archive, *ss.F08.split("/"))
        self.assertTrue(os.path.isfile(os.path.join(f08, "알수없음.zip")))
        self.assertTrue(os.path.isfile(os.path.join(self.inbox, "2026년", "A사_현장", "A현장_검토보고서.pdf")))
        self.assertEqual(res["skipped"], [])

    def test_unapproved_new_folder_is_not_created(self):
        rows = ss.build_plan(self.root)
        for r in rows:
            if r["새폴더"]:
                r["실행"] = "N"
        img = [r for r in rows if r["원본"].endswith(".jpg")][0]
        img["실행"] = "Y"
        img["새폴더"] = ""
        res = ss.apply_plan([img], self.root)
        self.assertEqual(res["moved"], 0)
        self.assertFalse(os.path.isdir(os.path.join(self.archive, *ss.IMAGE_DIR.split("/"))))

    def test_changed_file_is_skipped(self):
        rows = ss.build_plan(self.root)
        r = self.by_name(rows)["A현장_검토보고서.pdf"]
        r["수정시각"] = "2000-01-01 00:00:00"
        res = ss.apply_plan([r], self.root)
        self.assertEqual(res["moved"], 0)
        self.assertEqual(len(res["skipped"]), 1)

    def test_dup_not_deleted_when_hash_differs(self):
        rows = ss.build_plan(self.root)
        r = self.by_name(rows)["사본_보고서.pdf"]
        _write(os.path.join(self.archive, *ss.F04.split("/"), "기존 보고서.pdf"), b"changed")
        res = ss.apply_plan([r], self.root)
        self.assertEqual(res["deleted"], 0)
        self.assertTrue(os.path.isfile(os.path.join(self.inbox, r["원본"])))

    def test_target_outside_archive_is_refused(self):
        rows = ss.build_plan(self.root)
        r = self.by_name(rows)["A현장_검토보고서.pdf"]
        for bad in ("../밖", "00_시스템인덱스", "C:/temp"):
            r["대상폴더"] = bad
            self.assertEqual(ss.apply_plan([r], self.root)["moved"], 0, bad)

    def test_empty_site_folder_removed_after_all_moved(self):
        only = os.path.join(self.inbox, "2025년", "B사_현장")
        _write(os.path.join(only, "B현장_검토보고서.pdf"), b"b-report")
        rows = [r for r in ss.build_plan(self.root) if r["원본"].startswith("2025년/")]
        ss.apply_plan(rows, self.root)
        self.assertFalse(os.path.exists(os.path.join(self.inbox, "2025년")))
        self.assertTrue(os.path.isdir(self.inbox))


if __name__ == "__main__":
    unittest.main()
