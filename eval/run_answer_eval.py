"""
답변 품질 평가: eval/answer_questions.json의 실제 업무 질문으로 '검색 + Gemini 답변' 전체를 돌려
답변 형식과 출처 표시를 자동 점검하고, 사람이(또는 Claude가) 정확도를 채점할 수 있게 답변과 검색 근거를 저장한다.

자동 점검 항목
- sections: 답변에 '■ 1'~'■ 4' 섹션이 모두 있는지 (상세 답변만. --style slack이면 글자 수 chars를 본다)
- attach: --style slack에서 답변 끝 '[[첨부]]' 줄로 고른 파일명
- citations: 답변 속 [문서명 위치] 근거 표시 목록
- fabricated: 근거로 붙였는데 실제 검색 결과(8개 조각)에 없는 문서 = 지어낸 출처
- expect_rank: 정답 문서가 검색 결과 몇 번째 문서인지
- expect_cited: 정답 문서를 답변에서 근거로 붙였는지
- says_missing: '사내 자료에서 확인되지 않음'을 썼는지 (자료가 없는 질문은 반드시 써야 함)

구글 시트·엑셀 기록은 남기지 않는다(log_history=False). 무료 API 한도를 고려해 질문 사이에 쉰다.

실행:  python eval/run_answer_eval.py logs\\answer_eval_<날짜>.json [--sleep 6] [--only 1,5,24] [--style slack]
"""
import argparse
import json
import os
import re
import sys
import time

REPO = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, REPO)
os.chdir(REPO)

DOC_EXT = r"pdf|xlsx|xlsm|xls|pptx|ppt|docx|doc|hwp|hwpx|rfa|rvt|rte|txt|md|csv|dwg|nwd|ifc"
SECTION_RE = [re.compile(r"■\s*{0}\s*\.".format(n)) for n in range(1, 5)]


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


def norm(s):
    return re.sub(r"\s+", "", s or "").lower()


def matches(name, it):
    exp = it.get("expect") or []
    if exp and not any(norm(e) in norm(name) for e in exp):
        return False
    ext = it.get("expect_ext")
    if ext and not name.lower().endswith("." + ext):
        return False
    return bool(exp or ext)


FILE_RE = re.compile(r"(?:\[[^\[\]\n]{1,40}\]\s*)?[^\[\]\n,/]{1,200}?\.(?:" + DOC_EXT + r")\b", re.IGNORECASE)


def find_citations(answer):
    """[문서명 위치] 근거 표시에서 파일명을 뽑는다.
    파일명에 대괄호가 든 경우([BIM FACTORY] ...)와 한 괄호에 여러 파일을 쉼표·/로 넣은 경우도 처리한다."""
    out = []
    for m in re.finditer(r"\[((?:[^\[\]\n]|\[[^\[\]\n]*\])+)\]", answer or ""):
        for f in FILE_RE.finditer(m.group(1)):
            name = re.sub(r"^.*문서:\s*", "", f.group(0)).strip()
            out.append(name)
    return out


def listed_files(file_context):
    """'사내 서버 산출물 파일 목록'에 나온 파일명. 답변이 이 파일을 근거로 들어도 지어낸 출처가 아니다."""
    return [m.group(1).strip() for m in re.finditer(r"파일명:\s*([^|\n]+?)\s*\|", file_context or "")]


