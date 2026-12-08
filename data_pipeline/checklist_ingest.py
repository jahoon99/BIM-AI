"""
지난 프로젝트의 BIM 체크리스트(디지털목업 체크리스트, 설계검토 품질 체크리스트, BuilderHub-Q 모델 체크리스트)를 모아
검색용 조각으로 만든다.

어디서 읽나
    PROJECT\\01_BIMFACTORY\\BF-20xx\\<프로젝트>\\06 작성자료 아래 이름에 '체크리스트'·'품질체크'·'BuilderHub'가 든 엑셀.
    OLD·백업 폴더, 사본, 속성정보 체크리스트(부재 속성값 표), 산출기준·철근템플릿은 뺀다. 원본은 읽기만 한다.

무엇을 하나
    1. 시트마다 머리글 줄을 찾아 열을 맞춘다.
         검토항목/내용/설계오류 필수검토 유형 -> 항목, 검토기준 -> 기준, 적용결과/확인/검토결과 -> 결과,
         발굴건수 -> 건수, 구분·모델링 공종·검토분류 -> 분류, 참고사항·비고 -> 참고
       '1. 빌딩 설정', '디지털목업 (반복오류사항)' 처럼 한 칸만 있는 줄은 소제목으로 본다.
    2. 디지털목업 파일의 '디지털목업 검토' 시트(타입·위치·검토 내용)는 실제 지적사항으로 따로 모은다.
    3. 같은 체크리스트 항목은 프로젝트·타입·차수마다 반복되므로 하나로 합치고, 결과는 '프로젝트/타입'별 최신 값만 남긴다.
    4. 결과를 사내 서버 00_시스템인덱스\\checklist_items.json 에 저장한다.
    5. rebuild_vector_index.py 가 체크리스트·소제목별로 항목을 묶은 조각을 벡터DB에 넣는다.

사용법:
    python data_pipeline/checklist_ingest.py            # 체크리스트 다시 모으기
    python data_pipeline/checklist_ingest.py --stats    # 모은 결과 통계만 보기
"""
import hashlib
import json
import os
import re
import sys
import time
from collections import Counter, OrderedDict

_BASE = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
if _BASE not in sys.path:
    sys.path.insert(0, _BASE)
from data_pipeline import review_list_ingest as R  # noqa: E402

ITEMS_FILE = "checklist_items.json"
CHUNK_TYPE = "검토사례체크리스트"      # '검토사례'로 시작해야 검색·정리 규칙이 검토사례와 같이 적용된다
FINDING_CHUNK_TYPE = "검토사례체크리스트지적"
PARSER_VERSION = 1
ITEMS_PER_CHUNK = 12

FILE_NAME_RE = re.compile(r"체크\s*리스트|품질\s*체크|builderhub", re.IGNORECASE)
EXCLUDE_NAME_RE = re.compile(r"속성\s*정보|산출\s*기준|템플릿|복사본|사본|백업|backup|\(old\)", re.IGNORECASE)
OLD_DIR_RE = re.compile(r"(^|[_\s\-\[(])old([_\s\-\])]|$)", re.IGNORECASE)
SKIP_SHEET_RE = re.compile(r"표지|사진|속성", re.IGNORECASE)

FIELD_ALIASES = [
    ("item", ["검토항목", "설계오류필수검토유형", "내용", "점검항목", "확인항목"]),
    ("criterion", ["검토기준", "기준", "확인기준"]),
    ("result", ["적용결과(결과기재)", "적용결과", "검토결과", "확인", "결과"]),
    ("count", ["발굴건수", "건수"]),
    ("discipline", ["모델링공종", "공종"]),
    ("category", ["구분", "검토분류", "분류"]),
    ("note", ["참고사항", "비고"]),
    ("check", ["검토여부"]),
]
FINDING_ALIASES = [
    ("unit", ["타입"]),
    ("room", ["위치"]),
    ("content", ["업체(본사)검토내용", "검토내용", "본사검토내용"]),
    ("ref", ["사진대지"]),
    ("note", ["비고"]),
]
_EMPTY_RESULT_RE = re.compile(r"^[0oOxX]\s*[,/]\s*[0oOxX]$")  # 빈 양식의 '0 , X' 안내 문구


def norm_header(v):
    s = re.sub(r"\s+", "", str(v or "")).lower()
    return s


def squeeze_spaced(s):
    """'디 지 털 목 업' 같이 글자마다 띄운 제목을 붙인다."""
    return re.sub(r"(?:[가-힣A-Za-z] ){2,}[가-힣A-Za-z](?![가-힣A-Za-z])", lambda m: m.group(0).replace(" ", ""), s or "")


