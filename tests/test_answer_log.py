import json
import os
import sys
import tempfile
import unittest

REPO_DIR = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
if REPO_DIR not in sys.path:
    sys.path.insert(0, REPO_DIR)

from backend import answer_log  # noqa: E402
sys.path.insert(0, os.path.join(REPO_DIR, "eval"))
import collect_feedback_cases as cfc  # noqa: E402


CONTEXT = """[근거 1] | 문서: 공동주택BIM적용지침(2024).pdf (p.12) | 분류: 지침
본문 ...
[근거 2] | 문서: LH공동주택BIM실무요령.pdf (p.3) | 분류: 실무
[근거 3] | 문서: 공동주택BIM적용지침(2024).pdf (p.20) | 분류: 지침
"""


class TestAnswerLog(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.answers = os.path.join(self.dir, "answer_log.jsonl")
        self.cases = os.path.join(self.dir, "feedback_cases.jsonl")

    def test_context_sources_keeps_rank_and_parentheses_in_name(self):
        self.assertEqual(answer_log.context_sources(CONTEXT),
                         ["공동주택BIM적용지침(2024).pdf", "LH공동주택BIM실무요령.pdf"])

    def test_record_and_find_answer(self):
        aid = answer_log.record_answer("질문", "답변 전문", ["a.pdf"], channel="#bim", requester="홍길동",
                                       path=self.answers)
        rec = answer_log.find_answer(aid, path=self.answers)
        self.assertEqual(rec["answer"], "답변 전문")
        self.assertEqual(rec["sources"], ["a.pdf"])
        self.assertIsNone(answer_log.find_answer("nope", path=self.answers))

    def test_last_rating_per_answer_wins(self):
        answer_log.record_feedback("bad", "x1", "q1", "a", ["s"], path=self.cases)
        answer_log.record_feedback("good", "x1", "q1", "a", ["s"], path=self.cases)
        answer_log.record_feedback("bad", "x2", "q2", "a", ["s"], path=self.cases)
        bad = answer_log.load_feedback_cases(rating="bad", path=self.cases)
        self.assertEqual([c["question"] for c in bad], ["q2"])

    def test_collect_and_merge_feedback_candidates(self):
        questions = os.path.join(self.dir, "questions.json")
        answer_q = os.path.join(self.dir, "answer_questions.json")
        candidates = os.path.join(self.dir, "feedback_candidates.json")
        with open(questions, "w", encoding="utf-8") as f:
            json.dump([{"q": "이미 있는 질문", "expect": ["x"]}], f, ensure_ascii=False)
        answer_log.record_feedback("bad", "a1", "이미 있는  질문", "", [], path=self.cases)
        answer_log.record_feedback("bad", "a2", "새 질문", "답", ["s.pdf"], path=self.cases)
        answer_log.record_feedback("good", "a3", "좋은 질문", "답", [], path=self.cases)

        added, total = cfc.collect(self.cases, questions, candidates)
        self.assertEqual((added, total), (1, 1))
        # 다시 모아도 중복으로 들어가지 않는다
        self.assertEqual(cfc.collect(self.cases, questions, candidates), (0, 1))

        with open(candidates, encoding="utf-8") as f:
            cand = json.load(f)
        self.assertEqual(cand[0]["sources_given"], ["s.pdf"])
        self.assertEqual(cfc.merge(False, questions, answer_q, candidates), 0)  # expect가 비면 넣지 않음
        cand[0]["expect"] = ["정답문서"]
        with open(candidates, "w", encoding="utf-8") as f:
            json.dump(cand, f, ensure_ascii=False)

        self.assertEqual(cfc.merge(True, questions, answer_q, candidates), 1)
        with open(questions, encoding="utf-8") as f:
            self.assertEqual(json.load(f)[-1], {"q": "새 질문", "expect": ["정답문서"]})
        with open(answer_q, encoding="utf-8") as f:
            self.assertEqual(json.load(f)[-1]["type"], "실사용피드백")
        with open(candidates, encoding="utf-8") as f:
            self.assertEqual(json.load(f), [])


if __name__ == "__main__":
    unittest.main()
