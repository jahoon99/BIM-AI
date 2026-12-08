"""
프로젝트(현장) 목록과 용도 태그.

- 사내 서버 PROJECT\\01_BIMFACTORY\\BF-20xx\\<번호>_<발주처>_<현장명> 폴더 이름으로 프로젝트 목록을 만든다.
- 현장명에서 용도(데이터센터, 공동주택, 업무·상업시설 ...)를 추정하고, 짧은 이름(예: "키움")을 별칭으로 둔다.
- 목록은 사내 서버 00_시스템인덱스\\project_registry.json 에 저장한다 (회사 현장명이 공개 저장소에 올라가지 않도록 코드와 분리).
- 같은 폴더의 project_registry_overrides.json 으로 용도·별칭을 손으로 고칠 수 있다.
    {"04_SKEP_키움 파이낸스 스퀘어": {"use_type": "업무·상업시설", "aliases": ["키움", "키움파이낸스"]}}
- 문서·검토사례마다 project / use_type 메타데이터를 붙이고, 질문에 현장명이나 용도가 나오면 검색에서 걸러 쓴다.

사용법:
    python data_pipeline/project_registry.py           # 목록 다시 만들기
    python data_pipeline/project_registry.py --show    # 만든 목록 보기
"""
import json
import os
import re
import sys
import time

REGISTRY_FILE = "project_registry.json"
OVERRIDES_FILE = "project_registry_overrides.json"
YEAR_DIR_RE = re.compile(r"^BF-20\d\d$")
PROJECT_DIR_RE = re.compile(r"^(\d{1,3})_(.+)$")

# 용도: 먼저 나온 것이 우선 (주상복합은 공동주택보다, 데이터센터는 업무시설보다 앞)
# 브랜드·현장 고유 이름은 여기 두지 않고 사내 서버 overrides 파일의 "_use_keywords"에 둔다 (저장소가 공개라서)
USE_TYPES = [
    ("데이터센터", [r"데이터\s*센터", r"(?<![a-z])i?dc(?![a-z])", r"aidc", r"(?<![a-z])ai\s*c동", r"전산"]),
    ("주상복합", [r"주상\s*복합", r"주거\s*복합"]),
    ("지식산업센터", [r"지식\s*산업", r"지산", r"테크노\s*밸리"]),
    ("공동주택", [r"공동\s*주택", r"아파트", r"(?<![a-z])apt(?![a-z])", r"재개발", r"재건축\s*정비", r"재정비", r"정비\s*사업",
                r"주택", r"단위\s*세대", r"\d+\s*bl(?![a-z])", r"블록", r"오피스텔", r"마을", r"단지"]),
    ("물류·창고", [r"물류", r"창고"]),
    ("공공·문화시설", [r"청사", r"경찰서", r"세무서", r"복지관", r"도서관", r"호국원", r"현충원", r"박물관", r"미술관", r"행정",
                   r"공공", r"보훈", r"충령당", r"전시관", r"포레스트관"]),
    ("토목·인프라", [r"(?<![가-힣])댐", r"\d+\s*호선", r"도로", r"교량", r"터널", r"토공", r"철도", r"차고지"]),
    ("공장·플랜트", [r"공장", r"(?<![a-z])fab(?![a-z])", r"플랜트", r"plant", r"생산", r"변전소"]),
    ("업무·상업시설", [r"오피스", r"사옥", r"업무\s*시설", r"파이낸스", r"타워", r"상업", r"마트", r"mice", r"호텔", r"리조트",
                   r"resort", r"콘도", r"클럽하우스", r"스퀘어", r"센터", r"공항", r"연구소", r"r&pd", r"캠퍼스",
                   r"대학", r"병원", r"주차장"]),
]