def clean(v):
    return squeeze_spaced(R._clean(v)).replace("\n", " / ")


def _map(cells, aliases):
    mapping, used = {}, set()
    norm = [norm_header(c) for c in cells]
    for field, names in aliases:
        for name in names:
            hit = next((i for i, h in enumerate(norm) if h and h == name and i not in mapping), None)
            if hit is None:
                hit = next((i for i, h in enumerate(norm) if h and h.startswith(name) and len(name) >= 4
                            and i not in mapping), None)
            if hit is not None and field not in used:
                mapping[hit] = field
                used.add(field)
                break
    return mapping


def checklist_header(cells):
    m = _map(cells, FIELD_ALIASES)
    f = set(m.values())
    if "item" in f and (f & {"criterion", "result", "count", "check"}):
        return m
    return None


def finding_header(cells):
    m = _map(cells, FINDING_ALIASES)
    f = set(m.values())
    return m if "content" in f and (f & {"unit", "room"}) else None


def checklist_title(rows, fallback):
    for cells in rows[:12]:
        vals = [clean(c) for c in cells if clean(c)]
        if len(vals) == 1 and re.search(r"체크\s*리스트|품질", vals[0]):
            return re.sub(r"^[■□▣●\s]+", "", vals[0]).strip()
    return fallback


def parse_checklist_rows(rows, title):
    """시트 줄 목록 -> 체크리스트 항목 목록."""
    mapping, hidx = None, 0
    for i, cells in enumerate(rows[:40]):
        m = checklist_header(cells)
        if m:
            mapping, hidx = m, i
            break
    if not mapping:
        return []
    inv = {f: c for c, f in mapping.items()}
    item_col = inv["item"]
    # YES/NO 칸: 머리글 바로 아래 줄에 'YES','NO'가 있으면 그 열 번호
    yes_col = no_col = None
    if hidx + 1 < len(rows):
        nxt = [norm_header(c) for c in rows[hidx + 1]]
        yes_col = next((i for i, h in enumerate(nxt) if h == "yes"), None)
        no_col = next((i for i, h in enumerate(nxt) if h == "no"), None)
    cat_col = inv.get("category")
    out, section, group, sub = [], "", "", ""
    for r, cells in enumerate(rows[hidx + 1:], hidx + 2):
        cells = list(cells or [])
        vals = [(i, clean(c)) for i, c in enumerate(cells) if clean(c)]
        if not vals:
            continue
        if len(vals) == 1 and (vals[0][0] != item_col or re.match(r"^[^\d\s(][^\s(]*\s*\(.+\)$", vals[0][1])):
            section = vals[0][1]  # 한 칸만 있는 줄 = 소제목
            group = sub = ""
            continue
        get = lambda f: clean(cells[inv[f]]) if f in inv and inv[f] < len(cells) else ""
        item = get("item")
        if len(item) < 4 or norm_header(item) in ("yes", "no"):
            continue
        rec = {"item": re.sub(r"^\d+\s*[.)]\s*", "", item), "section": section, "title": title, "row": r}
        for f in ("criterion", "count", "discipline", "note"):
            v = get(f)
            if v:
                rec[f] = v
        if cat_col is not None and cat_col < item_col:
            # 구분 열~항목 열 사이(대분류·중분류)는 병합 셀이라 비어 있으면 위 줄 값을 이어 쓴다
            span = [clean(cells[c]) if c < len(cells) else "" for c in range(cat_col, item_col)
                    if mapping.get(c) in (None, "category")]
            filled = [v for v in span if v]
            if span and span[0]:
                group, sub = span[0], (filled[-1] if len(filled) >= 2 else "")
            elif filled:
                sub = filled[-1]
            category = " > ".join(x for x in (group, sub) if x)
        else:
            category = get("category")
        if category:
            rec["category"] = category
        result = get("result")
        if result and _EMPTY_RESULT_RE.match(result):
            result = ""
        yn = ""
        if yes_col is not None and no_col is not None:
            yv = clean(cells[yes_col]) if yes_col < len(cells) else ""
            nv = clean(cells[no_col]) if no_col < len(cells) else ""
            if "■" in yv or yv.upper() in ("O", "V", "Y"):
                yn = "YES"
            elif "■" in nv or nv.upper() in ("O", "V", "N"):
                yn = "NO"
        if yn and not result:
            result = yn
        if result:
            rec["result"] = result
        out.append(rec)
    return out


