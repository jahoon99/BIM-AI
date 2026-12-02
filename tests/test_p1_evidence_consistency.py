import hashlib
import io
import json
import os
import sys
import unittest
import zipfile

import openpyxl
import pypdf

REPO_DIR = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
if REPO_DIR not in sys.path:
    sys.path.insert(0, REPO_DIR)

from data_pipeline.evidence_consistency import (
    UNSPECIFIED_LABEL,
    ArchiveSessionController,
    build_evidence_comparison_report,
    build_evidence_pdf,
    build_evidence_zip,
    select_evidence_bundle,
    verify_evidence_against_source,
)
from data_pipeline.hybrid_server_sync import scan_local_archive_to_index

SAMPLE_STORAGE_ROOT = os.path.abspath(
    os.path.join(REPO_DIR, "..", "..", "BF_AI_Assistant", "local_verification", "p1_evidence_match", "sample_archive")
)

SITE_A = "구리 수택지구 주택재개발 프로젝트"
SITE_B = "갈매역세권 A-2BL 공동주택 프로젝트"

SITE_A_MARKERS = ("GURI-A-84A-INSUL-145T", "GURI-A-84A-MEP-100", "448.20", "192.15", "124.80", "98.50")
SITE_B_MARKERS = ("GALMAE-B-59A-COND-30T", "GALMAE-B-74A-WP-300", "GALMAE-B-CORE-OPEN-600", "328.60", "72.40")
EXCLUDED_FILENAMES = (
    "공동주택BIM적용지침제정안_제3149호.pdf",
    "공동주택_단위세대_설계검토_표준양식.pdf",
    "구리_수택지구_공동주택_빈표지전용.pdf",
    "144A 확장형 단위세대_AS(기본)_ACC 2D시트뷰.pdf",
)


