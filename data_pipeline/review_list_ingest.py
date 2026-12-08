"""
BIM 검토리스트(지난 프로젝트들의 설계검토 지적사항)를 모아 한 형식으로 정리하고, 검색용 조각으로 만든다.

어디서 읽나
    PROJECT\\01_BIMFACTORY\\BF-20xx\\<프로젝트>\\06 작성자료 아래의 '검토리스트' 엑셀 (OLD·백업·복사본 폴더 제외).
    원본은 읽기만 한다.

무엇을 하나
    1. 엑셀마다 머리글 줄을 찾아, 프로젝트마다 다른 열 이름을 같은 항목으로 맞춘다.
       (도면명, 동/층/실, 위치(그리드), 공종, 부재, 문제유형, 검토내용, BIM 작성기준, 조치결과, 상태, AI용 서술)
    2. 같은 지적사항이 차수별 파일에 반복해 들어 있으므로, 같은 프로젝트의 같은 내용·위치는 가장 최근 파일의 줄 하나만 남긴다.
    3. 결과를 사내 서버 00_시스템인덱스\\review_items.json 에 저장한다 (파일별 읽은 결과는 review_items_cache.json에 두고,
       바뀐 엑셀만 다시 읽는다).
    4. rebuild_vector_index.py 가 이 목록으로 지적사항 1건당 조각 1개 + 용도·공종별 요약 조각을 벡터DB에 넣는다.

사용법:
    python data_pipeline/review_list_ingest.py            # 검토리스트 다시 모으기
    python data_pipeline/review_list_ingest.py --stats    # 모은 결과 통계만 보기
"""
import datetime
import hashlib
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict

ITEMS_FILE = "review_items.json"
CACHE_FILE = "review_items_cache.json"
CHUNK_TYPE = "검토사례"
SUMMARY_CHUNK_TYPE = "검토사례요약"
PARSER_VERSION = 2

FILE_NAME_RE = re.compile(r"검토\s*(사항\s*)?리스트|검토\s*list|이슈\s*리스트", re.IGNORECASE)
# 검토리스트가 아니거나(품질·모델 체크리스트, 보고서 목록) 사본인 것
EXCLUDE_NAME_RE = re.compile(r"품질|체크\s*리스트|보고서\s*리스트|builderhub|모델\s*검토리스트_v|복사본|사본|\(old\)|_old\b|백업|backup",
                             re.IGNORECASE)
EXCLUDE_DIR_RE = re.compile(r"(^|[\\/])(#*_?0?old|old|이전|backup|백업|archive|00-archive|참고자료|99 현장자료|100 현장자료|##.*)([\\/]|$)",
                            re.IGNORECASE)
WORK_DIR_RE = re.compile(r"^06")  # 06 작성자료, 06_Navisworks ...

# 열 이름(공백·줄바꿈 뺀 소문자) -> 항목. 앞에 있는 이름일수록 먼저 맞춘다.
FIELD_ALIASES = [
    ("content", ["검토내용", "검토상세내용", "검토건(도면및검토내용)", "검토사항", "내용", "의견"]),
    ("situation", ["현황"]),
    ("ai_action", ["조치결과ai용서술"]),
    ("ai_text", ["ai용서술"]),
    ("review_no", ["검토번호", "검토넘버", "no.", "no", "번호", "연번"]),
    ("round", ["차수", "검토차수", "보고서차수", "주차"]),
    ("date", ["검토날짜", "검토일", "제출날짜", "일자", "날짜"]),
    ("basis", ["구분(기준도서)", "기준도서", "검증단계"]),
    ("drawing", ["도면명", "도면번호", "관련도면", "도면"]),
    ("building", ["동명", "동구분", "건물명", "동"]),
    ("floor", ["층명", "층", "검토위치(층)", "층수", "층별"]),
    ("room", ["실명", "검토위치(실명)", "실명id"]),
    ("grid", ["위치", "그리드", "위치(그리드)"]),
    ("discipline", ["대공종", "검토공종", "공종", "분야", "공종/구분", "관련공종(대분류)id", "검토기준"]),
    ("sub_discipline", ["중공종", "관련공종(소분류)id"]),
    ("member", ["소공종(부재)", "부재구분", "관계부재", "부위", "부재/대상", "부재"]),
    ("issue_type", ["검토항목", "검토세부", "검토유형", "검토분류", "이슈유형(체크리스트)", "문제유형"]),
    ("aspect", ["검토측면", "구분", "검토"]),
    ("bim_rule", ["bim작성기준", "모델링기준", "bim적용사항", "bim임시반영", "모델링반영", "작성기준"]),
    ("action", ["조치내용", "조치사항", "조치사항(설계사or현장기입)", "최종반영내용", "결정사항", "답변", "최종반영결과",
                "진행사항", "진행내용", "회신내용"]),
    ("status", ["상태", "조치구분", "진행id", "최종반영완료", "진행"]),
    ("done_date", ["완료날짜", "조치일", "해결일"]),
]
_ALIAS_LOOKUP = {}
for _field, _names in FIELD_ALIASES:
    for _n in _names:
        _ALIAS_LOOKUP.setdefault(_n, _field)

