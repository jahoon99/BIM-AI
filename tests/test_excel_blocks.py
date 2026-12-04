import os
import sys
import unittest

REPO_DIR = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
if REPO_DIR not in sys.path:
    sys.path.insert(0, REPO_DIR)

from data_pipeline.hybrid_server_sync import excel_sheet_blocks


class TestExcelBlocks(unittest.TestCase):
    def test_header_is_repeated_on_every_block(self):
        rows = [("수량산출서", None, None, None), (None, None, None, None),
                ("층", "부재", "콘크리트(㎥)", "거푸집(㎡)")]
        rows += [("B{0}F".format(i % 3 + 1), "벽체-{0}".format(i), 12.3456 + i, 40.0 + i) for i in range(200)]
        blocks = excel_sheet_blocks("골조수량", rows)
        self.assertGreater(len(blocks), 3)
        for loc, text in blocks:
            self.assertTrue(loc.startswith("시트:골조수량 (행 "))
            self.assertIn("[항목] 층 | 부재 | 콘크리트(㎥) | 거푸집(㎡)", text)
            self.assertLessEqual(len(text), 1200)
        self.assertIn("12.346", blocks[0][1])  # 긴 소수는 셋째 자리까지

    def test_empty_sheet(self):
        self.assertEqual(excel_sheet_blocks("빈시트", [(None, None), ()]), [])


if __name__ == "__main__":
    unittest.main()