# 질문에서 용도를 찾을 때 쓰는 말 (현장명 추정용보다 좁게)
USE_QUERY_WORDS = {
    "데이터센터": ["데이터센터", "데이터 센터", "idc", "dc "],
    "주상복합": ["주상복합"],
    "공동주택": ["공동주택", "아파트", "주택", "단위세대"],
    "물류·창고": ["물류", "창고"],
    "공장·플랜트": ["공장", "플랜트", "fab"],
    "지식산업센터": ["지식산업센터", "지산"],
    "업무·상업시설": ["상업시설", "상업", "업무시설", "오피스", "사옥"],
    "공공·문화시설": ["공공시설", "공공청사", "청사", "문화시설", "복지관", "도서관"],
    "토목·인프라": ["인프라", "지하철", "도로", "교량", "터널", "댐"],
}

# 별칭으로 쓰면 안 되는 흔한 말 (현장 고유의 예외는 overrides 파일의 "_exclude_aliases")
GENERIC_ALIAS = {
    "sk", "skep", "ai", "dc", "bim", "dl", "cj", "kt", "gs", "kcc", "hec", "hs", "lh", "gh", "kac", "the", "e",
    "공동주택", "단위세대", "데이터센터", "데이터", "오피스", "물류센터", "현장", "신축공사", "업무시설", "아파트", "리모델링",
    "주상복합", "공장", "물류", "창고", "주택", "재개발", "구조", "철근", "plant", "개발사업", "신규", "디지털목업", "모듈러",
    "서울", "부산", "인천", "울산", "청주", "부천", "남양주", "용인", "평택", "창원", "수원", "하남", "구리", "과천", "청라",
    "송도", "검단", "안산", "포항", "김해", "제주", "세종", "세종시", "대구", "화성", "시흥", "여주", "파주", "의정부", "안양",
    "양산", "송파", "분당", "용산", "용산구", "강남구", "동구", "역삼동", "수서역세권", "서울역", "동대문", "남산", "수지",
}
# 현장 이름이 아니라 일의 종류를 뜻하는 말: 이런 말이 든 이름 전체는 별칭으로 쓰지 않는다
TASK_WORDS = re.compile(r"용역|견적|검토|제작|연구|산출|시뮬레이션|자료|컨설팅|프로세스|스캐닝|자문|영상|구축|설계|모델링|전환|해체|지원|요청|입찰")

_SKIP_DIR_RE = re.compile(r"발주처명|^99_data|홈페이지|^새 폴더|^00_|패밀리$|원본$", re.IGNORECASE)


def project_root_from_storage(storage_path):
    """SERVER_STORAGE_PATH(...\\01_BIMFACTORY\\BF-DB\\99 bf_ai_assistant)에서 01_BIMFACTORY 경로를 구한다."""
    env = (os.getenv("BIM_PROJECT_ROOT") or "").strip().strip('"')
    if env:
        return env
    return os.path.dirname(os.path.dirname(os.path.normpath(storage_path or "")))


def _compile_use(extra=None):
    out = []
    for label, pats in USE_TYPES:
        pats = list(pats) + [re.escape(w.lower()) for w in (extra or {}).get(label, [])]
        out.append((label, [re.compile(p, re.IGNORECASE) for p in pats]))
    return out


_USE_RES = _compile_use()


def guess_use_type(text, use_res=None):
    low = (text or "").lower()
    for label, regs in use_res or _USE_RES:
        if any(r.search(low) for r in regs):
            return label
    return ""


def _clean_name(name):
    name = re.sub(r"\((?:견적|z|주\))\)?", " ", name or "", flags=re.IGNORECASE)
    name = re.sub(r"[()\[\]]", " ", name)
    return re.sub(r"\s+", " ", name).strip()


def split_project_dir(dir_name):
    """'04_SKEP_키움 파이낸스 스퀘어' -> ('04', 'SKEP', '키움 파이낸스 스퀘어'). 발주처가 없으면 ''."""
    m = PROJECT_DIR_RE.match(dir_name or "")
    if not m:
        return "", "", dir_name or ""
    num, rest = m.group(1), m.group(2)
    if "_" in rest:
        client, name = rest.split("_", 1)
    else:
        client, name = "", rest
    return num, client.strip(), name.replace("_", " ").strip()


