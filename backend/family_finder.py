"""
챗봇용 레빗 패밀리 찾기.

data_pipeline/family_index.py가 만든 패밀리 목록(revit_family_index.json)에서
질문 속 버전(2022/2024/2026)·공종(건축/구조/MEP...)·카테고리(문, 창, 배관...)·이름을 골라
'어떤 패밀리가 어디 있는지'를 답변 재료로 돌려준다. 벡터 검색은 상위 몇 개만 보여 주므로
"2024 건축 문 패밀리 뭐 있어?"처럼 목록을 묻는 질문은 이 목록에서 직접 거른다.
"""
import json
import os
import re
import threading

FAMILY_QUERY_RE = re.compile(r"패밀리|family|\.?rfa\b|레빗\s*객체|라이브러리", re.IGNORECASE)

VERSION_RE = re.compile(r"(?:ver[_\s]?|revit\s*|레빗\s*)?(20(?:1\d|2\d))(?:\s*버전|\s*년)?", re.IGNORECASE)

# 질문 속 공종 표현 -> 폴더 이름
DISCIPLINE_WORDS = {
    "건축": "건축", "구조": "구조", "mep": "MEP", "설비": "MEP", "기계설비": "MEP", "전기": "MEP",
    "소방": "MEP", "부대토목": "부대토목", "토목": "부대토목", "주석": "주석", "가설": "가설", "공통": "공통",
}

# 한국어 카테고리 표현 -> 레빗 카테고리 이름(한글판·영문판 모두)
CATEGORY_SYNONYMS = {
    "문": ["문", "doors"],
    "도어": ["문", "doors"],
    "창": ["창", "windows"],
    "창문": ["창", "windows"],
    "창호": ["창", "문", "windows", "doors"],
    "벽": ["벽", "walls"],
    "바닥": ["바닥", "floors"],
    "천장": ["천장", "ceilings"],
    "지붕": ["지붕", "roofs"],
    "기둥": ["기둥", "구조 기둥", "columns", "structural columns"],
    "보": ["구조 프레임", "structural framing"],
    "빔": ["구조 프레임", "structural framing"],
    "기초": ["구조 기초", "structural foundations"],
    "철근": ["구조 철근", "structural rebar"],
    "트러스": ["구조 트러스", "structural trusses"],
    "가구": ["가구", "가구 시스템", "furniture", "furniture systems"],
    "계단": ["계단", "stairs"],
    "난간": ["난간", "난간동자", "railings", "balusters"],
    "난간동자": ["난간동자", "balusters"],
    "동자": ["난간동자", "balusters"],
    "커튼월": ["커튼월 패널", "커튼월 멀리언", "curtain panels", "curtain wall mullions"],
    "일반모델": ["일반 모델", "generic models"],
    # 한글판 레빗 라벨(실제 목록 기준): 배관 부속류, 배관 밸브류, 위생기구, 조명 설비, 전기 설비, 전기 시설물, 특수 시설물 ...
    "배관": ["배관 부속류", "배관 밸브류", "배관 부속", "배관 액세서리", "pipe fittings", "pipe accessories"],
    "밸브": ["배관 밸브류", "배관 액세서리", "pipe accessories"],
    "덕트": ["덕트 부속", "덕트 액세서리", "공기 터미널", "duct fittings", "duct accessories", "air terminals"],
    "디퓨저": ["공기 터미널", "air terminals"],
    "조명": ["조명 설비", "조명 장치", "조명 기구", "lighting fixtures", "lighting devices"],
    "위생기구": ["위생기구", "배관 설비", "plumbing fixtures"],
    "위생": ["위생기구", "배관 설비", "plumbing fixtures"],
    "기계장비": ["기계 장비", "mechanical equipment"],
    "장비": ["기계 장비", "전기 시설물", "특수 시설물", "전기 장비", "특수 장비",
           "mechanical equipment", "electrical equipment", "specialty equipment"],
    "전기장비": ["전기 시설물", "전기 장비", "electrical equipment"],
    "분전반": ["전기 시설물", "electrical equipment"],
    "콘센트": ["전기 설비", "전기 기구", "electrical fixtures"],
    "특수시설물": ["특수 시설물", "specialty equipment"],
    "특수장비": ["특수 시설물", "특수 장비", "specialty equipment"],
    "스프링클러": ["스프링클러", "sprinklers"],
    "케이블트레이": ["케이블 트레이 부속류", "케이블 트레이 부속", "cable tray fittings"],
    "전선관": ["전선관 부속류", "전선관 부속", "conduit fittings"],
    "통신": ["통신 장치", "communication devices"],
    "보안": ["보안 장치", "security devices"],
    "화재경보": ["화재 경보 장치", "fire alarm devices"],
    "감지기": ["화재 경보 장치", "fire alarm devices"],
    "프로파일": ["프로파일", "profiles"],
    "태그": ["태그", "재료 태그", "tags", "material tags"],
    "상세": ["상세 항목", "detail items"],
    "주차": ["주차장", "주차", "parking"],
    "주차장": ["주차장", "parking"],
    "도곽": ["제목 블록", "title blocks"],
    "타이틀블록": ["제목 블록", "title blocks"],
    "기호": ["단면 표시", "입면도 마크", "레벨 기호", "지정점 높이 기호", "그리드 헤드", "콜아웃 헤드", "뷰 제목", "뷰 참조",
           "section marks", "elevation marks", "level heads", "spot elevation symbols", "grid heads",
           "callout heads", "view titles", "view reference"],
    "조경": ["식재", "planting"],
    "식재": ["식재", "planting"],
    "대지": ["대지", "site"],
}