def check(it, answer, docs, files=()):
    cites = []
    for c in find_citations(answer):
        if c not in cites:
            cites.append(c)
    retrieved = {norm(d) for d in list(docs) + list(files)}
    # '[폴더명] 파일명'처럼 앞에 붙은 말은 허용: 실제 문서명으로 끝나면 지어낸 출처가 아니다
    fabricated = [c for c in cites if not any(norm(c).endswith(r) for r in retrieved)]
    rank = next((i + 1 for i, d in enumerate(docs) if matches(d, it)), None)
    return {
        "sections": sum(bool(r.search(answer)) for r in SECTION_RE),
        "citations": cites,
        "fabricated": fabricated,
        "expect_rank": rank,
        "expect_cited": any(matches(c, it) for c in cites),
        "says_missing": bool(re.search(r"(사내|자체)[^\n]{0,20}확인되지\s*않|전용\s*자료[는가]?\s*없|별도로\s*(존재하지\s*않|없)", answer)),
        "chars": len(answer),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out", nargs="?", default=os.path.join("logs", "answer_eval_{0}.json".format(time.strftime("%Y%m%d_%H%M"))))
    ap.add_argument("--sleep", type=float, default=6.0, help="질문 사이 대기(초), 무료 API 분당 한도 대비")
    ap.add_argument("--only", default="", help="일부만: 1부터 센 번호, 쉼표 구분")
    ap.add_argument("--style", default="detail", choices=["detail", "slack"], help="slack: 슬랙용 짧은 답변으로 평가")
    ap.add_argument("--questions", default=os.path.join("eval", "answer_questions.json"))
    args = ap.parse_args()

    from backend import bim_agent as A
    from backend import file_delivery

    with open(args.questions, encoding="utf-8") as f:
        items = json.load(f)
    if args.only:
        keep = {int(x) for x in args.only.split(",") if x.strip()}
        items = [it for n, it in enumerate(items, 1) if n in keep]
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    A.warm_up_embeddings()
    print("답변 모델:", A.PRIMARY_LLM_MODEL, "→ 대체:", ", ".join(A.FALLBACK_LLM_MODELS))

    rows = []
    for n, it in enumerate(items, 1):
        t = time.time()
        answer, ctx, fctx, err = "", "", "", ""
        for attempt in range(3):
            try:
                answer, ctx, fctx = A.get_ai_response(it["q"], chat_history=it.get("history"),
                                                      return_context=True, log_history=False,
                                                      answer_style=args.style)
                err = ""
                break
            except Exception as e:
                err = str(e)[:300]
                print("   [재시도 {0}] {1}".format(attempt + 1, err[:120]))
                time.sleep(30 * (attempt + 1))
        dt = time.time() - t
        docs = ranked_docs(ctx)
        row = {"no": n, "q": it["q"], "type": it.get("type", ""), "expect": it.get("expect"),
               "expect_ext": it.get("expect_ext"),
               "sec": round(dt, 1), "error": err, "retrieved": docs}
        attach = []
        if args.style == "slack":
            answer, attach = file_delivery.split_attachment_line(answer)
        row.update(check(it, answer, docs, listed_files(fctx)) if answer else {})
        row["attach"] = attach
        row["answer"] = answer
        row["context"] = ctx
        row["file_context"] = fctx[:3000]
        rows.append(row)
        print("{0:>2}. {1:5.1f}s rank={2} cited={3} fab={4} sec={5} chars={6} attach={7} {8}".format(
            n, dt, row.get("expect_rank") or "-", "Y" if row.get("expect_cited") else "N",
            len(row.get("fabricated") or []), row.get("sections", 0), row.get("chars", 0), len(attach), it["q"][:40]))
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump({"rows": rows}, f, ensure_ascii=False, indent=1)
        if n < len(items):
            time.sleep(args.sleep)

    ok = [r for r in rows if r.get("answer")]
    pos = [r for r in ok if r.get("expect") or r.get("expect_ext")]
    summary = {
        "n": len(rows),
        "answered": len(ok),
        "all_4_sections": sum(r["sections"] == 4 for r in ok),
        "with_any_citation": sum(bool(r["citations"]) for r in ok),
        "with_fabricated_citation": sum(bool(r["fabricated"]) for r in ok),
        "expect_cited": sum(r["expect_cited"] for r in pos),
        "expect_cited_of": len(pos),
        "negative_says_missing": "{0}/{1}".format(
            sum(r["says_missing"] for r in ok if r["type"] == "없음"), sum(r["type"] == "없음" for r in ok)),
        "view_template_says_missing": [r["says_missing"] for r in ok if "뷰 템플릿" in r["q"]],
        "avg_chars": round(sum(r["chars"] for r in ok) / max(1, len(ok))),
        "max_chars": max([r["chars"] for r in ok] or [0]),
        "with_attach": sum(bool(r.get("attach")) for r in ok),
        "avg_sec": round(sum(r["sec"] for r in ok) / max(1, len(ok)), 1),
    }
    print(json.dumps(summary, ensure_ascii=False))
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump({"summary": summary, "rows": rows}, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