TEXT_FIELDS = ["content", "drawing", "building", "floor", "room", "grid", "discipline", "sub_discipline", "member",
               "issue_type", "aspect", "basis", "bim_rule", "action", "status", "round", "date", "done_date",
               "review_no", "ai_text", "ai_action"]

ISSUE_TYPES = [
    ("간섭", re.compile(r"간섭|충돌|clash")),
    ("일람상이", re.compile(r"일람")),
    ("도서누락", re.compile(r"누락|부족|미표기|미기재|없음|정보\s*부재")),
    ("도서상이", re.compile(r"상이|불일치|다름|차이")),
    ("설계오류", re.compile(r"오류|오기|잘못|검토\s*필요|확인\s*필요|과다|부족")),
    ("시공성", re.compile(r"시공성|시공\s*불가|작업\s*공간")),
]

_BAD_VALUES = {"#value!", "#ref!", "#n/a", "#div/0!", "none", "nan", "-", "#name?"}


def _norm_header(v):
    return re.sub(r"\s+", "", str(v or "")).lower()


def _clean(v):
    if v is None:
        return ""
    if isinstance(v, (datetime.datetime, datetime.date)):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    s = str(v).replace("\r", "").strip()
    if s.lower() in _BAD_VALUES:
        return ""
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n{2,}", "\n", s)
    return s


def normalize_issue_type(*values):
    """여러 표기('도서일람 불일치', '정보부족', '설계오류' ...)를 문제유형 몇 가지로 맞춘다."""
    text = " ".join(v for v in values if v)
    for label, reg in ISSUE_TYPES:
        if reg.search(text):
            return label
    return "기타" if text.strip() else ""


def map_header(cells):
    """머리글 줄 -> {열 번호: 항목}. 항목마다 첫 열 하나만 쓴다."""
    mapping, used = {}, set()
    norm = [_norm_header(c) for c in cells]
    for field, names in FIELD_ALIASES:
        for name in names:
            hit = next((i for i, h in enumerate(norm) if h == name and i not in mapping), None)
            if hit is not None and field not in used:
                mapping[hit] = field
                used.add(field)
                break
    return mapping


def is_header_row(cells):
    m = map_header(cells)
    fields = set(m.values())
    return bool(fields & {"content", "situation"}) and len(fields & {"drawing", "floor", "grid", "discipline", "member", "issue_type",
                                                  "action", "bim_rule", "room", "building", "status"}) >= 2


def rows_from_sheet(rows_iter, max_header_scan=30):
    """시트의 줄들(값 튜플)에서 머리글을 찾아 항목 딕셔너리 목록을 돌려준다."""
    mapping = None
    header_row = 0
    out = []
    for idx, row in enumerate(rows_iter, 1):
        cells = list(row or [])
        if mapping is None:
            if idx > max_header_scan:
                return out
            if is_header_row(cells):
                mapping, header_row = map_header(cells), idx
            continue
        rec = {}
        for col, field in mapping.items():
            if col < len(cells):
                val = _clean(cells[col])
                if val:
                    rec[field] = val
        # 이슈리스트 양식은 '현황'(무엇이 문제인지)과 '의견'(검토 의견)이 나뉘어 있다
        sit = rec.pop("situation", "")
        if sit and sit not in rec.get("content", ""):
            rec["content"] = "{0} / {1}".format(sit, rec["content"]) if rec.get("content") else sit
        content = rec.get("content", "")
        if len(content) < 5 or is_header_row(cells):
            continue
        rec["row"] = idx
        out.append(rec)
    return out


def parse_workbook(path, load_workbook=None):
    """엑셀 하나에서 (시트명, 줄 딕셔너리) 목록."""
    if load_workbook is None:
        import warnings
        warnings.filterwarnings("ignore")
        from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    out = []
    try:
        for ws in wb.worksheets:
            try:
                for rec in rows_from_sheet(ws.iter_rows(values_only=True)):
                    rec["sheet"] = ws.title
                    out.append(rec)
            except Exception as e:
                print("  [시트 읽기 실패]", ws.title, str(e)[:120])
    finally:
        wb.close()
    return out


