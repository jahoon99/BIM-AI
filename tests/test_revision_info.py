import os
import sys
import unittest

REPO_DIR = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
if REPO_DIR not in sys.path:
    sys.path.insert(0, REPO_DIR)

from data_pipeline.evidence_consistency import UNSPECIFIED_LABEL, extract_revision_info


class TestExtractRevisionInfo(unittest.TestCase):
    def test_underscore_prefixed_revision_in_file_name(self):
        # 실자료: 무교다동_00_건물_골조 수량산출서_Rev00.xlsx (표지 D22 = '2025. 09. 03')
        self.assertEqual(extract_revision_info("무교다동_00_건물_골조 수량산출서_Rev00.xlsx"), "Rev.00")
        self.assertEqual(
            extract_revision_info("무교다동_00_건물_골조 수량산출서_Rev00.xlsx", "작성일 2025. 09. 03"),
            "Rev.00 (2025-09-03)",
        )

    def test_other_separators(self):
        self.assertEqual(extract_revision_info("보고서-Rev01.pdf"), "Rev.01")
        self.assertEqual(extract_revision_info("보고서 Rev.02.pdf"), "Rev.02")
        self.assertEqual(extract_revision_info("보고서_ver3.pptx"), "Ver.3")
        self.assertEqual(extract_revision_info("", "", "개정: Rev.02 (2026-04-15)"), "Rev.02 (2026-04-15)")

    def test_no_false_positive_inside_words(self):
        self.assertEqual(extract_revision_info("Preview1_report.pdf"), UNSPECIFIED_LABEL)
        self.assertEqual(extract_revision_info("Version2_report.pdf"), UNSPECIFIED_LABEL)
        self.assertEqual(extract_revision_info("Rev12abc.pdf"), UNSPECIFIED_LABEL)

    def test_unchanged_behaviour_for_dates_and_missing(self):
        self.assertEqual(extract_revision_info("2604_SKEP_구리 수택지구 주택재개발 정비사업_토목.pdf"), "2026.04")
        self.assertEqual(extract_revision_info("260901_키움_건축 수장공사(단열) 수량 비교표.xlsx"), "2026-09-01")
        self.assertEqual(extract_revision_info("공동주택_단위세대_설계검토보고서.pdf"), UNSPECIFIED_LABEL)


if __name__ == "__main__":
    unittest.main()