def parse_finding_rows(rows):
    mapping = None
    start = 0
    for i, cells in enumerate(rows[:20]):
        m = finding_header(cells)
        if m:
            mapping, start = m, i + 1
            break
    if not mapping:
        return []
    out = []
    for r, cells in enumerate(rows[start:], start + 1):
        cells = list(cells or [])
        rec = {f: clean(cells[c]) for c, f in mapping.items() if c < len(cells) and clean(cells[c])}
        if len(rec.get("content", "")) < 5:
            continue
        rec["row"] = r
        out.append(rec)
    return out


def parse_workbook(path, load_workbook=None):
    """엑셀 하나 -> {'items': [...], 'findings': [...]}"""
    if load_workbook is None:
        import warnings
        warnings.filterwarnings("ignore")
        from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    items, findings = [], []
    fallback = checklist_kind(os.path.basename(path))
    try:
        for ws in wb.worksheets:
            if SKIP_SHEET_RE.search(ws.title):
                continue
            try:
                rows = [list(r) for r in ws.iter_rows(values_only=True)]
            except Exception as e:
                print("  [시트 읽기 실패]", ws.title, str(e)[:120])
                continue
            f = parse_finding_rows(rows)
            if f:
                for rec in f:
                    rec["sheet"] = ws.title
                findings.extend(f)
                continue
            title = checklist_title(rows, fallback)
            kind = checklist_kind(title)
            title = kind if kind != "BIM 체크리스트" else (fallback if fallback != "BIM 체크리스트" else title)
            for rec in parse_checklist_rows(rows, title):
                rec["sheet"] = ws.title
                items.append(rec)
    finally:
        wb.close()
    return {"items": items, "findings": findings}


def checklist_kind(fname):
    name = fname or ""
    m = re.search(r"디지털\s*목업\s*체크\s*리스트[_\s(]*([가-힣]+)", name)
    if m:
        trade = {"설비": "기계"}.get(m.group(1), m.group(1))  # 같은 양식이 차수에 따라 '설비'/'기계'로 불림
        return "디지털목업 체크리스트 ({0})".format(trade)
    if re.search(r"builderhub", name, re.I):
        return "BuilderHub-Q 모델 체크리스트"
    if re.search(r"설계\s*검토.*(품질|체크)", name):
        return "설계검토 품질 체크리스트"
    return "BIM 체크리스트"


def unit_type(fname, sheet=""):
    m = re.search(r"\((\d{2,3}[A-Z]?)\)", fname or "")
    if m:
        return m.group(1)
    return sheet if re.match(r"^\d{2,3}[A-Z]?$", sheet or "") else ""


def is_checklist_file(path):
    name = os.path.basename(path)
    if name.startswith("~$") or not name.lower().endswith((".xlsx", ".xlsm")):
        return False
    if not FILE_NAME_RE.search(name) or EXCLUDE_NAME_RE.search(name):
        return False
    d = os.path.dirname(path)
    parts = re.split(r"[\\/]", d)
    if any(OLD_DIR_RE.search(p) for p in parts):
        return False
    return not R.EXCLUDE_DIR_RE.search(d)


def find_checklist_files(project_root, walk=os.walk, listdir=os.listdir, isdir=os.path.isdir):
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
                subs = [d for d in listdir(pdir) if R.WORK_DIR_RE.match(d) and isdir(os.path.join(pdir, d))]
            except OSError:
                continue
            for sub in subs:
                for root, dirs, files in walk(os.path.join(pdir, sub)):
                    dirs[:] = [d for d in dirs if not R.EXCLUDE_DIR_RE.search(os.sep + d + os.sep)
                               and not OLD_DIR_RE.search(d)]
                    for f in files:
                        p = os.path.join(root, f)
                        if is_checklist_file(p):
                            found.append(p)
    return found


def _k(s):
    return R._key_text(s)