def is_review_list_file(path):
    name = os.path.basename(path)
    if name.startswith("~$") or not name.lower().endswith((".xlsx", ".xlsm")):
        return False
    if not FILE_NAME_RE.search(name) or EXCLUDE_NAME_RE.search(name):
        return False
    return not EXCLUDE_DIR_RE.search(os.path.dirname(path))


def find_review_files(project_root, walk=os.walk, listdir=os.listdir, isdir=os.path.isdir):
    found = []
    for year in sorted(listdir(project_root)):
        if not re.match(r"^BF-20\d\d$", year):
            continue
        ydir = os.path.join(project_root, year)
        for proj in sorted(listdir(ydir)):
            pdir = os.path.join(ydir, proj)
            if not isdir(pdir):
                continue
            try:
                subs = [d for d in listdir(pdir) if WORK_DIR_RE.match(d) and isdir(os.path.join(pdir, d))]
            except OSError:
                continue
            for sub in subs:
                for root, dirs, files in walk(os.path.join(pdir, sub)):
                    dirs[:] = [d for d in dirs if not EXCLUDE_DIR_RE.search(os.sep + d + os.sep)]
                    for f in files:
                        p = os.path.join(root, f)
                        if is_review_list_file(p):
                            found.append(p)
    return found


def _key_text(s):
    return re.sub(r"[\s\W_]+", "", (s or "").lower())


def dedup_key(project, rec):
    loc = "|".join(_key_text(rec.get(k, "")) for k in ("drawing", "building", "floor", "room", "grid"))
    return "{0}|{1}|{2}".format(project, _key_text(rec.get("content", ""))[:300], loc)


def collect_items(file_rows, registry):
    """file_rows: [(경로, mtime, [줄 딕셔너리])] -> 중복을 뺀 검토사례 목록 (최신 파일 우선)."""
    best = {}
    for path, mtime, rows in sorted(file_rows, key=lambda x: x[1]):
        if registry is not None and registry.is_excluded(path):
            continue  # 현장 목록에서 뺀 폴더
        proj = registry.from_path(path) if registry is not None else None
        pname = proj["name"] if proj else os.path.basename(os.path.dirname(path))
        use = (proj or {}).get("use_type", "")
        for rec in rows:
            item = {k: rec[k] for k in TEXT_FIELDS if rec.get(k)}
            item.update({
                "project": pname,
                "project_key": (proj or {}).get("key", ""),
                "use_type": use,
                "issue_norm": normalize_issue_type(rec.get("issue_type", ""), rec.get("aspect", ""), rec.get("content", "")),
                "source_path": path,
                "source_file": os.path.basename(path),
                "sheet": rec.get("sheet", ""),
                "row": rec.get("row", 0),
                "source_mtime": mtime,
            })
            best[dedup_key(pname, rec)] = item  # 최신 파일이 나중에 와서 덮어쓴다
    items = list(best.values())
    items.sort(key=lambda x: (x["project"], x["source_file"], x["sheet"], x["row"]))
    return items


def _join(*parts, sep=" "):
    return sep.join(p for p in parts if p)


def item_text(it):
    lines = ["[BIM 검토사례] {0}{1} · {2}".format(
        it.get("project", ""), " ({0})".format(it["use_type"]) if it.get("use_type") else "", it.get("source_file", ""))]
    trade = _join(it.get("discipline", ""), it.get("sub_discipline", ""), it.get("member", ""), sep=" > ")
    issue = it.get("issue_norm", "")
    raw_issue = it.get("issue_type", "")
    if raw_issue and raw_issue != issue:
        issue = "{0}({1})".format(issue, raw_issue) if issue else raw_issue
    lines.append(_join("공종: " + trade if trade else "", "문제유형: " + issue if issue else "", sep=" | "))
    loc = _join(*dict.fromkeys(it.get(k, "") for k in ("building", "floor", "room", "grid")))
    lines.append(_join("도면: " + it["drawing"] if it.get("drawing") else "", "위치: " + loc if loc else "",
                       "기준도서: " + it["basis"] if it.get("basis") else "",
                       "차수: " + _join(it.get("round", ""), it.get("date", "")) if it.get("round") or it.get("date") else "",
                       sep=" | "))
    lines.append("검토내용: " + it.get("content", ""))
    if it.get("bim_rule"):
        lines.append("BIM 작성기준: " + it["bim_rule"])
    if it.get("action") or it.get("status"):
        lines.append(_join("조치결과: " + it["action"] if it.get("action") else "",
                           "[상태: {0}]".format(it["status"]) if it.get("status") else ""))
    if it.get("ai_text"):
        lines.append("설명: " + it["ai_text"])
    if it.get("ai_action"):
        lines.append("조치 설명: " + it["ai_action"])
    return "\n".join(l for l in lines if l.strip())