STOP_WORDS = {
    "패밀리", "family", "rfa", "레빗", "revit", "객체", "라이브러리", "어디", "어디에", "어딨어", "있어", "있나", "있나요",
    "있는지", "있니", "찾아", "찾아줘", "줘", "알려줘", "알려", "뭐", "뭐가", "무슨", "어떤", "목록", "리스트", "버전", "폴더",
    "위치", "경로", "서버", "보관", "파일", "좀", "전부", "모두", "다", "사내", "우리", "회사", "용", "관련", "종류",
    "보여줘", "주세요", "해줘", "있어요", "있습니까", "쓸", "쓸만한", "사용", "할", "수", "있는", "것", "거",
}
_PARTICLE_RE = re.compile(r"(으로|에서|에는|이랑|하고|까지|부터|은|는|이|가|을|를|의|도|로|에|랑|와|과|만)$")

MAX_LIST = 15

_CACHE = {"path": None, "mtime": None, "families": []}
_LOCK = threading.Lock()


def is_family_query(query):
    return bool(FAMILY_QUERY_RE.search(query or ""))


def load_families(index_path):
    """목록 JSON을 읽는다(파일이 바뀌었을 때만 다시 읽음). 없으면 빈 목록."""
    try:
        mtime = os.path.getmtime(index_path)
    except OSError:
        return []
    with _LOCK:
        if _CACHE["path"] == index_path and _CACHE["mtime"] == mtime:
            return _CACHE["families"]
        try:
            with open(index_path, "r", encoding="utf-8") as f:
                fams = json.load(f).get("families", [])
        except Exception as e:
            print("[패밀리 목록 읽기 실패]:", str(e)[:200])
            fams = []
        _CACHE.update(path=index_path, mtime=mtime, families=fams)
        return fams


def _norm(s):
    return re.sub(r"[\s_\-()\[\].]+", "", str(s or "").lower())


def parse_query(query):
    """질문을 (버전, 공종, 카테고리 후보, 남은 낱말)로 나눈다."""
    q = (query or "").strip()
    version = ""
    m = VERSION_RE.search(q)
    if m:
        version = m.group(1)
        q = q[:m.start()] + " " + q[m.end():]

    discipline, categories, words = "", [], []
    for raw in re.split(r"[\s,?!/]+", q):
        w = raw.strip().strip("'\"“”‘’").lower()
        if not w:
            continue
        w = re.sub(r"\.rfa$", "", w)
        if w in STOP_WORDS:
            continue
        base = _PARTICLE_RE.sub("", w) if len(w) > 1 else w
        base = base or w
        if base in STOP_WORDS or w.startswith(("패밀리", "family")):
            continue
        if base in DISCIPLINE_WORDS and not discipline:
            discipline = DISCIPLINE_WORDS[base]
            continue
        if base in CATEGORY_SYNONYMS:
            categories.extend(CATEGORY_SYNONYMS[base])
            continue
        words.append(base)
    return version, discipline, categories, words


def _haystacks(fam):
    types = fam.get("types") or []
    return {
        "name": _norm("{0} {1}".format(fam.get("name", ""), fam.get("file_name", ""))),
        "category": str(fam.get("category", "")).lower(),
        "types": _norm(" ".join(t.get("name", "") for t in types)),
        "maker": _norm(" ".join(fam.get("manufacturers") or [])),
        "params": _norm(" ".join(fam.get("type_param_names") or []) + " " + " ".join(fam.get("family_params") or [])),
    }


def _word_score(word, hay):
    w = _norm(word)
    if not w:
        return 0
    if len(w) == 1 and w >= "가":
        # 한 글자 한국어(예: '관')는 이름 속 우연한 글자와 너무 많이 겹쳐서 이름이 그 글자로 시작할 때만 본다
        return 5 if hay["name"].startswith(w) else 0
    score = 0
    if w in hay["name"]:
        score += 5
    if w in _norm(hay["category"]):
        score += 4
    if w in hay["types"]:
        score += 2
    if w in hay["maker"]:
        score += 2
    if w in hay["params"]:
        score += 1
    return score


