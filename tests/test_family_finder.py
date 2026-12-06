import json
import os
import sys
import tempfile
import unittest

REPO_DIR = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
if REPO_DIR not in sys.path:
    sys.path.insert(0, REPO_DIR)

from backend import family_finder as ff
from data_pipeline import family_index as fi


def fam(name, vf, disc, cat, types=(), params=(), makers=()):
    return {
        "name": name, "file_name": name + ".rfa", "version_folder": vf,
        "revit_version": vf.replace("ver_", ""), "discipline": disc, "category": cat,
        "manufacturers": list(makers), "type_count": len(types),
        "types": [{"name": t, "params": []} for t in types],
        "type_param_names": list(params), "family_params": [],
        "server_path": "\\\\nas\\00_레빗_패밀리\\{0}\\{1}\\{2}.rfa".format(vf, disc, name),
    }


FAMS = [
    fam("BF_외여닫이문", "ver_2024", "건축", "문", ["900x2100", "1000x2100"], ["폭", "높이"]),
    fam("BF_양여닫이문", "ver_2026", "건축", "문", ["1800x2100"], ["폭", "높이"]),
    fam("BF_미서기창", "ver_2024", "건축", "창", ["1200x1500"], ["폭", "높이"]),
    fam("T-Bar 천장틀", "ver_2024", "건축", "일반 모델", ["M-Bar"]),
    fam("구조_RC기둥", "ver_2024", "구조", "구조 기둥", ["500x500"], ["b", "h"]),
    fam("엘보_용접", "ver_2024", "MEP", "Pipe Fittings", ["표준"], ["공칭 지름"]),
    fam("LED 다운라이트", "ver_2026", "MEP", "조명 기구", ["6인치"], makers=["삼성"]),
]


def names(q, fams=FAMS, limit=15):
    return [f["name"] for f in ff.find_families(fams, q, limit=limit)[2]]