def item_id(it):
    key = "{0}|{1}|{2}".format(it.get("project", ""), _key_text(it.get("content", ""))[:300],
                               "|".join(_key_text(it.get(k, "")) for k in ("drawing", "building", "floor", "room", "grid")))
    return "rv_" + hashlib.md5(key.encode("utf-8")).hexdigest()[:16]


def item_meta(it, rel_root=""):
    src = it.get("source_path", "")
    rel = os.path.relpath(src, rel_root).replace("\\", "/") if rel_root and src else src
    return {
        "file_name": it.get("source_file", ""),
        "domain_group": it.get("project", ""),
        "doc_category": "설계검토",
        "folder_path": os.path.dirname(rel),
        "file_ext": "xlsx",
        "location": "시트 {0} {1}행".format(it.get("sheet", ""), it.get("row", "")),
        "chunk_type": CHUNK_TYPE,
        "setup_topic": "{0}_{1}_{2}".format(it.get("use_type", ""), it.get("issue_norm", ""), it.get("discipline", "")),
        "drive_link": src,
        "project": it.get("project", ""),
        "use_type": it.get("use_type", ""),
        "discipline": it.get("discipline", ""),
        "issue_type": it.get("issue_norm", ""),
    }


_TRADE_GROUPS = [
    ("구조", re.compile(r"구조|골조|rc|철골|철근|기초|파일|슬래브|기둥|벽체|계단|램프|코어|(^|[^가-힣])보($|[^가-힣])")),
    ("토목", re.compile(r"토목|토공|흙막이|부대|조경|우오수|포장")),
    ("기계·설비", re.compile(r"기계|설비|배관|덕트|위생|소방|공조|mep")),
    ("전기·통신", re.compile(r"전기|통신|조명")),
    ("건축", re.compile(r"건축|마감|인테리어|창호|단열|외피|방수|문")),
]


def trade_group(it):
    # 공종 열이 먼저, 없으면 부재·파일명·내용 순으로 본다 (프로젝트마다 공종 열에 부재 이름을 적기도 함)
    for text in (it.get("discipline", ""), it.get("sub_discipline", ""), it.get("member", ""),
                 it.get("source_file", ""), it.get("content", "")[:80]):
        text = (text or "").lower()
        for label, reg in _TRADE_GROUPS:
            if text and reg.search(text):
                return label
    return "기타"


def summary_chunks(items, examples=4):
    """용도 × 공종별로 '어떤 문제가 몇 건, 어떤 부재에서' 요약 조각을 만든다 (자주 나온 오류 질문용)."""
    groups = defaultdict(list)
    for it in items:
        groups[(it.get("use_type") or "용도 미상", trade_group(it))].append(it)
    ids, docs, metas = [], [], []
    for (use, trade), its in sorted(groups.items()):
        if len(its) < 5:
            continue
        issues = Counter(i.get("issue_norm") or "기타" for i in its)
        members = Counter(i.get("member") for i in its if i.get("member"))
        projects = Counter(i.get("project") for i in its)
        lines = ["[BIM 검토사례 요약] 용도: {0} / 공종: {1} / 지적사항 {2}건 ({3}개 프로젝트)".format(
            use, trade, len(its), len(projects))]
        lines.append("문제유형별: " + ", ".join("{0} {1}건".format(k, v) for k, v in issues.most_common()))
        if members:
            lines.append("자주 나온 부재: " + ", ".join("{0} {1}건".format(k, v) for k, v in members.most_common(8)))
        lines.append("프로젝트: " + ", ".join("{0} {1}건".format(k, v) for k, v in projects.most_common(8)))
        lines.append("대표 사례:")
        seen = set()
        for issue, _ in issues.most_common(examples):
            ex = next((i for i in its if (i.get("issue_norm") or "기타") == issue and i["content"] not in seen), None)
            if ex:
                seen.add(ex["content"])
                lines.append("- [{0}] {1} ({2}{3})".format(issue, ex["content"][:160], ex.get("project", ""),
                                                          ", " + ex["drawing"] if ex.get("drawing") else ""))
        ids.append("rvsum_" + hashlib.md5("{0}|{1}".format(use, trade).encode("utf-8")).hexdigest()[:12])
        docs.append("\n".join(lines))
        metas.append({
            "file_name": "BIM검토사례_요약_{0}_{1}".format(use, trade).replace("·", "").replace(" ", ""),
            "domain_group": "검토사례 요약", "doc_category": "설계검토", "folder_path": "", "file_ext": "summary",
            "location": "요약", "chunk_type": SUMMARY_CHUNK_TYPE, "setup_topic": "{0}_{1}".format(use, trade),
            "drive_link": "review_summary://{0}/{1}".format(use, trade), "project": "",
            "use_type": "" if use == "용도 미상" else use, "discipline": trade, "issue_type": "",
        })
    return ids, docs, metas


