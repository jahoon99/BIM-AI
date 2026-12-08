"""
슬랙 답변에 실제 파일을 붙이기 위한 도우미 (무거운 라이브러리 없이 테스트할 수 있게 따로 둔다).

흐름
1. wants_files(질문): "레빗 파일 줘", "관련 자료 있으면 보내줘"처럼 파일을 달라는 질문인지 본다.
2. 레빗·나비스웍스 모델을 찾는 질문이면 search_model_files로 카탈로그에서 .rvt/.nwd 등을 골라 답변 재료에 넣는다.
3. AI는 답변 마지막 줄에 "[[첨부]] 파일명1 ; 파일명2"를 쓴다. split_attachment_line이 이 줄을 떼어 낸다.
4. resolve_files가 파일명을 서버 경로로 바꾸고, plan_uploads가 용량을 보고 첨부할 것과 경로만 안내할 것을 나눈다.
"""
import os
import re

MODEL_EXTS = {".rvt", ".rte", ".rft", ".nwd", ".nwc", ".nwf", ".ifc", ".dwg"}
FAMILY_EXT = ".rfa"

FILE_REQUEST_RE = re.compile(
    r"(파일|자료|원본|문서|도면|모델|레빗|revit|\.?rvt\b|\.?rfa\b|\.?rte\b|nwd|나비스|navis|ifc|pdf|엑셀|excel|템플릿|패밀리|보고서|양식|산출서)"
    r"[^\n]{0,40}?"
    r"(줘|주세요|주실|줄래|달라|제공|보내|첨부|공유|다운|받을|받고|필요해|있으면|찾아)",
    re.IGNORECASE,
)
MODEL_REQUEST_RE = re.compile(r"레빗|revit|\.?rvt\b|nwd|nwc|나비스|navis|ifc|모델\s*파일|모델링\s*파일|원본\s*모델", re.IGNORECASE)

# 모델 파일 점수 계산에서 뺄 말: 모든 파일에 걸리거나 요청 표현일 뿐인 단어
_GENERIC_WORDS = {
    "레빗", "revit", "rvt", "레빗파일", "파일", "파일이랑", "자료", "관련", "관련자료", "모델", "모델링", "원본", "찾아서",
    "찾아", "제공", "제공해줘", "주세요", "있으면", "사내", "사내에서", "작업", "작업한", "작업한레빗파일", "이랑", "그리고",
    "nwd", "navis", "나비스", "ifc", "줘", "보내줘", "첨부", "다운", "있는", "있나", "있어",
}

ATTACH_LINE_RE = re.compile(r"^[ \t>*_`•\-]*\[\[\s*첨부\s*\]\]\s*:?\s*(.*?)[ \t*_`]*$", re.MULTILINE)


def wants_files(query):
    """파일이나 자료를 보내 달라는 질문인지."""
    return bool(FILE_REQUEST_RE.search(query or ""))


def wants_model_files(query):
    """레빗·나비스웍스 등 모델 원본을 묻는 질문인지 (패밀리 .rfa 목록은 family_finder가 따로 맡는다)."""
    return bool(MODEL_REQUEST_RE.search(query or ""))


def split_attachment_line(answer):
    """답변에서 '[[첨부]] a ; b' 줄을 떼어 내고 (보여 줄 답변, 파일명 목록)을 돌려준다."""
    names = []
    for m in ATTACH_LINE_RE.finditer(answer or ""):
        for part in re.split(r"\s*[;|]\s*|\s*,\s+(?=[^,]*\.\w{2,5}\b)", m.group(1)):
            part = part.strip().strip("`'\"[]").strip()
            if part and part not in names and part not in ("없음", "-"):
                names.append(part)
    clean = ATTACH_LINE_RE.sub("", answer or "")
    clean = re.sub(r"\n{3,}", "\n\n", clean).strip()
    return clean, names


def _norm(s):
    return re.sub(r"\s+", "", s or "").lower()


def _record_path(rec):
    return rec.get("server_path") or rec.get("source_path") or rec.get("distributed_path") or rec.get("drive_link") or ""


# 모델 파일 공종: 파일명 앞 글자(A_, S_ ...) 또는 이름 속 단어로 판단한다. 질문에 공종이 있으면 그 파일을 먼저 보여 준다.
_DISCIPLINE_PREFIX = {"A": "건축", "S": "구조", "C": "토목", "M": "기계", "E": "전기", "F": "소방", "P": "설비", "L": "조경"}
_DISCIPLINE_WORDS = [
    ("부대토목", ["부대토목"]),
    ("토목", ["토목", "civil"]),
    ("구조", ["구조", "골조", "struct"]),
    ("건축", ["건축", "arch"]),
    ("기계", ["기계", "mep", "설비", "배관", "덕트"]),
    ("전기", ["전기", "통신"]),
    ("소방", ["소방"]),
    ("조경", ["조경"]),
]
_PREFIX_RE = re.compile(r"^([A-Za-z])[_\-\s]")