def _sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path_str):
    with open(path_str, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


class TestPriority1EvidenceConsistency(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not os.path.exists(SAMPLE_STORAGE_ROOT):
            raise unittest.SkipTest("로컬 검증 샘플 폴더가 없습니다: {0}".format(SAMPLE_STORAGE_ROOT))
        cls.scan_res = scan_local_archive_to_index(SAMPLE_STORAGE_ROOT)
        cls.catalog = cls.scan_res["catalog"]
        cls.slides = cls.scan_res["slides"]
        cls.quantities = cls.scan_res["quantities"]

    # ------------------------------------------------------------------
    # 기준 1. 영업용 근거 선정
    # ------------------------------------------------------------------
    def test_criterion1_sales_evidence_selection(self):
        bundle_ab = select_evidence_bundle(
            self.catalog,
            self.slides,
            self.quantities,
            sel_usages=["공동주택"],
            sel_tasks=["설계검토", "수량"],
        )

        # 예상 현장만 포함 (키움·무교다동 업무시설 혼입 0건)
        self.assertEqual(bundle_ab["projects"], sorted([SITE_A, SITE_B]))

        # 예상 장표 수: 현장 A 15장(실자료 토목 p.3~15 13장 + 단위세대 p.3,4 2장) + 현장 B 3장(p.2,3,4) = 18장
        self.assertEqual(len(bundle_ab["slides"]), 18)
        # 예상 수량 행 수: 현장 A 4행 + 현장 B 2행 = 6행
        self.assertEqual(len(bundle_ab["quantities"]), 6)

        # 발주처 지침·표준양식·빈표지전용·이미지전용·타용도 채택 건수 = 0건
        adopted_files = {s["parent_file"] for s in bundle_ab["slides"]} | {q["parent_file"] for q in bundle_ab["quantities"]}
        for ex_fn in EXCLUDED_FILENAMES:
            self.assertNotIn(ex_fn, adopted_files)
        self.assertFalse(any("키움" in f or "무교다동" in f for f in adopted_files))

        # 문서 태그만 물려받은 표지·목차·끝표지가 채택된 건수 = 0건
        for s in bundle_ab["slides"]:
            if s["parent_file"] == "2604_SKEP_구리 수택지구 주택재개발 정비사업_토목.pdf":
                self.assertNotIn(s["page_num"], (1, 2, 16))
            elif s["parent_file"] == "공동주택_단위세대_설계검토보고서.pdf" and s["project_name"] == SITE_A:
                self.assertIn(s["page_num"], (3, 4))
            elif s["parent_file"] == "공동주택_단위세대_설계검토보고서.pdf" and s["project_name"] == SITE_B:
                self.assertIn(s["page_num"], (2, 3, 4))

        # Excel 표지 시트가 수량 행으로 채택된 건수 = 0건
        self.assertEqual(sum(1 for q in bundle_ab["quantities"] if q["sheet_name"] == "표지"), 0)

    # ------------------------------------------------------------------
    # 기준 2. 원본 추적 (100% 확인, 미기재 처리, 0건이면 미확인)
    # ------------------------------------------------------------------
    def test_criterion2_source_traceability_apartment_and_real_excels(self):
        # 2-1) 공동주택 A+B 전체 채택 근거 24건(장표 18 + 수량 6) 100% 원본 대조
        bundle_ab = select_evidence_bundle(
            self.catalog,
            self.slides,
            self.quantities,
            sel_usages=["공동주택"],
            sel_tasks=["설계검토", "수량"],
        )
        audit_ab = verify_evidence_against_source(bundle_ab)
        self.assertEqual(audit_ab["total_adopted"], 24)
        self.assertEqual(audit_ab["verified_count"], 24)
        self.assertEqual(audit_ab["rate"], 1.0)
        self.assertEqual(audit_ab["verdict"], "충족")

        # 원본에 있는 동·층·세대타입·개정정보 vs 없는 항목 '미기재' 검증
        a_p3 = next(
            s for s in bundle_ab["slides"]
            if s["project_name"] == SITE_A and s["parent_file"] == "공동주택_단위세대_설계검토보고서.pdf" and s["page_num"] == 3
        )
        self.assertEqual(a_p3["building"], "101동")
        self.assertIn("5F~15F", a_p3["floor"])
        self.assertEqual(a_p3["unit_type"], "84A")
        self.assertEqual(a_p3["document_revision"], "Rev.02 (2026-04-15)")

        # 실자료 토목 보고서: 동·층·세대타입 원본에 없음 -> 미기재, 작성 표기 2026.04 유지
        real_civil_slides = [
            s for s in bundle_ab["slides"]
            if s["parent_file"] == "2604_SKEP_구리 수택지구 주택재개발 정비사업_토목.pdf"
        ]
        self.assertEqual(len(real_civil_slides), 13)
        for rs in real_civil_slides:
            self.assertEqual(rs["building"], UNSPECIFIED_LABEL)
            self.assertEqual(rs["floor"], UNSPECIFIED_LABEL)
            self.assertEqual(rs["unit_type"], UNSPECIFIED_LABEL)
            self.assertEqual(rs["document_revision"], "2026.04")

        # 현장 B 보고서: 개정정보 미기재, p.4는 동·층·세대타입 모두 미기재
        b_p2 = next(s for s in bundle_ab["slides"] if s["project_name"] == SITE_B and s["page_num"] == 2)
        self.assertEqual(b_p2["building"], "201동")
        self.assertEqual(b_p2["floor"], "7F")
        self.assertEqual(b_p2["unit_type"], "59A")
        self.assertEqual(b_p2["document_revision"], UNSPECIFIED_LABEL)

        b_p4 = next(s for s in bundle_ab["slides"] if s["project_name"] == SITE_B and s["page_num"] == 4)
        self.assertEqual(b_p4["building"], UNSPECIFIED_LABEL)
        self.assertEqual(b_p4["floor"], UNSPECIFIED_LABEL)
        self.assertEqual(b_p4["unit_type"], UNSPECIFIED_LABEL)
        self.assertEqual(b_p4["document_revision"], UNSPECIFIED_LABEL)

        # 현장 A 수량표 R7: 공용부 동·층·세대타입 미기재, 시트·셀·값·단위 확인
        a_q7 = next(q for q in bundle_ab["quantities"] if q["project_name"] == SITE_A and q["row_num"] == 7)
        self.assertEqual(a_q7["building"], UNSPECIFIED_LABEL)
        self.assertEqual(a_q7["floor"], UNSPECIFIED_LABEL)
        self.assertEqual(a_q7["unit_type"], UNSPECIFIED_LABEL)
        self.assertEqual(a_q7["cell_range"], "A7:K7")
        self.assertEqual(a_q7["value_cell"], "I7")
        self.assertAlmostEqual(a_q7["quantity_value"], 98.5)
        self.assertEqual(a_q7["unit"], "m³")

        # 2-2) 실자료 업무시설 수량산출서 3종 원본 추적 100% 확인
        bundle_office = select_evidence_bundle(
            self.catalog,
            self.slides,
            self.quantities,
            sel_usages=["업무시설"],
            sel_tasks=["수량"],
        )
        self.assertGreater(len(bundle_office["quantities"]), 0)
        audit_office = verify_evidence_against_source(bundle_office)
        self.assertEqual(audit_office["verified_count"], audit_office["total_adopted"])
        self.assertEqual(audit_office["verdict"], "충족")

        # 2-3) 채택 건수 0이면 '미확인' 판정
        empty_bundle = select_evidence_bundle(
            self.catalog, self.slides, self.quantities,
            sel_projects=[SITE_B], sel_usages=["공동주택"], sel_tasks=["공정시뮬레이션"]
        )
        audit_empty = verify_evidence_against_source(empty_bundle)
        self.assertEqual(audit_empty["total_adopted"], 0)
        self.assertEqual(audit_empty["verdict"], "미확인")

    # ------------------------------------------------------------------
    # 기준 3. 현장·필터 전환 (컨트롤러 + Streamlit AppTest 실세션 검증)
    # ------------------------------------------------------------------
    def test_criterion3_session_controller_transitions(self):
        state = {}
        ctrl = ArchiveSessionController(state)

        # 1) A 비교 리포트 생성
        b_a = select_evidence_bundle(
            self.catalog, self.slides, self.quantities,
            sel_projects=[SITE_A], sel_usages=["공동주택"], sel_tasks=["설계검토", "수량"]
        )
        ctrl.sync_selection(b_a)
        rep_a = build_evidence_comparison_report(b_a)
        ctrl.set_comparison_report(b_a, rep_a)
        self.assertIn("GURI-A-84A-INSUL-145T", ctrl.get_active_comparison_report(b_a))

        # 2) B로 전환 -> 이전 A 비교문 즉시 0건
        b_b = select_evidence_bundle(
            self.catalog, self.slides, self.quantities,
            sel_projects=[SITE_B], sel_usages=["공동주택"], sel_tasks=["설계검토", "수량"]
        )
        ctrl.sync_selection(b_b)
        self.assertEqual(ctrl.get_active_comparison_report(b_b), "")
        rep_b = build_evidence_comparison_report(b_b)
        ctrl.set_comparison_report(b_b, rep_b)
        self.assertIn("GALMAE-B-59A-COND-30T", ctrl.get_active_comparison_report(b_b))
        self.assertNotIn("GURI-A-84A-INSUL-145T", ctrl.get_active_comparison_report(b_b))

        # 3) B의 업무 필터 변경 (설계검토만) -> 이전 비교문 0건
        b_b_rev = select_evidence_bundle(
            self.catalog, self.slides, self.quantities,
            sel_projects=[SITE_B], sel_usages=["공동주택"], sel_tasks=["설계검토"]
        )
        ctrl.sync_selection(b_b_rev)
        self.assertEqual(ctrl.get_active_comparison_report(b_b_rev), "")
        self.assertEqual(len(b_b_rev["slides"]), 3)
        self.assertEqual(len(b_b_rev["quantities"]), 0)

        # 4) B의 업무 필터 변경 (수량만) -> 장표 0장, PDF None
        b_b_qty = select_evidence_bundle(
            self.catalog, self.slides, self.quantities,
            sel_projects=[SITE_B], sel_usages=["공동주택"], sel_tasks=["수량"]
        )
        ctrl.sync_selection(b_b_qty)
        pdf_qty, _ = build_evidence_pdf(b_b_qty)
        self.assertIsNone(pdf_qty)
        self.assertEqual(len(b_b_qty["quantities"]), 2)

        # 5) 결과 없는 조합 조회 -> 이전 비교문·PDF·ZIP 모두 없음
        b_empty = select_evidence_bundle(
            self.catalog, self.slides, self.quantities,
            sel_projects=[SITE_B], sel_usages=["공동주택"], sel_tasks=["공정시뮬레이션"]
        )
        ctrl.sync_selection(b_empty)
        self.assertTrue(b_empty["is_empty"])
        self.assertEqual(ctrl.get_active_comparison_report(b_empty), "")
        self.assertIsNone(build_evidence_pdf(b_empty)[0])
        self.assertIsNone(build_evidence_zip(b_empty)[0])

    def test_criterion3_streamlit_apptest_live_session(self):
        from streamlit.testing.v1 import AppTest

        prev_env = os.environ.get("BIM_LOCAL_ARCHIVE_ROOT")
        os.environ["BIM_LOCAL_ARCHIVE_ROOT"] = SAMPLE_STORAGE_ROOT
        try:
            at = AppTest.from_file(os.path.join(REPO_DIR, "frontend", "app.py"), default_timeout=30)
            at.run()
            self.assertFalse(at.exception, msg="Streamlit 초기 렌더링 예외: {0}".format(at.exception))

            # Step 1: 현장 A + 공동주택 + 설계검토/수량 선택 후 비교 리포트 생성
            at.multiselect(key="arch_sel_projects").select(SITE_A)
            at.multiselect(key="arch_sel_usages").select("공동주택")
            at.multiselect(key="arch_sel_tasks").select("설계검토").select("수량")
            at.run()
            at.button(key="btn_generate_comparison").click().run()
            self.assertFalse(at.exception)

            rep_a = at.session_state["multi_proj_summary_md"]
            self.assertIn("GURI-A-84A-INSUL-145T", rep_a)
            self.assertIn("448.20", rep_a)
            self.assertNotIn("GALMAE-B-59A-COND-30T", rep_a)

            # Step 2: 같은 세션에서 현장 B로 전환 -> 이전 A 비교문 잔존 0건
            at.multiselect(key="arch_sel_projects").set_value([SITE_B]).run()
            self.assertEqual(at.session_state["multi_proj_summary_md"], "")
            all_md_after_b = "\n".join(m.value for m in at.markdown)
            self.assertNotIn("GURI-A-84A-INSUL-145T", all_md_after_b)

            # B 비교 리포트 생성
            at.button(key="btn_generate_comparison").click().run()
            rep_b = at.session_state["multi_proj_summary_md"]
            self.assertIn("GALMAE-B-59A-COND-30T", rep_b)
            self.assertIn("328.60", rep_b)
            self.assertNotIn("GURI-A-84A-INSUL-145T", rep_b)

            # Step 3: B에서 업무 필터 변경 (수량만) -> 이전 비교문 잔존 0건
            at.multiselect(key="arch_sel_tasks").set_value(["수량"]).run()
            self.assertEqual(at.session_state["multi_proj_summary_md"], "")

            # Step 4: 결과 없는 조합(공정시뮬레이션) 조회 -> 이전 비교문 0건 + 다운로드 버튼 모두 비활성
            at.multiselect(key="arch_sel_tasks").set_value(["공정시뮬레이션"]).run()
            self.assertEqual(at.session_state["multi_proj_summary_md"], "")
            all_md_empty = "\n".join(m.value for m in at.markdown)
            self.assertNotIn("GALMAE-B-59A-COND-30T", all_md_empty)
            self.assertNotIn("GURI-A-84A-INSUL-145T", all_md_empty)
            # 빈 결과에서 PDF/ZIP 비활성 placeholder 버튼이 표시되어야 함
            disabled_labels = [b.label for b in at.button if b.disabled]
            self.assertIn("추출 가능한 PDF 장표 없음", disabled_labels)
            self.assertIn("다운로드할 산출물 없음", disabled_labels)
        finally:
            if prev_env is None:
                os.environ.pop("BIM_LOCAL_ARCHIVE_ROOT", None)
            else:
                os.environ["BIM_LOCAL_ARCHIVE_ROOT"] = prev_env

    # ------------------------------------------------------------------
    # 기준 4. 동명 파일과 산출물 일치 (A만, B만, A+B)
    # ------------------------------------------------------------------
    def _assert_three_artifacts_consistent(self, selected_projects, exp_projects, exp_slide_cnt, exp_qty_cnt, must_have_markers, must_not_have_markers):
        bundle = select_evidence_bundle(
            self.catalog,
            self.slides,
            self.quantities,
            sel_projects=selected_projects,
            sel_usages=["공동주택"],
            sel_tasks=["설계검토", "수량"],
        )
        self.assertEqual(bundle["projects"], sorted(exp_projects))
        self.assertEqual(len(bundle["slides"]), exp_slide_cnt)
        self.assertEqual(len(bundle["quantities"]), exp_qty_cnt)

        pdf_bytes, pdf_manifest = build_evidence_pdf(bundle)
        comp_md = build_evidence_comparison_report(bundle)
        zip_bytes, zip_manifest = build_evidence_zip(bundle, comparison_md=comp_md)

        self.assertIsNotNone(pdf_bytes)
        self.assertTrue(comp_md)
        self.assertIsNotNone(zip_bytes)

        # 1) 발췌 PDF 실제 열기 및 페이지별 본문 대조
        pdf_reader = pypdf.PdfReader(io.BytesIO(pdf_bytes))
        self.assertEqual(len(pdf_reader.pages), exp_slide_cnt)
        pdf_all_text = "\n".join((pg.extract_text() or "") for pg in pdf_reader.pages)

        # 2) 비교 리포트 본문 대조 (제외 문서 0건, 타 현장 0건)
        for ex_fn in EXCLUDED_FILENAMES:
            self.assertNotIn(ex_fn, comp_md)
        for m in must_have_markers:
            self.assertIn(m, comp_md)
        for bad in must_not_have_markers:
            self.assertNotIn(bad, comp_md)
            self.assertNotIn(bad, pdf_all_text)

        # 3) ZIP 실제 압축 해제 및 원본·발췌물·비교리포트·통합PDF 대조
        with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
            names = set(zf.namelist())
            self.assertIn("00_선택범위_근거매니페스트.json", names)
            self.assertIn("00_프로젝트별_산출물_AI비교분석.md", names)
            self.assertEqual(zf.read("00_프로젝트별_산출물_AI비교분석.md").decode("utf-8-sig"), comp_md)

            merged_arc = zip_manifest["merged_pdf_arcname"]
            self.assertIn(merged_arc, names)
            self.assertEqual(_sha256_bytes(zf.read(merged_arc)), _sha256_bytes(pdf_bytes))

            # 원본 파일 SHA-256 및 현장별 동명 파일 분리 확인
            self.assertEqual(len(zip_manifest["originals"]), len(bundle["source_files"]))
            for orig in zip_manifest["originals"]:
                self.assertIn(orig["project_name"], exp_projects)
                z_data = zf.read(orig["arcname"])
                self.assertEqual(_sha256_bytes(z_data), _sha256_file(orig["source_path"]))
                # 동명 PDF/Excel 본문이 실제로 해당 현장 것인지 직접 열어 확인
                if orig["file_name"] == "공동주택_단위세대_설계검토보고서.pdf":
                    z_pdf_txt = "\n".join(p.extract_text() or "" for p in pypdf.PdfReader(io.BytesIO(z_data)).pages)
                    if orig["project_name"] == SITE_A:
                        self.assertIn("GURI-A-84A-INSUL-145T", z_pdf_txt)
                        self.assertNotIn("GALMAE-B-59A-COND-30T", z_pdf_txt)
                    else:
                        self.assertIn("GALMAE-B-59A-COND-30T", z_pdf_txt)
                        self.assertNotIn("GURI-A-84A-INSUL-145T", z_pdf_txt)
                elif orig["file_name"] == "공동주택_단위세대_수량산출서.xlsx":
                    wb = openpyxl.load_workbook(io.BytesIO(z_data), data_only=True)
                    v_i4 = wb["단위세대_수량비교표"]["I4"].value
                    if orig["project_name"] == SITE_A:
                        self.assertAlmostEqual(float(v_i4), 448.2)
                    else:
                        self.assertAlmostEqual(float(v_i4), 328.6)

            # 발췌 장표 1장 PDF 전부 열어 본문 확인
            self.assertEqual(len(zip_manifest["excerpts"]), exp_slide_cnt)
            for ex in zip_manifest["excerpts"]:
                self.assertIn(ex["project_name"], exp_projects)
                ex_reader = pypdf.PdfReader(io.BytesIO(zf.read(ex["arcname"])))
                self.assertEqual(len(ex_reader.pages), 1)
                ex_txt = (ex_reader.pages[0].extract_text() or "").strip()
                orig_txt = (pypdf.PdfReader(ex["source_path"]).pages[ex["orig_page_num"] - 1].extract_text() or "").strip()
                self.assertEqual(ex_txt, orig_txt)

    def test_criterion4_same_filename_and_three_artifacts_all_three_cases(self):
        # Case 4-1: A만 선택
        self._assert_three_artifacts_consistent(
            selected_projects=[SITE_A],
            exp_projects=[SITE_A],
            exp_slide_cnt=15,
            exp_qty_cnt=4,
            must_have_markers=SITE_A_MARKERS,
            must_not_have_markers=SITE_B_MARKERS + (SITE_B,),
        )
        # Case 4-2: B만 선택
        self._assert_three_artifacts_consistent(
            selected_projects=[SITE_B],
            exp_projects=[SITE_B],
            exp_slide_cnt=3,
            exp_qty_cnt=2,
            must_have_markers=SITE_B_MARKERS,
            must_not_have_markers=SITE_A_MARKERS + (SITE_A,),
        )
        # Case 4-3: A와 B 함께 선택
        self._assert_three_artifacts_consistent(
            selected_projects=[SITE_A, SITE_B],
            exp_projects=[SITE_A, SITE_B],
            exp_slide_cnt=18,
            exp_qty_cnt=6,
            must_have_markers=SITE_A_MARKERS + SITE_B_MARKERS,
            must_not_have_markers=EXCLUDED_FILENAMES,
        )


if __name__ == "__main__":
    unittest.main()