def review_chunks(items, rel_root=""):
    """검토사례 목록 -> (ids, docs, metas). 사례 1건당 조각 1개 + 요약 조각."""
    ids, docs, metas = [], [], []
    seen = set()
    for it in items:
        cid = item_id(it)
        if cid in seen:
            continue
        seen.add(cid)
        ids.append(cid)
        docs.append(item_text(it))
        metas.append(item_meta(it, rel_root))
    s_ids, s_docs, s_metas = summary_chunks(items)
    return ids + s_ids, docs + s_docs, metas + s_metas


def load_items(index_dir):
    path = os.path.join(index_dir or "", ITEMS_FILE)
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data.get("items", []) if isinstance(data, dict) else []
    except Exception:
        return []


def _stats(items):
    by_proj = Counter(i["project"] for i in items)
    by_use = Counter(i.get("use_type") or "-" for i in items)
    by_issue = Counter(i.get("issue_norm") or "-" for i in items)
    print("[검토사례] 총 {0}건 / 프로젝트 {1}개".format(len(items), len(by_proj)))
    print("  용도별:", dict(by_use.most_common()))
    print("  문제유형별:", dict(by_issue.most_common()))
    for p, c in by_proj.most_common():
        print("  {0}: {1}건".format(p, c))


def main():
    base = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
    if base not in sys.path:
        sys.path.insert(0, base)
    from data_pipeline import hybrid_server_sync as sync
    from data_pipeline import project_registry

    if not sync.IS_SERVER_ACCESSIBLE:
        print("[중단] 사내 서버에 접근할 수 없습니다.")
        return 2
    idx = sync.SYSTEM_INDEX_DIR
    if "--stats" in sys.argv:
        _stats(load_items(idx))
        return 0

    root = project_registry.project_root_from_storage(sync.SERVER_STORAGE_PATH)
    registry = project_registry.load_registry(idx, ttl=0)
    if not len(registry):
        print("[안내] 프로젝트 목록이 없어 먼저 만듭니다.")
        project_registry.main()
        registry = project_registry.load_registry(idx, ttl=0)

    t0 = time.time()
    files = find_review_files(root)
    print("[검토리스트] 대상 엑셀 {0}개".format(len(files)))

    cache_path = os.path.join(idx, CACHE_FILE)
    try:
        with open(cache_path, "r", encoding="utf-8") as f:
            cache = json.load(f)
    except Exception:
        cache = {}
    new_cache, file_rows, read_cnt = {}, [], 0
    for n, p in enumerate(files, 1):
        try:
            st = os.stat(p)
        except OSError:
            continue
        sig = "{0}|{1}|{2}".format(int(st.st_mtime), st.st_size, PARSER_VERSION)
        ent = cache.get(p)
        if ent and ent.get("sig") == sig:
            rows = ent.get("rows", [])
        else:
            read_cnt += 1
            try:
                rows = parse_workbook(p)
            except Exception as e:
                print("  [읽기 실패]", os.path.basename(p), str(e)[:120])
                rows = []
            print("  [{0}/{1}] {2} - {3}줄".format(n, len(files), os.path.basename(p), len(rows)), flush=True)
        new_cache[p] = {"sig": sig, "rows": rows}
        if rows:
            file_rows.append((p, st.st_mtime, rows))

    with open(cache_path, "w", encoding="utf-8") as f:
        json.dump(new_cache, f, ensure_ascii=False)
    items = collect_items(file_rows, registry)
    out = {"built_at": time.strftime("%Y-%m-%d %H:%M"), "parser_version": PARSER_VERSION,
           "files": len(files), "files_with_rows": len(file_rows), "items": items}
    with open(os.path.join(idx, ITEMS_FILE), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    print("[검토리스트] 새로 읽은 엑셀 {0}개 / 내용 있는 엑셀 {1}개 / {2:.0f}초".format(read_cnt, len(file_rows), time.time() - t0))
    _stats(items)
    return 0


if __name__ == "__main__":
    sys.exit(main())
