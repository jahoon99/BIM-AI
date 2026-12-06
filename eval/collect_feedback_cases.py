"""
슬랙에서 👎를 받은 실제 질문을 평가 질문 후보로 모은다.

1단계 (모으기):  python eval/collect_feedback_cases.py
    logs/feedback_cases.jsonl의 👎 사례 중 아직 평가셋(eval/questions.json)에 없는 질문을
    eval/feedback_candidates.json에 추가한다. 이미 후보 파일에 있는 항목(직접 고친 내용 포함)은 그대로 둔다.
    각 후보에는 그때 검색된 참조 문서(sources_given)와 답변 앞부분이 함께 들어간다.

2단계 (사람이 검토): eval/feedback_candidates.json을 열어 정답 문서가 있는 질문의 "expect"에
    정답 파일명의 일부(예: "공동주택BIM적용지침")를 적는다. 평가에 넣지 않을 질문은 "skip": true.

3단계 (평가셋에 넣기):  python eval/collect_feedback_cases.py --merge [--answer-set]
    expect가 채워진 후보를 eval/questions.json(검색 평가)에 추가하고 후보 파일에서 뺀다.
    --answer-set을 붙이면 eval/answer_questions.json(답변 평가)에도 type "실사용피드백"으로 추가한다.

후보·평가 파일은 실제 사내 질문이 들어 있어 git에 올라가지 않는다(*.json 무시 규칙).
"""
import argparse
import json
import os
import sys

REPO = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, REPO)

from backend import answer_log  # noqa: E402

EVAL_DIR = os.path.join(REPO, "eval")
QUESTIONS_PATH = os.path.join(EVAL_DIR, "questions.json")
ANSWER_QUESTIONS_PATH = os.path.join(EVAL_DIR, "answer_questions.json")
CANDIDATES_PATH = os.path.join(EVAL_DIR, "feedback_candidates.json")


def _load(path, default):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _save(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _norm(q):
    return " ".join((q or "").split())


def collect(cases_path=None, questions_path=QUESTIONS_PATH, candidates_path=CANDIDATES_PATH):
    known = {_norm(it.get("q")) for it in _load(questions_path, [])}
    candidates = _load(candidates_path, [])
    known |= {_norm(c.get("q")) for c in candidates}
    added = 0
    for case in answer_log.load_feedback_cases(rating="bad", path=cases_path):
        q = _norm(case.get("question"))
        if not q or q in known:
            continue
        known.add(q)
        candidates.append({
            "q": q,
            "expect": [],
            "skip": False,
            "sources_given": case.get("sources", []),
            "answer_head": (case.get("answer") or "")[:400],
            "time": case.get("time", ""),
            "requester": case.get("requester", ""),
            "id": case.get("id", ""),
        })
        added += 1
    _save(candidates_path, candidates)
    return added, len(candidates)


def merge(answer_set=False, questions_path=QUESTIONS_PATH, answer_questions_path=ANSWER_QUESTIONS_PATH,
          candidates_path=CANDIDATES_PATH):
    candidates = _load(candidates_path, [])
    ready = [c for c in candidates if c.get("expect") and not c.get("skip")]
    rest = [c for c in candidates if c not in ready and not c.get("skip")]
    if not ready:
        return 0
    questions = _load(questions_path, [])
    questions += [{"q": c["q"], "expect": c["expect"]} for c in ready]
    _save(questions_path, questions)
    if answer_set:
        aq = _load(answer_questions_path, [])
        aq += [{"q": c["q"], "type": "실사용피드백", "expect": c["expect"]} for c in ready]
        _save(answer_questions_path, aq)
    _save(candidates_path, rest)
    return len(ready)


def main():
    ap = argparse.ArgumentParser(description="👎 받은 실제 질문을 평가 질문 후보로 모으기")
    ap.add_argument("--merge", action="store_true", help="expect가 채워진 후보를 평가셋에 추가")
    ap.add_argument("--answer-set", action="store_true", help="--merge 때 답변 평가셋에도 추가")
    args = ap.parse_args()
    if args.merge:
        n = merge(answer_set=args.answer_set)
        print("[평가셋 추가] {0}개 질문을 eval/questions.json{1}에 넣었습니다.".format(
            n, "·answer_questions.json" if args.answer_set else ""))
    else:
        added, total = collect()
        print("[후보 모으기] 새 👎 질문 {0}개 추가 / 후보 총 {1}개 -> {2}".format(added, total, CANDIDATES_PATH))
        if total:
            print("  후보 파일에서 정답 문서(expect)를 채운 뒤 --merge로 평가셋에 넣으세요.")


if __name__ == "__main__":
    main()