def collect(file_rows, registry):
    """file_rows: [(경로, mtime, {'items','findings'})] -> (항목 목록, 지적 목록). 최신 파일 값이 남는다."""
    items, findings = OrderedDict(), OrderedDict()
    for path, mtime, parsed in sorted(file_rows, key=lambda x: x[1]):
        if registry is not None and registry.is_excluded(path):
            continue  # 현장 목록에서 뺀 폴더
        proj = registry.from_path(path) if registry is not None else None
        pname = proj["name"] if proj else os.path.basename(os.path.dirname(path))
        use = (proj or {}).get("use_type", "")
        fname = os.path.basename(path)
        for rec in parsed.get("items", []):
            title = rec.get("title") or checklist_kind(fname)
            key = "|".join((_k(title), _k(rec.get("discipline", "")), _k(rec["item"])[:200]))
            it = items.get(key)
            if it is None:
                it = {k: rec[k] for k in ("item", "criterion", "section", "category", "discipline") if rec.get(k)}
                it.update({"title": title, "results": {}, "projects": {}})
                items[key] = it
            else:
                for k in ("criterion", "section", "category"):
                    if rec.get(k):
                        it[k] = rec[k]
            it["projects"][pname] = use
            it["source_path"], it["source_file"], it["sheet"], it["row"] = path, fname, rec.get("sheet", ""), rec.get("row", 0)
            label = pname
            unit = unit_type(fname, rec.get("sheet", ""))
            if unit:
                label = "{0} {1}".format(pname, unit)
            res = rec.get("result", "")
            if rec.get("count") not in (None, ""):
                res = "발굴 {0}건".format(rec["count"]) + (" " + res if res else "")
            if rec.get("note") and res:
                res = "{0} ({1})".format(res, rec["note"][:80])
            if res:
                it["results"][label] = res
            elif rec.get("note"):
                it["note"] = rec["note"]
        title = checklist_kind(fname)
        for rec in parsed.get("findings", []):
            unit = rec.get("unit") or unit_type(fname)
            key = "|".join((pname, _k(title), _k(unit), _k(rec.get("room", "")), _k(rec["content"])[:200]))
            findings[key] = {
                "title": title, "project": pname, "use_type": use, "unit": unit, "room": rec.get("room", ""),
                "content": rec["content"], "note": rec.get("note", "") or rec.get("ref", ""),
                "source_path": path, "source_file": fname, "sheet": rec.get("sheet", ""), "row": rec.get("row", 0),
            }
    return list(items.values()), list(findings.values())


def _item_line(it, single_project=""):
    line = "- " + it["item"]
    if it.get("category"):
        line = "- [{0}] {1}".format(it["category"], it["item"])
    if it.get("criterion"):
        line += " | 기준: " + it["criterion"]
    if it.get("results"):
        res = [(k[len(single_project):].strip() or k if single_project and k.startswith(single_project) else k, v)
               for k, v in it["results"].items()]
        bad = [(k, v) for k, v in res if re.search(r"부적합|NO|미준수|오류|상이|X", v)]
        shown = (bad + [x for x in res if x not in bad])[:6]
        line += " | 결과: " + "; ".join("{0} {1}".format(k, v) for k, v in shown)
        if len(res) > len(shown):
            line += " 외 {0}곳".format(len(res) - len(shown))
    elif it.get("note"):
        line += " | 참고: " + it["note"][:100]
    return line


def _projects_label(projects):
    names = list(projects)
    return ", ".join(names[:6]) + (" 외 {0}곳".format(len(names) - 6) if len(names) > 6 else "")


