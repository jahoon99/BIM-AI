"""
레빗 프로젝트 템플릿(.rte)을 검색할 수 있게 하는 모듈.

.rte는 레빗 없이는 읽을 수 없어서, 레빗에서 pyRevit 버튼(bridge/rte_template_info_pyrevit.py)으로
뷰 템플릿·뷰 필터·프로젝트 매개변수·뷰 목록을 JSON으로 뽑아 이 PC의 RTE_INFO_DIR에 둔다.
검색DB를 채울 때(.rte 파일 차례) 같은 이름의 JSON을 찾아 설명문 조각으로 바꾼다.
서버의 .rte 원본은 읽지도 고치지도 않는다.
"""
import json
import os

BASE_DIR = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
RTE_INFO_DIR = (os.getenv("RTE_INFO_DIR") or "").strip().strip('"') or os.path.join(BASE_DIR, "data_cache", "rte_info")
BLOCK_CHARS = 1000


def info_path(file_path, info_dir=None):
    return os.path.join(info_dir or RTE_INFO_DIR, os.path.basename(file_path) + ".json")


def load_info(file_path, info_dir=None):
    p = info_path(file_path, info_dir)
    if not os.path.exists(p):
        return None
    try:
        with open(p, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except Exception as e:
        print("[템플릿 정보 읽기 실패] {0}: {1}".format(p, e))
        return None


def _pack(title, lines, label):
    """줄 목록을 BLOCK_CHARS 안쪽 조각들로 묶는다. 각 조각 첫 줄에 제목을 붙여 조각만 봐도 무슨 내용인지 알게 한다."""
    blocks, cur, n = [], [], 1
    for ln in lines:
        if cur and len(title) + sum(len(x) + 1 for x in cur) + len(ln) > BLOCK_CHARS:
            blocks.append(("{0} {1}".format(label, n), title + "\n" + "\n".join(cur)))
            cur, n = [], n + 1
        cur.append(ln)
    if cur:
        blocks.append(("{0} {1}".format(label, n) if n > 1 else label, title + "\n" + "\n".join(cur)))
    return blocks


def _template_line(t):
    parts = [t.get("view_type") or ""]
    for key, name in (("scale", "축척 1:{0}"), ("detail_level", "상세 수준 {0}"), ("discipline", "분야 {0}"),
                      ("display_style", "표시 스타일 {0}"), ("phase_filter", "단계 필터 {0}")):
        if t.get(key) not in (None, ""):
            parts.append(name.format(t[key]))
    flt = t.get("filters") or []
    if flt:
        parts.append("필터 " + ", ".join(
            "{0}{1}".format(f.get("name", ""), "" if f.get("visible", True) else "(숨김)") for f in flt[:15]))
    hidden = t.get("hidden_categories") or []
    if hidden:
        parts.append("숨긴 카테고리 {0}개: {1}{2}".format(len(hidden), ", ".join(hidden[:12]), " 등" if len(hidden) > 12 else ""))
    return "- {0}: {1}".format(t.get("name", ""), " / ".join(p for p in parts if p))


def rte_blocks(file_path, info_dir=None):
    """검색용 (위치, 본문) 목록. JSON이 없으면 빈 목록(예전처럼 본문 없음으로 처리)."""
    info = load_info(file_path, info_dir)
    if not info:
        return []
    fname = os.path.basename(file_path)
    head = "[레빗 프로젝트 템플릿] {0}".format(fname)
    templates = info.get("view_templates") or []
    filters = info.get("filters") or []
    params = info.get("project_parameters") or []
    views = info.get("views") or {}

    by_type = {}
    for t in templates:
        by_type.setdefault(t.get("view_type") or "기타", []).append(t.get("name", ""))
    summary = [
        head,
        "BF 표준 프로젝트 템플릿 파일의 설정 정보입니다(레빗 {0}에서 추출).".format(info.get("revit_version") or "버전 미상"),
        "뷰 템플릿 {0}개, 뷰 필터 {1}개, 프로젝트 매개변수 {2}개.".format(len(templates), len(filters), len(params)),
        "뷰 템플릿 종류별: " + "; ".join("{0} {1}개({2})".format(k, len(v), ", ".join(v[:6]) + (" 등" if len(v) > 6 else ""))
                                       for k, v in sorted(by_type.items())),
    ]
    if views:
        summary.append("템플릿에 들어 있는 뷰: " + "; ".join("{0} {1}개".format(k, len(v)) for k, v in sorted(views.items())))
    blocks = [("개요", "\n".join(summary))]
    blocks += _pack(head + " - 뷰 템플릿(View Template) 설정", [_template_line(t) for t in templates], "뷰 템플릿")
    blocks += _pack(head + " - 뷰 필터", [
        "- {0}: 카테고리 {1}".format(f.get("name", ""), ", ".join((f.get("categories") or [])[:10]) or "미상")
        for f in filters], "뷰 필터")
    blocks += _pack(head + " - 프로젝트 매개변수", [
        "- {0} ({1}, 카테고리 {2}개)".format(p.get("name", ""), p.get("binding", ""), p.get("categories_count", 0))
        for p in params], "프로젝트 매개변수")
    view_lines = ["- {0}: {1}".format(k, ", ".join(v[:40]) + (" 등" if len(v) > 40 else "")) for k, v in sorted(views.items())]
    blocks += _pack(head + " - 뷰 목록", view_lines, "뷰 목록")
    return blocks
