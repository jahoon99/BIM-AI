"""
00_storage 받은 편지함 정리 도구.

흐름: 분류안 만들기(plan) -> 사람이 분류안 확인·수정(승인) -> 이동(apply) -> 'BF 파일 분석 & 동기화'.

- plan 은 서버 파일을 전혀 바꾸지 않는다. 분류안(.xlsx, .md)만 00_시스템인덱스/00_storage_분류 에 쓴다.
- apply 는 분류안에서 '실행'이 Y 인 행만 처리한다. 확인이 필요한 행은 기본값이 N 이다.
- 이동은 '이동'(복사 아님)이며, 대상에 같은 이름의 다른 파일이 있으면 덮어쓰지 않고 건너뛴다.
- 중복(SHA-256 동일)은 apply 시점에 해시를 다시 확인한 뒤에만 00_storage 쪽 사본을 지운다.
- 기존에 없던 폴더는 분류안의 '새 폴더' 칸에 표시되고, 그 행을 Y 로 승인해야 만든다.

명령줄:
  python data_pipeline/storage_sorter.py plan  [--root <서버 루트>] [--open]
  python data_pipeline/storage_sorter.py apply <분류안.xlsx | latest> [--root <서버 루트>] [--yes] [--no-sync]
  (run_storage_sort.bat 이 두 단계를 차례로 실행한다)
"""
import os
import re
import sys
import csv
import shutil
import hashlib
import datetime
import argparse
from collections import defaultdict

BASE_DIR = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

ARCHIVE_DIR_NAME = "99_bf_archive"
INBOX_DIR_NAME = "00_storage"
MANUAL = "Manual_Folder"
BIMFILE = "BIM_File_Folder"
FAMILY_DIR = BIMFILE + "/00_레빗_패밀리"
IMAGE_DIR = MANUAL + "/10_BIM이미지"
PLAN_DIR_NAME = "00_storage_분류"

F01 = MANUAL + "/01_대외BIM지침서"
F02 = MANUAL + "/02_BF_표준및세팅"
F03 = MANUAL + "/03_뷰어_협업가이드"
F04 = MANUAL + "/04_BIM검토보고서"
F05 = MANUAL + "/05_BIM검토리스트"
F06 = MANUAL + "/06_BIM수량산출서"
F07 = MANUAL + "/07_BIM견적서"
F08 = MANUAL + "/08_BIM기술제안및공정시뮬레이션"
F09 = MANUAL + "/09_자재마감및스펙북"

ACTION_MOVE = "이동"
ACTION_DUP = "중복삭제"
ACTION_REVIEW = "확인필요"

PLAN_COLUMNS = ["번호", "실행", "판단", "원본", "대상폴더", "근거", "크기MB", "SHA256", "동일본", "새폴더", "수정시각"]

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp", ".tif", ".tiff"}
VIDEO_EXTS = {".mp4", ".mov", ".avi", ".wmv", ".mkv", ".webm", ".m4v"}
REVIT_FAMILY_EXTS = {".rfa"}
BIM_MODEL_EXTS = {".rvt", ".rte", ".rft", ".nwd", ".nwc", ".nwf", ".ifc", ".dwfx", ".dwf"}
SHEET_EXTS = {".xlsx", ".xls", ".xlsm", ".csv"}
DOC_EXTS = {".pdf", ".pptx", ".ppt", ".docx", ".doc", ".hwp", ".hwpx"}
SKIP_NAMES = {"thumbs.db", "desktop.ini", ".ds_store"}
YEAR_DIR_RE = re.compile(r"^(19|20)\d{2}\s*년?$")


def _has(text, *words):
    return any(w in text for w in words)


