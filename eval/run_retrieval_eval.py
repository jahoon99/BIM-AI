"""
검색 품질 평가: eval/questions.json의 질문마다 검색 결과에 '정답 문서'가 몇 번째로 나오는지 잰다.
- 적중@3 / 적중@8: 정답 문서가 상위 3개 / 8개 문서 안에 있는 비율
- MRR: 정답 문서 순위의 역수 평균 (1등이면 1.0, 2등이면 0.5 ...)
AI 답변은 만들지 않으므로 Gemini 사용량을 쓰지 않는다.

실행:  python eval/run_retrieval_eval.py [결과파일.json]
"""
import json
import os
import sys
import time

REPO = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, REPO)
os.chdir(REPO)

from backend import bim_agent as A  # noqa: E402


def ranked_docs(context):
    docs = []
    for line in context.splitlines():
        if "| 문서: " in line:
            # 머리글: "문서: 파일명 (위치) | 분류: ..." - 파일명 안의 "(2026)" 같은 괄호에서 자르지 않게 마지막 " (" 앞까지
            rest = line.split("| 문서: ", 1)[1].split(" | 분류:", 1)[0]
            name = rest.rsplit(" (", 1)[0].strip() if rest.endswith(")") else rest.strip()
            if name not in docs:
                docs.append(name)
    return docs


def main():
    with open(os.path.join(REPO, "eval", "questions.json"), encoding="utf-8") as f:
        items = json.load(f)
    A.warm_up_embeddings()
    rows, mrr, hit3, hit8, total_t = [], 0.0, 0, 0, 0.0
    for it in items:
        t = time.time()
        ctx = A.search_manuals(it["q"], top_k=8)
        dt = time.time() - t
        total_t += dt
        docs = ranked_docs(ctx)
        rank = next((i + 1 for i, d in enumerate(docs) if any(e in d for e in it["expect"])), None)
        if rank:
            mrr += 1.0 / rank
            hit3 += rank <= 3
            hit8 += rank <= 8
        rows.append({"q": it["q"], "rank": rank, "sec": round(dt, 2), "top3": docs[:3]})
        print("{0:>4} {1:5.2f}s  {2}".format(rank or "-", dt, it["q"]))
    n = len(items)
    summary = {"n": n, "hit@3": round(hit3 / n, 3), "hit@8": round(hit8 / n, 3),
               "mrr": round(mrr / n, 3), "avg_sec": round(total_t / n, 2)}
    print(json.dumps(summary, ensure_ascii=False))
    if len(sys.argv) > 1:
        with open(sys.argv[1], "w", encoding="utf-8") as f:
            json.dump({"summary": summary, "rows": rows}, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