def make_aliases(name, exclude=()):
    """현장명에서 질문에 나올 만한 짧은 이름을 만든다. 예: '키움 파이낸스 스퀘어' -> ['키움파이낸스스퀘어', '키움']"""
    generic = GENERIC_ALIAS | {e.lower() for e in exclude}
    clean = _clean_name(name)
    out = []
    words = [w for w in re.split(r"[\s,·&/]+", clean) if w]
    full = re.sub(r"\s+", "", clean).lower()
    first = words[0].lower() if words else ""
    if len(full) >= 4 and full not in generic and first not in generic and not TASK_WORDS.search(full):
        out.append(full)

    def ok(c):
        return (len(c) >= 2 and c not in generic and re.match(r"[a-z가-힣]", c) and not TASK_WORDS.search(c)
                and not re.fullmatch(r"[a-z]{1,2}", c))

    for w in words[:2]:
        wl = w.lower()
        stem = re.sub(r"\d+.*$", "", wl)  # '노량진2' -> '노량진', '사직3구역' -> '사직'
        for cand in (wl, stem):
            if ok(cand) and cand not in out:
                out.append(cand)
        if ok(stem) or ok(wl):
            break  # 첫 단어가 쓸 만하면 거기서 멈춘다 (흔한 말이면 두 번째 단어를 본다)
    return out


def build_registry(project_root, overrides=None, listdir=os.listdir, isdir=os.path.isdir):
    """overrides: {폴더명: {name, use_type, aliases, exclude}, "_exclude_aliases": [...], "_use_keywords": {용도: [...]}}
    exclude: true 인 폴더는 현장 목록에서 빼고, 그 안의 검토리스트·체크리스트도 모으지 않는다."""
    overrides = overrides or {}
    exclude = overrides.get("_exclude_aliases") or []
    use_res = _compile_use(overrides.get("_use_keywords"))
    excluded = []
    projects = []
    for year in sorted(listdir(project_root)):
        if not YEAR_DIR_RE.match(year):
            continue
        ydir = os.path.join(project_root, year)
        if not isdir(ydir):
            continue
        for d in sorted(listdir(ydir)):
            if _SKIP_DIR_RE.search(d) or not isdir(os.path.join(ydir, d)):
                continue
            num, client, name = split_project_dir(d)
            if not name:
                continue
            ov = overrides.get(d) or overrides.get(name) or {}
            if ov.get("exclude"):
                excluded.append(d)
                continue
            entry = {
                "key": "{0}/{1}".format(year, d),
                "year": year,
                "folder": d,
                "client": client,
                "name": ov.get("name") or _clean_name(name),
                "use_type": ov.get("use_type") or guess_use_type(name, use_res),
                "aliases": list(dict.fromkeys((ov.get("aliases") or []) + make_aliases(name, exclude))),
            }
            projects.append(entry)
    return {"built_at": time.strftime("%Y-%m-%d %H:%M"), "project_root": project_root, "projects": projects,
            "excluded": excluded}