def classify(file_name, site_folder=""):
    """
    파일 하나의 대상 폴더를 정한다. 반환: (대상폴더 또는 "", 근거, 확인필요 여부)
    대상폴더는 99_bf_archive 기준 상대경로('/' 구분)다.
    규칙 순서는 2026-12-03 분류(이동 66건)와 사용자가 정한 예외를 따른다.
    """
    name = file_name.lower()
    site = (site_folder or "").lower()
    ext = os.path.splitext(name)[1]
    stem = os.path.splitext(name)[0]
    compact = re.sub(r"[\s_\-]", "", stem)

    if ext in REVIT_FAMILY_EXTS:
        return FAMILY_DIR, "Revit 패밀리: 버전·공종 폴더 지정 필요", True
    if ext in BIM_MODEL_EXTS:
        return BIMFILE, "Revit·Navisworks 등 BIM 원본", False
    if ext in VIDEO_EXTS:
        return F08, "영상(공정·시뮬레이션)", False
    if ext in IMAGE_EXTS:
        project = project_name_of(site_folder)
        if not project:
            return IMAGE_DIR, "이미지: 프로젝트명 하위폴더 지정 필요", True
        return IMAGE_DIR + "/" + _safe_dir_name(project), "이미지 → 프로젝트명 하위폴더", False

    if ext not in SHEET_EXTS and ext not in DOC_EXTS:
        return "", "분류 규칙에 없는 형식({0})".format(ext or "확장자 없음"), True

    if _has(compact, "월간보고", "업무현황"):
        return F04, "월간·업무현황 보고서", False
    if _has(compact, "견적"):
        return F07, "견적서", False
    if _has(compact, "공정", "시퀀스", "시뮬레이션", "기술제안", "제안서", "sequence", "simulation"):
        return F08, "공정 시퀀스·시뮬레이션·기술제안", False
    if ext in SHEET_EXTS and _has(compact, "리스트", "체크", "list", "issue", "이슈", "품질"):
        return F05, "검토·품질 체크리스트", False
    if _has(compact, "검토보고"):
        return F04, "BIM 검토보고서", False
    if _has(compact, "수량", "물량", "내역", "산출", "qto"):
        return F06, "수량·물량·내역 산출", False
    if _has(compact, "스펙북", "자재", "마감재", "specbook"):
        return F09, "자재·마감·스펙북", False
    if _has(compact, "bcf", "트림블", "trimble", "뷰어", "viewer", "협업", "활용프로세스", "사용법"):
        return F03, "뷰어·협업 가이드", False
    if _has(compact, "지침", "가이드라인", "guideline", "발주처"):
        return F01, "대외 BIM 지침", True
    if _has(compact, "표준", "세팅", "템플릿", "template", "매뉴얼", "manual"):
        return F02, "BF 표준·세팅", True
    if _has(compact, "보고서", "보고", "리뷰", "review", "목업", "mockup", "이미지북", "acc2d", "2d시트", "작성현황", "report"):
        return F04, "BIM 검토·납품·목업 보고서", False
    if ext in SHEET_EXTS and _has(compact, "검토"):
        return F05, "검토 엑셀", False
    if "공정시뮬레이션" in re.sub(r"\s", "", site):
        return F08, "현장 폴더명이 '공정시뮬레이션'", True
    if ext in DOC_EXTS:
        return F04, "파일명으로 판단 어려움, 보고서로 추정", True
    return "", "파일명으로 판단 어려움", True


def project_name_of(site_folder):
    """현장 폴더명 '발주처_현장명'에서 발주처를 뺀 현장명. 밑줄이 없으면 그대로 쓴다."""
    name = (site_folder or "").strip()
    if "_" in name:
        rest = name.split("_", 1)[1].strip()
        if rest:
            return rest
    return name


def _safe_dir_name(name):
    cleaned = re.sub(r'[<>:"/\\|?*]', "_", name).strip().rstrip(".")
    return cleaned or "기타"


def site_folder_of(rel_in_inbox):
    """00_storage 안 상대경로에서 현장(프로젝트) 폴더명을 찾는다. 연도 폴더는 건너뛴다."""
    parts = rel_in_inbox.replace("\\", "/").split("/")[:-1]
    for p in reversed(parts):
        if not YEAR_DIR_RE.match(p.strip()):
            return p
    return ""


def sha256_of(path, chunk=4 * 1024 * 1024):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest().upper()


def _norm_rel(path):
    return path.replace("\\", "/")


def _to_win(path):
    return path.replace("/", "\\")


def _list_files(root, skip_dirs=()):
    out = []
    if not os.path.isdir(root):
        return out
    for cur, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if not d.startswith(".") and os.path.join(cur, d) not in skip_dirs]
        for fn in files:
            if fn.startswith(("~$", ".")) or fn.lower() in SKIP_NAMES:
                continue
            out.append(os.path.join(cur, fn))
    return out


def _mtime_str(path):
    return datetime.datetime.fromtimestamp(os.path.getmtime(path)).strftime("%Y-%m-%d %H:%M:%S")