def model_discipline(fname):
    """모델 파일명에서 공종(건축/구조/토목/부대토목/기계...)을 추정한다. 모르면 빈 문자열."""
    base = os.path.basename(fname or "")
    low = base.lower()
    for label, words in _DISCIPLINE_WORDS:
        if label == "부대토목" and any(w in low for w in words):
            return label
    m = _PREFIX_RE.match(base)
    if m and m.group(1).upper() in _DISCIPLINE_PREFIX:
        return _DISCIPLINE_PREFIX[m.group(1).upper()]
    for label, words in _DISCIPLINE_WORDS:
        if any(w in low for w in words):
            return label
    return ""


def _query_disciplines(words):
    out = set()
    for w in words:
        for label, keys in _DISCIPLINE_WORDS:
            if any(k in w for k in keys):
                out.add(label)
    if "부대토목" in out and not any(w == "토목" for w in words):
        out.discard("토목")
    return out


def search_model_files(records, keywords, limit=8):
    """카탈로그 기록에서 질문 키워드에 맞는 모델 원본(.rvt/.nwd/.ifc 등)을 점수순으로 고른다."""
    words = [w.lower() for w in (keywords or []) if w and w.lower() not in _GENERIC_WORDS and len(w) >= 2]
    wanted = _query_disciplines(words)
    disc_words = {k for label, keys in _DISCIPLINE_WORDS for k in keys}
    # 공종 단어(구조, 건축 ...)는 파일명에 없어도(S_ 접두어) 공종으로 맞히므로 일반 점수에서는 뺀다
    words = [w for w in words if not any(k in w for k in disc_words)] or ([] if wanted else words)
    scored = []
    for rec in records or []:
        fname = rec.get("file_name") or os.path.basename(_record_path(rec))
        if os.path.splitext(fname)[1].lower() not in MODEL_EXTS:
            continue
        hay = "{0} {1} {2} {3}".format(fname, rec.get("rel_path") or rec.get("rel_folder", ""),
                                       rec.get("project_name", ""), rec.get("description", "")).lower()
        name_low = fname.lower()
        score = sum(3 if w in name_low else 1 for w in words if w in hay)
        disc = model_discipline(fname)
        if score > 0 or (not words and wanted):
            if wanted and disc in wanted:
                score += 5
            elif wanted and not words:
                continue
            rec = dict(rec)
            rec.setdefault("discipline", disc)
            scored.append((score, fname, rec))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [r for _, _, r in scored[:limit]]


def format_model_results(recs):
    if not recs:
        return "[레빗·나비스웍스 모델 원본 검색 결과]\n(질문에 맞는 모델 원본 파일(.rvt/.nwd 등)이 사내 서버 목록에 없음)"
    lines = ["[레빗·나비스웍스 모델 원본 검색 결과]"]
    for r in recs:
        fname = r.get("file_name") or os.path.basename(_record_path(r))
        lines.append("- 파일명: {0} | 공종: {1} | 프로젝트: {2} | 용량: {3}MB | 사내서버 경로: {4}".format(
            fname, r.get("discipline") or model_discipline(fname) or "-", r.get("project_name", "공통"),
            r.get("size_mb", "?"), _record_path(r)))
    return "\n".join(lines)


_PATH_IN_CONTEXT_RE = re.compile(r"(?:사내서버 경로|서버 경로):\s*([^\n|]+)")


def paths_in_context(*contexts):
    """답변 재료 문자열에 적힌 서버 경로들."""
    out = []
    for ctx in contexts:
        for m in _PATH_IN_CONTEXT_RE.finditer(ctx or ""):
            p = m.group(1).strip()
            if p and p not in out:
                out.append(p)
    return out


def resolve_files(names, context_paths, file_map, exists=os.path.exists, limit=5):
    """AI가 고른 파일명을 실제 경로로 바꾼다. 답변 재료에 나온 경로를 먼저, 없으면 전체 파일 목록에서 찾는다."""
    found = []
    seen = set()
    for name in names or []:
        if len(found) >= limit:
            break
        n = _norm(os.path.basename(name.replace("\\", "/")))
        if not n:
            continue
        hit = None
        if ("\\" in name or "/" in name) and exists(name):
            hit = name
        if hit is None:
            for p in context_paths or []:
                if _norm(os.path.basename(p.replace("\\", "/"))).endswith(n) and exists(p):
                    hit = p
                    break
        if hit is None:
            for fn, p in (file_map or {}).items():
                if _norm(fn) == n and exists(p):
                    hit = p
                    break
        if hit is None:
            for fn, p in (file_map or {}).items():
                if _norm(fn).endswith(n) and exists(p):
                    hit = p
                    break
        if hit and hit.lower() not in seen:
            seen.add(hit.lower())
            found.append((os.path.basename(name.replace("\\", "/")) if "\\" not in name and "/" not in name
                          else os.path.basename(hit.replace("\\", "/")), hit))
    return found


def plan_uploads(files, max_file_mb=100, max_total_mb=300, getsize=os.path.getsize):
    """(첨부할 파일, 커서 경로만 안내할 파일)로 나눈다. 각각 (파일명, 경로, MB)."""
    upload, too_big = [], []
    total = 0.0
    for name, path in files:
        try:
            mb = getsize(path) / (1024 * 1024)
        except Exception:
            continue
        if mb <= max_file_mb and total + mb <= max_total_mb:
            upload.append((name, path, mb))
            total += mb
        else:
            too_big.append((name, path, mb))
    return upload, too_big