class TestFamilyFinder(unittest.TestCase):
    def test_family_query_detection(self):
        self.assertTrue(ff.is_family_query("T-Bar 패밀리 어디 있어?"))
        self.assertTrue(ff.is_family_query("문 family 위치"))
        self.assertFalse(ff.is_family_query("상봉역 거푸집 수량 알려줘"))

    def test_version_discipline_category_filters(self):
        self.assertEqual(names("2024 건축 문 패밀리 뭐 있어?"), ["BF_외여닫이문"])
        self.assertEqual(sorted(names("문 패밀리 어디 있어")), ["BF_양여닫이문", "BF_외여닫이문"])
        self.assertEqual(names("레빗 2026 조명 패밀리"), ["LED 다운라이트"])

    def test_korean_category_matches_english_category(self):
        self.assertEqual(names("배관 패밀리 있어?"), ["엘보_용접"])

    def test_korean_revit_labels_from_real_index(self):
        # 실제 서버 목록(한글판 레빗)에 나오는 카테고리 이름
        fams = [
            fam("세면기", "ver_2024", "MEP", "위생기구"),
            fam("게이트밸브", "ver_2024", "MEP", "배관 밸브류"),
            fam("티_용접", "ver_2024", "MEP", "배관 부속류"),
            fam("매입등", "ver_2024", "MEP", "조명 설비"),
            fam("분전반_A", "ver_2024", "MEP", "전기 시설물"),
            fam("주차블럭", "ver_2024", "부대토목", "주차장"),
            fam("가설울타리", "ver_2024", "가설", "특수 시설물"),
        ]
        self.assertEqual(names("위생기구 패밀리", fams), ["세면기"])
        self.assertEqual(names("밸브 패밀리", fams), ["게이트밸브"])
        self.assertEqual(sorted(names("배관 패밀리", fams)), ["게이트밸브", "티_용접"])
        self.assertEqual(names("조명 패밀리", fams), ["매입등"])
        self.assertEqual(names("분전반 패밀리", fams), ["분전반_A"])
        self.assertEqual(names("주차 패밀리", fams), ["주차블럭"])
        self.assertEqual(names("특수시설물 패밀리", fams), ["가설울타리"])

    def test_name_search_with_particles(self):
        self.assertEqual(names("T-Bar 패밀리는 어디에 있어?")[0], "T-Bar 천장틀")
        self.assertEqual(names("RC기둥 패밀리를 찾아줘")[0], "구조_RC기둥")

    def test_unmatched_words_are_dropped_not_fatal(self):
        cond, total, _ = ff.find_families(FAMS, "예쁜 창 패밀리 있어?")
        self.assertEqual(total, 1)
        self.assertIn("예쁜", cond["ignored_words"])

    def test_category_fallback_to_name(self):
        fams = [fam("BF_계단_철골", "ver_2024", "건축", "일반 모델")]
        cond, total, top = ff.find_families(fams, "계단 패밀리 있어?")
        self.assertEqual((total, top[0]["name"]), (1, "BF_계단_철골"))
        self.assertTrue(cond["note"])

    def test_maker_and_type_name_search(self):
        self.assertEqual(names("삼성 패밀리"), ["LED 다운라이트"])
        self.assertEqual(names("1800x2100 패밀리"), ["BF_양여닫이문"])

    def test_format_has_path_and_counts(self):
        cond, total, top = ff.find_families(FAMS, "2024 패밀리", limit=2)
        text = ff.format_family_results(cond, total, top)
        self.assertIn("버전 2024", text)
        self.assertIn("5개 중 상위 2개", text)
        self.assertIn("서버 경로: \\\\nas\\00_레빗_패밀리\\ver_2024", text)
        empty = ff.format_family_results(*ff.find_families(FAMS, "2022 문 패밀리"))
        self.assertIn("없음", empty)

    def test_context_reads_index_file_and_skips_other_questions(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "idx.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump({"schema_version": 1, "families": FAMS}, f, ensure_ascii=False)
        self.assertIn("BF_미서기창", ff.family_search_context("창 패밀리 어디 있어?", p))
        self.assertEqual(ff.family_search_context("간섭 검토 절차", p), "")
        self.assertEqual(ff.family_search_context("창 패밀리", os.path.join(d, "none.json")), "")


class TestFamilyIndexBuild(unittest.TestCase):
    def setUp(self):
        self.root = os.path.join(tempfile.mkdtemp(), "00_레빗_패밀리")
        for rel in ("ver_2024/건축/BF_문.rfa", "ver_2024/건축/BF_문.0001.rfa",
                    "ver_2026/MEP/엘보.rfa", "ver_2026/MEP/readme.txt"):
            p = os.path.join(self.root, *rel.split("/"))
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as f:
                f.write(b"x")
        self.out = os.path.join(os.path.dirname(self.root), "idx.json")
        self.calls = []

    def parse(self, path, rel_path=""):
        self.calls.append(path)
        if path.endswith("엘보.rfa"):
            return None
        return {"name": "BF_문", "category": "문", "revit_version": "2024", "version_folder": "ver_2024",
                "discipline": "건축", "manufacturers": [],
                "types": [("900x2100", ["폭=900mm", "높이=2100mm"])], "family_params": ["치수: 문틀 깊이=150mm"]}

    def test_build_and_reuse(self):
        total, parsed, failed = fi.build_family_index(self.root, self.out, parse_fn=self.parse, verbose=False)
        self.assertEqual((total, parsed, failed), (2, 2, []))
        with open(self.out, encoding="utf-8") as f:
            fams = {r["name"]: r for r in json.load(f)["families"]}
        self.assertEqual(fams["BF_문"]["type_param_names"], ["폭", "높이"])
        # PartAtom을 못 읽은 파일도 폴더 정보로 남는다
        self.assertEqual((fams["엘보"]["version_folder"], fams["엘보"]["discipline"]), ("ver_2026", "MEP"))
        # 바뀐 파일이 없으면 다시 읽지 않는다
        self.calls.clear()
        _, parsed2, _ = fi.build_family_index(self.root, self.out, parse_fn=self.parse, verbose=False)
        self.assertEqual((parsed2, self.calls), (0, []))


if __name__ == "__main__":
    unittest.main()