def build_plan(storage_root, progress=None):
    """
    00_storage 를 읽어 분류안 행 목록을 만든다. 서버 파일은 바꾸지 않는다.
    storage_root: 99_bf_archive 의 부모 폴더(SERVER_STORAGE_PATH).
    """
    archive = os.path.join(storage_root, ARCHIVE_DIR_NAME)
    inbox = os.path.join(archive, INBOX_DIR_NAME)
    if not os.path.isdir(inbox):
        raise FileNotFoundError("00_storage 폴더를 찾을 수 없습니다: {0}".format(inbox))

    inbox_files = sorted(_list_files(inbox))
    existing = _list_files(archive, skip_dirs={inbox})

    by_size = defaultdict(list)
    for p in existing:
        try:
            by_size[os.path.getsize(p)].append(p)
        except OSError:
            pass
    inbox_sizes = defaultdict(int)
    for p in inbox_files:
        inbox_sizes[os.path.getsize(p)] += 1

    hash_cache = {}

    def get_hash(p):
        if p not in hash_cache:
            hash_cache[p] = sha256_of(p)
        return hash_cache[p]

    existing_dirs = set()
    for cur, dirs, _ in os.walk(archive):
        for d in dirs:
            existing_dirs.add(_norm_rel(os.path.relpath(os.path.join(cur, d), archive)))

    rows = []
    seen_in_inbox = {}
    planned_dest = {}
    total = len(inbox_files)
    for i, src in enumerate(inbox_files, 1):
        if progress:
            progress(i, total, os.path.basename(src))
        rel_in_inbox = _norm_rel(os.path.relpath(src, inbox))
        fname = os.path.basename(src)
        size = os.path.getsize(src)
        target, reason, needs_review = classify(fname, site_folder_of(rel_in_inbox))

        digest = ""
        dup_of = ""
        candidates = by_size.get(size, [])
        if candidates or inbox_sizes[size] > 1:
            digest = get_hash(src)
            for c in candidates:
                if get_hash(c) == digest:
                    dup_of = _norm_rel(os.path.relpath(c, archive))
                    break
            if not dup_of and digest in seen_in_inbox:
                dup_of = seen_in_inbox[digest]
            if digest not in seen_in_inbox:
                seen_in_inbox[digest] = INBOX_DIR_NAME + "/" + rel_in_inbox

        row = {
            "번호": str(i),
            "원본": rel_in_inbox,
            "크기MB": "{0:.1f}".format(size / (1024 * 1024)),
            "SHA256": digest,
            "동일본": dup_of,
            "새폴더": "",
            "수정시각": _mtime_str(src),
        }
        if dup_of:
            row.update({"판단": ACTION_DUP, "대상폴더": "", "실행": "Y",
                        "근거": "이미 같은 파일 있음(해시 일치)"})
        else:
            dest_rel = (target + "/" + fname) if target else ""
            conflict = ""
            if target:
                dest_abs = os.path.join(archive, *target.split("/"), fname)
                if os.path.exists(dest_abs):
                    conflict = "대상에 같은 이름의 다른 파일이 있음"
                elif dest_rel.lower() in planned_dest:
                    conflict = "00_storage 안에 같은 이름의 다른 파일이 있음(#{0})".format(planned_dest[dest_rel.lower()])
                else:
                    planned_dest[dest_rel.lower()] = str(i)
            if conflict:
                needs_review = True
                reason = reason + " / " + conflict
            if target and target not in existing_dirs:
                row["새폴더"] = target
            row.update({
                "판단": ACTION_REVIEW if needs_review else ACTION_MOVE,
                "대상폴더": target,
                "근거": reason,
                "실행": "N" if (needs_review or not target) else "Y",
            })
        rows.append(row)
    return rows


def plan_dir(storage_root):
    return os.path.join(storage_root, "00_시스템인덱스", PLAN_DIR_NAME)


def write_plan(rows, storage_root, stamp=None):
    stamp = stamp or datetime.datetime.now().strftime("%Y%m%d_%H%M")
    out_dir = plan_dir(storage_root)
    os.makedirs(out_dir, exist_ok=True)
    xlsx_path = os.path.join(out_dir, "분류안_{0}.xlsx".format(stamp))
    md_path = os.path.join(out_dir, "분류안_{0}.md".format(stamp))
    save_plan_xlsx(rows, xlsx_path)
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(plan_markdown(rows, stamp))
    return xlsx_path, md_path