class Registry:
    """프로젝트 목록 조회 도우미. 파일 경로나 문장에서 현장·용도를 찾는다."""

    def __init__(self, data):
        self.projects = list((data or {}).get("projects") or [])
        self._by_folder = {p["folder"]: p for p in self.projects}
        self._excluded = set((data or {}).get("excluded") or [])
        alias_map = {}
        for p in self.projects:
            for a in p.get("aliases") or []:
                key = re.sub(r"\s+", "", a.lower())
                if len(key) >= 2:
                    alias_map.setdefault(key, []).append(p)
        # 긴 별칭부터 맞춘다 ('키움파이낸스스퀘어'가 '키움'보다 먼저)
        self._aliases = sorted(alias_map.items(), key=lambda x: -len(x[0]))

    def __len__(self):
        return len(self.projects)

    def from_path(self, path):
        """PROJECT\\01_BIMFACTORY\\BF-20xx\\<폴더>\\... 경로면 그 프로젝트."""
        parts = re.split(r"[\\/]+", path or "")
        for i, part in enumerate(parts[:-1]):
            if YEAR_DIR_RE.match(part) and i + 1 < len(parts):
                p = self._by_folder.get(parts[i + 1])
                if p:
                    return p
        return None

    def is_excluded(self, path):
        """현장 목록에서 뺀 폴더(overrides의 exclude) 아래 경로인지."""
        parts = re.split(r"[\\/]+", path or "")
        return any(YEAR_DIR_RE.match(part) and i + 1 < len(parts) and parts[i + 1] in self._excluded
                   for i, part in enumerate(parts[:-1]))

    def match_text(self, text):
        """문장(파일명, 질문)에 나온 별칭으로 프로젝트들을 찾는다."""
        low = re.sub(r"\s+", "", (text or "").lower())
        found, used = [], []
        for alias, projs in self._aliases:
            if alias in low and not any(alias in u for u in used):
                used.append(alias)
                for p in projs:
                    if p not in found:
                        found.append(p)
        return found

    def tag(self, path="", text="", fallback_use=""):
        """(프로젝트 이름, 용도). 경로로 먼저, 없으면 파일명·폴더명 속 별칭으로 찾는다 (여러 개가 걸리면 이름은 비운다)."""
        p = self.from_path(path)
        if p is None:
            hits = self.match_text(text)
            names = {h["name"] for h in hits}
            if len(names) == 1:
                p = hits[0]
        if p is not None:
            return p["name"], p.get("use_type") or fallback_use or ""
        return "", fallback_use or guess_use_type(text)

    def query_filters(self, query):
        """질문에서 현장 이름들과 용도들을 찾는다."""
        names = []
        for p in self.match_text(query):
            if p["name"] not in names:
                names.append(p["name"])
        return names, query_use_types(query)


def query_use_types(query):
    low = " {0} ".format((query or "").lower())
    out = []
    for label, words in USE_QUERY_WORDS.items():
        if any(w in low for w in words):
            out.append(label)
    if "주상복합" in out and "공동주택" in out and "공동주택" not in low:
        out.remove("공동주택")
    return out


def normalize_use(value):
    """기존 카탈로그 usage 값('업무시설', '창고시설', '데이터센터, 공장'...)을 이 모듈의 용도 이름으로 맞춘다."""
    v = (value or "").split(",")[0].strip()
    return {"업무시설": "업무·상업시설", "창고시설": "물류·창고", "공장": "공장·플랜트", "일반건축": ""}.get(v, v)


_CACHE = {"reg": None, "path": "", "t": 0.0}


def load_registry(index_dir, ttl=600):
    path = os.path.join(index_dir or "", REGISTRY_FILE)
    now = time.time()
    if _CACHE["reg"] is not None and _CACHE["path"] == path and now - _CACHE["t"] < ttl:
        return _CACHE["reg"]
    data = {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        data = {}
    reg = Registry(data)
    _CACHE.update(reg=reg, path=path, t=now)
    return reg


def main():
    base = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
    if base not in sys.path:
        sys.path.insert(0, base)
    from data_pipeline import hybrid_server_sync as sync

    if not sync.IS_SERVER_ACCESSIBLE:
        print("[중단] 사내 서버에 접근할 수 없습니다.")
        return 2
    idx = sync.SYSTEM_INDEX_DIR
    out_path = os.path.join(idx, REGISTRY_FILE)
    if "--show" in sys.argv:
        reg = load_registry(idx, ttl=0)
        for p in reg.projects:
            print("{0} | {1} | {2} | {3}".format(p["key"], p["name"], p["use_type"] or "-", ", ".join(p["aliases"])))
        return 0
    overrides = {}
    ov_path = os.path.join(idx, OVERRIDES_FILE)
    if os.path.exists(ov_path):
        with open(ov_path, "r", encoding="utf-8") as f:
            overrides = json.load(f)
    root = project_root_from_storage(sync.SERVER_STORAGE_PATH)
    data = build_registry(root, overrides)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    blank = sum(1 for p in data["projects"] if not p["use_type"])
    print("[프로젝트 목록] {0}개 저장 (용도 미정 {1}개): {2}".format(len(data["projects"]), blank, out_path))
    return 0


if __name__ == "__main__":
    sys.exit(main())
