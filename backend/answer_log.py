"""
실사용 답변·피드백 기록 (PC 로컬, logs/ 폴더는 git에 올라가지 않음).

- logs/answer_log.jsonl      : 슬랙 답변마다 1줄 (답변ID, 일시, 채널, 요청자, 질문, 답변 전문, 검색된 참조 문서)
- logs/feedback_cases.jsonl  : 👍/👎를 누를 때마다 1줄 (답변ID, 평가, 질문, 답변 전문, 참조 문서)
  → 👎 사례는 eval/collect_feedback_cases.py로 평가 질문 후보로 모은다.

구글 시트 '답변_피드백' 탭과 logs/answer_feedback.csv 기록은 backend/bim_agent.log_answer_feedback이 맡는다.
"""
import datetime
import json
import os
import threading
import uuid

BASE_DIR = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
LOG_DIR = os.path.join(BASE_DIR, "logs")
ANSWER_LOG_PATH = os.path.join(LOG_DIR, "answer_log.jsonl")
FEEDBACK_CASES_PATH = os.path.join(LOG_DIR, "feedback_cases.jsonl")

_LOCK = threading.Lock()


def context_sources(context, limit=8):
    """search_manuals가 돌려준 근거 묶음에서 문서명을 순위대로 뽑는다 (eval/run_retrieval_eval.ranked_docs와 같은 규칙)."""
    docs = []
    for line in (context or "").splitlines():
        if "| 문서: " in line:
            # 머리글: "문서: 파일명 (위치) | 분류: ..." - 파일명 안의 "(2026)" 같은 괄호에서 자르지 않게 마지막 " (" 앞까지
            rest = line.split("| 문서: ", 1)[1].split(" | 분류:", 1)[0]
            name = rest.rsplit(" (", 1)[0].strip() if rest.endswith(")") else rest.strip()
            if name and name not in docs:
                docs.append(name)
                if len(docs) >= limit:
                    break
    return docs


def _append_jsonl(path, record):
    with _LOCK:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")


def _read_jsonl(path):
    if not os.path.exists(path):
        return []
    out = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


def _now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def record_answer(question, answer, sources, channel="", requester="", path=None):
    """답변 1건을 남기고 답변ID를 돌려준다. 기록에 실패해도 답변은 계속 나가야 하므로 예외를 밖으로 내지 않는다."""
    answer_id = uuid.uuid4().hex[:12]
    try:
        _append_jsonl(path or ANSWER_LOG_PATH, {
            "id": answer_id, "time": _now(), "channel": channel, "requester": requester,
            "question": question or "", "answer": answer or "", "sources": list(sources or []),
        })
    except Exception as e:
        print("[답변 기록 오류]:", e)
    return answer_id


def find_answer(answer_id, path=None):
    """답변ID로 기록을 찾는다. 없으면 None."""
    if not answer_id:
        return None
    for rec in reversed(_read_jsonl(path or ANSWER_LOG_PATH)):
        if rec.get("id") == answer_id:
            return rec
    return None


def record_feedback(rating, answer_id, question, answer, sources, requester="", channel="", path=None):
    """👍/👎 1건을 남긴다. rating: 'good' | 'bad'"""
    rec = {
        "time": _now(), "rating": rating, "id": answer_id or "", "requester": requester, "channel": channel,
        "question": question or "", "answer": answer or "", "sources": list(sources or []),
    }
    try:
        _append_jsonl(path or FEEDBACK_CASES_PATH, rec)
    except Exception as e:
        print("[피드백 사례 기록 오류]:", e)
    return rec


def load_feedback_cases(rating=None, path=None):
    """피드백 사례 목록. 같은 답변에 여러 번 누른 경우 마지막 평가만 남긴다."""
    latest = {}
    order = []
    for rec in _read_jsonl(path or FEEDBACK_CASES_PATH):
        key = rec.get("id") or (rec.get("question"), rec.get("time"))
        if key not in latest:
            order.append(key)
        latest[key] = rec
    cases = [latest[k] for k in order]
    if rating:
        cases = [c for c in cases if c.get("rating") == rating]
    return cases