def save_plan_xlsx(rows, path):
    """엑셀에서 '실행'(Y/N)과 '대상폴더'를 고칠 수 있는 분류안. 확인필요 행은 노란색."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation

    wb = Workbook()
    ws = wb.active
    ws.title = "분류안"
    ws.append(PLAN_COLUMNS)
    for c in ws[1]:
        c.font = Font(bold=True)
    review_fill = PatternFill("solid", fgColor="FFF2CC")
    dup_fill = PatternFill("solid", fgColor="EDEDED")
    for r in rows:
        ws.append([r.get(k, "") for k in PLAN_COLUMNS])
        fill = review_fill if r["판단"] == ACTION_REVIEW else dup_fill if r["판단"] == ACTION_DUP else None
        if fill:
            for c in ws[ws.max_row]:
                c.fill = fill
    dv = DataValidation(type="list", formula1='"Y,N"', allow_blank=False)
    ws.add_data_validation(dv)
    if rows:
        dv.add("B2:B{0}".format(len(rows) + 1))
    widths = {"A": 6, "B": 6, "C": 10, "D": 70, "E": 45, "F": 40, "G": 8, "H": 12, "I": 45, "J": 30, "K": 19}
    for col, w in widths.items():
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    wb.save(path)


def load_plan(path):
    """분류안(.xlsx 또는 .tsv)을 읽는다."""
    if path.lower().endswith(".xlsx"):
        from openpyxl import load_workbook
        wb = load_workbook(path, read_only=True, data_only=True)
        ws = wb.worksheets[0]
        it = ws.iter_rows(values_only=True)
        header = [str(h or "").strip() for h in next(it)]
        rows = [dict(zip(header, ["" if v is None else str(v) for v in vals])) for vals in it if any(vals)]
        wb.close()
    else:
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f, delimiter="\t"))
    for r in rows:
        for k in PLAN_COLUMNS:
            r[k] = (r.get(k) or "").strip()
    return rows


def latest_plan(storage_root):
    d = plan_dir(storage_root)
    if not os.path.isdir(d):
        return ""
    cands = [os.path.join(d, f) for f in os.listdir(d) if f.startswith("분류안_") and f.endswith(".xlsx") and not f.startswith("~$")]
    return max(cands, key=os.path.getmtime) if cands else ""


def summarize(rows):
    counts = defaultdict(int)
    for r in rows:
        if r["판단"] == ACTION_DUP:
            counts["중복(삭제)"] += 1
        elif r["판단"] == ACTION_REVIEW:
            counts["확인필요"] += 1
        else:
            counts[r["대상폴더"]] += 1
    new_dirs = sorted({r["새폴더"] for r in rows if r.get("새폴더")})
    return dict(counts), new_dirs


def plan_markdown(rows, stamp):
    counts, new_dirs = summarize(rows)
    lines = [
        "# 00_storage 분류안 ({0})".format(stamp),
        "",
        "아직 아무 파일도 옮기지 않았습니다. 같은 이름의 .xlsx 에서 '실행'을 Y/N 으로, '대상폴더'를 고쳐 승인한 뒤 실행합니다.",
        "",
        "| 대상 | 파일 수 |",
        "| --- | --- |",
    ]
    for k in sorted(counts):
        lines.append("| {0} | {1} |".format(k, counts[k]))
    if new_dirs:
        lines += ["", "## 새로 만들 폴더 (승인 필요)", ""] + ["- `{0}`".format(d) for d in new_dirs]
    review = [r for r in rows if r["판단"] == ACTION_REVIEW]
    if review:
        lines += ["", "## 확인필요 ({0}건, 기본 실행 N)".format(len(review)), "",
                  "| # | 원본 | 제안 폴더 | 근거 |", "| --- | --- | --- | --- |"]
        for r in review:
            lines.append("| {0} | {1} | {2} | {3} |".format(r["번호"], r["원본"], r["대상폴더"] or "-", r["근거"]))
    lines += ["", "## 전체", "", "| # | 실행 | 판단 | 원본 | 대상폴더 | 근거 | MB |", "| --- | --- | --- | --- | --- | --- | --- |"]
    for r in rows:
        dest = r["대상폴더"] if r["판단"] != ACTION_DUP else "동일본: " + r["동일본"]
        lines.append("| {0} | {1} | {2} | {3} | {4} | {5} | {6} |".format(
            r["번호"], r["실행"], r["판단"], r["원본"], dest, r["근거"], r["크기MB"]))
    return "\n".join(lines) + "\n"


def _validate_target(target):
    t = _norm_rel(target).strip("/")
    if not t or ".." in t.split("/") or re.match(r"^[a-zA-Z]:", t):
        return ""
    if not (t == BIMFILE or t.startswith(BIMFILE + "/") or t == MANUAL or t.startswith(MANUAL + "/")):
        return ""
    return t


def apply_plan(rows, storage_root, log_path=None, progress=None):
    """
    승인된 분류안(실행=Y)을 실행한다. 반환: dict(moved, deleted, skipped=[(번호, 원본, 사유)], log_path)
    """
    archive = os.path.join(storage_root, ARCHIVE_DIR_NAME)
    inbox = os.path.join(archive, INBOX_DIR_NAME)
    approved_new_dirs = {_norm_rel(r["새폴더"]).strip("/") for r in rows
                         if r.get("새폴더") and r.get("실행", "").upper() == "Y"}
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    if not log_path:
        os.makedirs(plan_dir(storage_root), exist_ok=True)
        log_path = os.path.join(plan_dir(storage_root), "이동기록_{0}.tsv".format(stamp))

    moved, deleted, skipped, log_rows = 0, 0, [], []

    def now():
        return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    todo = [r for r in rows if r.get("실행", "").upper() == "Y"]
    for i, r in enumerate(todo, 1):
        if progress:
            progress(i, len(todo), r["원본"])
        rel = _norm_rel(r["원본"]).strip("/")
        if not rel or ".." in rel.split("/"):
            skipped.append((r["번호"], r["원본"], "원본 경로가 올바르지 않음"))
            continue
        src = os.path.join(inbox, *rel.split("/"))
        src_label = _to_win(INBOX_DIR_NAME + "/" + rel)
        if not os.path.isfile(src):
            skipped.append((r["번호"], r["원본"], "원본이 없음(이미 옮겨졌거나 삭제됨)"))
            continue
        if r.get("수정시각") and _mtime_str(src) != r["수정시각"]:
            skipped.append((r["번호"], r["원본"], "분류안 작성 후 파일이 바뀜, 분류안을 다시 만드세요"))
            continue

        if r["판단"] == ACTION_DUP:
            dup = _norm_rel(r.get("동일본", "")).strip("/")
            dup_abs = os.path.join(archive, *dup.split("/")) if dup and ".." not in dup.split("/") else ""
            if not dup_abs or not os.path.isfile(dup_abs) or os.path.abspath(dup_abs) == os.path.abspath(src):
                skipped.append((r["번호"], r["원본"], "동일본을 찾을 수 없음"))
                continue
            digest = sha256_of(src)
            if digest != sha256_of(dup_abs):
                skipped.append((r["번호"], r["원본"], "동일본과 해시가 다름"))
                continue
            os.remove(src)
            deleted += 1
            log_rows.append([now(), "삭제(중복)", src_label, "동일본: " + _to_win(dup), "SHA256=" + digest])
            continue

        target = _validate_target(r.get("대상폴더", ""))
        if not target:
            skipped.append((r["번호"], r["원본"], "대상폴더가 비었거나 BIM_File_Folder/Manual_Folder 밖임"))
            continue
        dest_dir = os.path.join(archive, *target.split("/"))
        if not os.path.isdir(dest_dir):
            if target not in approved_new_dirs:
                skipped.append((r["번호"], r["원본"], "대상 폴더가 없고 새 폴더로 승인되지 않음: " + target))
                continue
            os.makedirs(dest_dir, exist_ok=True)
            log_rows.append([now(), "폴더생성", "-", _to_win(target), "분류안 승인"])
        dest = os.path.join(dest_dir, os.path.basename(src))
        if os.path.exists(dest):
            skipped.append((r["번호"], r["원본"], "대상에 같은 이름의 파일이 있음(덮어쓰지 않음)"))
            continue
        size = os.path.getsize(src)
        shutil.move(src, dest)
        if not os.path.isfile(dest) or os.path.getsize(dest) != size:
            skipped.append((r["번호"], r["원본"], "이동 후 크기 확인 실패, 직접 확인 필요"))
            continue
        moved += 1
        log_rows.append([now(), "이동", src_label, _to_win(target + "/" + os.path.basename(src)), "-"])

    for num, src_rel, why in skipped:
        log_rows.append([now(), "건너뜀", _to_win(INBOX_DIR_NAME + "/" + src_rel), "-", "#{0} {1}".format(num, why)])

    _remove_empty_dirs(inbox)

    with open(log_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter="\t")
        w.writerow(["일시", "작업", "원래 위치", "새 위치(또는 동일본)", "비고"])
        w.writerows(log_rows)
    return {"moved": moved, "deleted": deleted, "skipped": skipped, "log_path": log_path}


def _remove_empty_dirs(inbox):
    """00_storage 안에서 비게 된 하위 폴더만 지운다(00_storage 자체는 남김)."""
    for cur, dirs, files in os.walk(inbox, topdown=False):
        if os.path.abspath(cur) == os.path.abspath(inbox):
            continue
        try:
            leftovers = [f for f in os.listdir(cur) if f.lower() not in SKIP_NAMES]
            if not leftovers:
                for f in os.listdir(cur):
                    os.remove(os.path.join(cur, f))
                os.rmdir(cur)
        except OSError:
            pass


def default_storage_root():
    from data_pipeline.hybrid_server_sync import SERVER_STORAGE_PATH, IS_SERVER_ACCESSIBLE
    if not IS_SERVER_ACCESSIBLE:
        raise RuntimeError("사내 서버에 연결할 수 없습니다: {0}".format(SERVER_STORAGE_PATH))
    return SERVER_STORAGE_PATH


def run_sync():
    from data_pipeline.hybrid_server_sync import scan_hybrid_server_and_update
    return scan_hybrid_server_and_update(sync_sheets=True, ingest_new_docs=True)


def _print_progress(i, total, name):
    print("  [{0}/{1}] {2}".format(i, total, name))


def main(argv=None):
    ap = argparse.ArgumentParser(description="00_storage 분류안 만들기·승인 후 이동·동기화")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_plan = sub.add_parser("plan", help="분류안 만들기(파일은 옮기지 않음)")
    p_plan.add_argument("--root", help="서버 루트(99_bf_archive 의 부모). 생략 시 .env 의 SERVER_STORAGE_PATH")
    p_plan.add_argument("--open", action="store_true", help="만든 분류안을 엑셀로 연다")
    p_apply = sub.add_parser("apply", help="승인한 분류안대로 이동한 뒤 동기화")
    p_apply.add_argument("plan", help="분류안 파일 경로, 또는 latest(가장 최근 분류안)")
    p_apply.add_argument("--root")
    p_apply.add_argument("--yes", action="store_true", help="확인 질문 없이 실행")
    p_apply.add_argument("--no-sync", action="store_true", help="이동만 하고 동기화는 하지 않음")
    args = ap.parse_args(argv)

    root = args.root or default_storage_root()

    if args.cmd == "plan":
        rows = build_plan(root, progress=_print_progress)
        xlsx, md = write_plan(rows, root)
        counts, new_dirs = summarize(rows)
        print("\n[분류안 완료] {0}개 파일".format(len(rows)))
        for k in sorted(counts):
            print("  {0}: {1}".format(k, counts[k]))
        if new_dirs:
            print("  새 폴더(승인 필요): " + ", ".join(new_dirs))
        print("\n분류안: {0}\n요약: {1}".format(xlsx, md))
        if args.open and hasattr(os, "startfile"):
            os.startfile(xlsx)
        return 0

    plan_path = latest_plan(root) if args.plan == "latest" else args.plan
    if not plan_path or not os.path.isfile(plan_path):
        print("분류안을 찾을 수 없습니다: {0}".format(args.plan))
        return 1
    print("[분류안] " + plan_path)
    rows = load_plan(plan_path)
    todo = [r for r in rows if r.get("실행", "").upper() == "Y"]
    counts, _ = summarize(todo)
    print("[승인된 작업] {0}건".format(len(todo)))
    for k in sorted(counts):
        print("  {0}: {1}".format(k, counts[k]))
    if not todo:
        print("실행할 행이 없습니다.")
        return 0
    if not args.yes:
        ans = input("\n위 내용대로 서버 파일을 옮기고 중복은 지웁니다. 진행할까요? (Y/N): ").strip().upper()
        if ans != "Y":
            print("취소했습니다. 파일은 그대로입니다.")
            return 1
    res = apply_plan(rows, root, progress=_print_progress)
    print("\n[이동 완료] 이동 {0} / 중복 삭제 {1} / 건너뜀 {2}".format(res["moved"], res["deleted"], len(res["skipped"])))
    for num, src, why in res["skipped"]:
        print("  건너뜀 #{0} {1}: {2}".format(num, src, why))
    print("기록: " + res["log_path"])
    if not args.no_sync and (res["moved"] or res["deleted"]):
        print("\n[BF 파일 분석 & 동기화 실행]")
        items, slides, ok = run_sync()
        print("[동기화 완료] 산출물 {0}건 / 장표 {1}장 / 시트 반영 {2}".format(len(items), len(slides), ok))
    return 0


if __name__ == "__main__":
    sys.exit(main())