def _filter(families, version, discipline, categories):
    pool = []
    for fam in families:
        if version and version not in "{0} {1}".format(fam.get("version_folder", ""), fam.get("revit_version", "")):
            continue
        if discipline and fam.get("discipline") != discipline:
            continue
        if categories:
            cat = str(fam.get("category", "")).lower()
            if cat not in categories:
                # 카테고리를 못 읽은 패밀리는 이름에 그 말이 들어 있으면 살린다
                if cat or not any(_norm(c) in _norm(fam.get("name", "")) for c in categories):
                    continue
        pool.append(fam)
    return pool


def _rank(pool, words, limit):
    hays = [(fam, _haystacks(fam)) for fam in pool]
    # 후보 어디에도 안 나오는 낱말(예: '예쁜')은 조건에서 뺀다
    live_words = [w for w in words if any(_word_score(w, h) for _, h in hays)]
    scored = []
    for fam, hay in hays:
        s = sum(_word_score(w, hay) for w in live_words)
        if live_words and s == 0:
            continue
        scored.append((s, fam))
    scored.sort(key=lambda x: (-x[0], x[1].get("name", ""), x[1].get("version_folder", "")))
    return live_words, len(scored), [f for _, f in scored[:limit]]


def find_families(families, query, limit=MAX_LIST):
    """반환: (조건 설명 dict, 맞는 전체 수, [상위 패밀리])"""
    version, discipline, categories, words = parse_query(query)
    pool = _filter(families, version, discipline, categories)
    note = ""
    if categories and not pool:
        # 카테고리 이름이 예상과 다르게 저장된 경우: 카테고리 조건을 빼고 그 한글 이름으로 패밀리 이름·유형에서 찾는다
        words = words + [c for c in dict.fromkeys(categories) if c >= "가" and " " not in c]
        categories = []
        pool = _filter(families, version, discipline, categories)
        note = "카테고리가 같은 패밀리가 없어 이름으로 찾음"
    live_words, total, top = _rank(pool, words, limit)
    cond = {"version": version, "discipline": discipline, "categories": categories,
            "words": live_words, "ignored_words": [w for w in words if w not in live_words], "note": note}
    return cond, total, top


def _short_params(fam, n=8):
    names = list(fam.get("type_param_names") or [])
    for p in fam.get("family_params") or []:
        nm = str(p).split("=", 1)[0].split(": ", 1)[-1].strip()
        if nm and nm not in names:
            names.append(nm)
    return ", ".join(names[:n])


def format_family_results(cond, total, fams):
    parts = []
    if cond["version"]:
        parts.append("버전 {0}".format(cond["version"]))
    if cond["discipline"]:
        parts.append("공종 {0}".format(cond["discipline"]))
    if cond["categories"]:
        parts.append("카테고리 {0}".format("/".join(dict.fromkeys(cond["categories"]))))
    if cond["words"]:
        parts.append("이름·유형 '{0}'".format(" ".join(cond["words"])))
    if cond.get("note"):
        parts.append(cond["note"])
    head = "[레빗 패밀리 목록 검색 결과] 조건: {0} -> {1}개{2}".format(
        ", ".join(parts) or "전체", total, " 중 상위 {0}개".format(len(fams)) if total > len(fams) else "")
    if not fams:
        return head + "\n(조건에 맞는 패밀리가 사내 패밀리 폴더에 없음)"
    lines = [head,
             "(답변 방법: 패밀리를 묻는 질문이면 ■ 2에 | 패밀리명 | 버전 폴더 | 공종 | 카테고리 | 주요 유형·매개변수 | 서버 경로 | 표로 정리하고, "
             "서버 경로는 아래 값을 그대로 쓰세요. ■ 3은 레빗에서 '패밀리 로드'로 불러오는 순서를 짧게 쓰세요. 목록에 없는 패밀리는 만들어 내지 마세요.)"]
    for f in fams:
        types = [t.get("name", "") for t in (f.get("types") or []) if t.get("name")]
        lines.append(
            "- 패밀리: {name} | 버전 폴더: {vf}{rv} | 공종: {disc} | 카테고리: {cat} | 유형 {tc}개{tl} | 주요 매개변수: {params}{maker} | 서버 경로: {path}".format(
                name=f.get("file_name") or f.get("name", ""),
                vf=f.get("version_folder") or "미상",
                rv=" (Revit {0})".format(f["revit_version"]) if f.get("revit_version") else "",
                disc=f.get("discipline") or "미분류",
                cat=f.get("category") or "미상",
                tc=f.get("type_count", len(types)),
                tl=": " + ", ".join(types[:5]) + (" 외" if len(types) > 5 else "") if types else "",
                params=_short_params(f) or "-",
                maker=" | 제조사: " + ", ".join(f["manufacturers"]) if f.get("manufacturers") else "",
                path=f.get("server_path", ""),
            )
        )
    return "\n".join(lines)


def family_search_context(query, index_path, limit=MAX_LIST):
    """패밀리 질문이면 답변 재료 문자열, 아니면 빈 문자열."""
    if not is_family_query(query):
        return ""
    fams = load_families(index_path)
    if not fams:
        return ""
    cond, total, top = find_families(fams, query, limit=limit)
    return format_family_results(cond, total, top)