def checklist_chunks(items, findings, rel_root=""):
    """(ids, docs, metas): 체크리스트×소제목(×공종)마다 항목 최대 12개씩 묶은 조각 + 지적사항 묶음 조각."""
    groups = OrderedDict()
    for it in items:
        key = (it["title"], it.get("discipline", ""), it.get("section", ""))
        groups.setdefault(key, []).append(it)
    ids, docs, metas = [], [], []

    def rel(p):
        return os.path.relpath(p, rel_root).replace("\\", "/") if rel_root and p else p

    for (title, disc, section), its in groups.items():
        projects = OrderedDict()
        for it in its:
            projects.update(it["projects"])
        uses = sorted({u for u in projects.values() if u})
        for n in range(0, len(its), ITEMS_PER_CHUNK):
            part = its[n:n + ITEMS_PER_CHUNK]
            head = "[BIM 체크리스트] {0}".format(title)
            if disc:
                head += " / 공종: " + disc
            if section:
                head += " / " + section
            lines = [head, "쓴 프로젝트: " + _projects_label(projects) + (" ({0})".format(", ".join(uses)) if uses else "")]
            only = list(projects)[0] if len(projects) == 1 else ""
            lines += [_item_line(it, only) for it in part]
            key = "{0}|{1}|{2}|{3}".format(title, disc, section, n)
            ids.append("ck_" + hashlib.md5(key.encode("utf-8")).hexdigest()[:16])
            docs.append("\n".join(lines))
            src = part[-1].get("source_path", "")
            metas.append({
                "file_name": part[-1].get("source_file", ""),
                "domain_group": "체크리스트",
                "doc_category": "설계검토",
                "folder_path": os.path.dirname(rel(src)),
                "file_ext": "xlsx",
                "location": " ".join(x for x in (section or title, disc, "{0}-{1}".format(n + 1, n + len(part))) if x),
                "chunk_type": CHUNK_TYPE,
                "setup_topic": "{0}_{1}".format(title, disc),
                "drive_link": src,
                "project": list(projects)[0] if len(projects) == 1 else "",
                "use_type": uses[0] if len(uses) == 1 else "",
                "discipline": disc,
                "issue_type": "",
            })

    fgroups = OrderedDict()
    for f in findings:
        fgroups.setdefault((f["project"], f["title"], f["unit"]), []).append(f)
    for (proj, title, unit), fs in fgroups.items():
        for n in range(0, len(fs), ITEMS_PER_CHUNK):
            part = fs[n:n + ITEMS_PER_CHUNK]
            lines = ["[BIM 체크리스트 지적사항] {0} / 프로젝트: {1}{2} / 타입: {3}".format(
                title, proj, " ({0})".format(part[0]["use_type"]) if part[0].get("use_type") else "", unit or "-")]
            for f in part:
                lines.append("- {0}{1}{2}".format("[{0}] ".format(f["room"]) if f.get("room") else "", f["content"],
                                                  " ({0})".format(f["note"]) if f.get("note") else ""))
            key = "{0}|{1}|{2}|{3}".format(proj, title, unit, n)
            ids.append("ckf_" + hashlib.md5(key.encode("utf-8")).hexdigest()[:16])
            docs.append("\n".join(lines))
            src = part[-1]["source_path"]
            metas.append({
                "file_name": part[-1]["source_file"], "domain_group": proj, "doc_category": "설계검토",
                "folder_path": os.path.dirname(rel(src)), "file_ext": "xlsx",
                "location": "시트 {0} {1}-{2}".format(part[0]["sheet"], n + 1, n + len(part)),
                "chunk_type": FINDING_CHUNK_TYPE, "setup_topic": "{0}_{1}".format(title, unit),
                "drive_link": src, "project": proj, "use_type": part[0].get("use_type", ""),
                "discipline": "", "issue_type": "",
            })
    return ids, docs, metas


def load(index_dir):
    path = os.path.join(index_dir or "", ITEMS_FILE)
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data.get("items", []), data.get("findings", [])
    except Exception:
        return [], []


def _stats(items, findings):
    print("[체크리스트] 항목 {0}개 / 지적사항 {1}건".format(len(items), len(findings)))
    for t, c in Counter(i["title"] for i in items).most_common():
        print("  {0}: {1}개".format(t, c))
    for t, c in Counter("{0} {1}".format(f["title"], f["unit"]) for f in findings).most_common():
        print("  지적 {0}: {1}건".format(t, c))


def main():
    from data_pipeline import hybrid_server_sync as sync
    from data_pipeline import project_registry

    if not sync.IS_SERVER_ACCESSIBLE:
        print("[중단] 사내 서버에 접근할 수 없습니다.")
        return 2
    idx = sync.SYSTEM_INDEX_DIR
    if "--stats" in sys.argv:
        _stats(*load(idx))
        return 0
    root = project_registry.project_root_from_storage(sync.SERVER_STORAGE_PATH)
    registry = project_registry.load_registry(idx, ttl=0)
    t0 = time.time()
    files = find_checklist_files(root)
    print("[체크리스트] 대상 엑셀 {0}개".format(len(files)))
    file_rows = []
    for n, p in enumerate(files, 1):
        try:
            mtime = os.stat(p).st_mtime
            parsed = parse_workbook(p)
        except Exception as e:
            print("  [읽기 실패]", os.path.basename(p), str(e)[:120])
            continue
        print("  [{0}/{1}] {2} - 항목 {3} / 지적 {4}".format(n, len(files), os.path.basename(p),
                                                         len(parsed["items"]), len(parsed["findings"])), flush=True)
        if parsed["items"] or parsed["findings"]:
            file_rows.append((p, mtime, parsed))
    items, findings = collect(file_rows, registry)
    out = {"built_at": time.strftime("%Y-%m-%d %H:%M"), "parser_version": PARSER_VERSION,
           "files": len(files), "items": items, "findings": findings}
    with open(os.path.join(idx, ITEMS_FILE), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    print("[체크리스트] {0:.0f}초".format(time.time() - t0))
    _stats(items, findings)
    return 0


if __name__ == "__main__":
    sys.exit(main())
