import json
import os
import sys
import tempfile
import unittest

REPO_DIR = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
if REPO_DIR not in sys.path:
    sys.path.insert(0, REPO_DIR)

from data_pipeline import rte_template_info as rti


class TestRteTemplateInfo(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.rte = os.path.join(self.dir, "BF_SM_프로젝트 템플릿 (2024).ver2.0.rte")
        info = {
            "revit_version": "2024",
            "view_templates": [
                {"name": "BF_건축_평면_1:100", "view_type": "FloorPlan", "scale": 100, "detail_level": "Medium",
                 "discipline": "건축", "filters": [{"name": "BF_벽_내력", "visible": True}],
                 "hidden_categories": ["가구", "조명기구"]},
                {"name": "BF_3D_간섭검토", "view_type": "ThreeD", "scale": 100, "filters": [], "hidden_categories": []},
            ] + [{"name": "BF_평면_{0}".format(i), "view_type": "FloorPlan", "filters": [], "hidden_categories": []}
                 for i in range(60)],
            "filters": [{"name": "BF_벽_내력", "categories": ["벽"]}],
            "project_parameters": [{"name": "BF_공종", "binding": "인스턴스", "categories_count": 30}],
            "views": {"FloorPlan": ["1F", "2F"], "DrawingSheet": ["A-101"]},
        }
        with open(rti.info_path(self.rte, self.dir), "w", encoding="utf-8") as f:
            json.dump(info, f, ensure_ascii=False)

    def test_blocks_describe_view_templates(self):
        blocks = rti.rte_blocks(self.rte, info_dir=self.dir)
        labels = [b[0] for b in blocks]
        self.assertEqual(labels[0], "개요")
        self.assertIn("뷰 템플릿 62개", blocks[0][1])
        tmpl = [b for b in blocks if b[0].startswith("뷰 템플릿")]
        self.assertGreater(len(tmpl), 1)  # 길면 여러 조각으로 나뉜다
        self.assertTrue(all("뷰 템플릿(View Template)" in t for _, t in tmpl))
        self.assertTrue(all(len(t) <= rti.BLOCK_CHARS + 200 for _, t in blocks))
        joined = "\n".join(t for _, t in blocks)
        self.assertIn("BF_건축_평면_1:100: FloorPlan / 축척 1:100", joined)
        self.assertIn("숨긴 카테고리 2개", joined)
        self.assertIn("BF_공종 (인스턴스", joined)

    def test_missing_json_gives_no_blocks(self):
        self.assertEqual(rti.rte_blocks(os.path.join(self.dir, "없음.rte"), info_dir=self.dir), [])


if __name__ == "__main__":
    unittest.main()
