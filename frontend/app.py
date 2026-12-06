import os
import io
import re
import sys
import zipfile
from collections import defaultdict
import streamlit as st

BASE_DIR = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

STREAMLIT_CONFIG_DIR = os.path.join(BASE_DIR, ".streamlit")
STREAMLIT_CONFIG_PATH = os.path.join(STREAMLIT_CONFIG_DIR, "config.toml")
try:
    os.makedirs(STREAMLIT_CONFIG_DIR, exist_ok=True)
    with open(STREAMLIT_CONFIG_PATH, "w", encoding="utf-8") as cf:
        cf.write(
            '[theme]\n'
            'base="light"\n'
            'primaryColor="#0F172A"\n'
            'backgroundColor="#F8FAFC"\n'
            'secondaryBackgroundColor="#FFFFFF"\n'
            'textColor="#0F172A"\n'
            'font="sans serif"\n'
        )
except Exception:
    pass

from backend.bim_agent import (
    get_ai_response,
    get_cached_sheet_records,
    get_indexed_manual_list,
    find_referenced_server_files,
    generate_revit_shared_param_file,
    generate_revit_setup_script
)
from data_pipeline.hybrid_server_sync import (
    SERVER_STORAGE_PATH,
    EXCEL_LEDGER_PATH,
    TAXONOMY_USAGE,
    TAXONOMY_METHOD,
    TAXONOMY_DISCIPLINE,
    TAXONOMY_TASK,
    scan_hybrid_server_and_update,
    load_showcase_catalog,
    load_showcase_slides,
    load_showcase_quantities,
)
from data_pipeline import storage_sorter
from data_pipeline.evidence_consistency import (
    UNSPECIFIED_LABEL,
    ArchiveSessionController,
    build_evidence_comparison_report,
    build_evidence_pdf,
    build_evidence_zip,
    extract_single_pdf_page_bytes_exact,
    resolve_record_source_path,
    select_evidence_bundle,
)

TAB1_TITLE = "산출물 아카이브"
TAB2_TITLE = "AI 지식 어시스턴트"
TAB3_TITLE = "Revit 자동 세팅"

st.set_page_config(
    page_title="비아이엠팩토리 사내 통합 자료 기반 AI 업무 지원 시스템",
    layout="wide",
    initial_sidebar_state="collapsed"
)

st.markdown("""
<style>
@import url('https://cdn.jsdelivr.net/gh/orioncactus/pretendard/dist/web/static/pretendard.css');

html, body, [class*="css"], .stApp {
    font-family: 'Pretendard', -apple-system, BlinkMacSystemFont, system-ui, Roboto, sans-serif !important;
    background-color: #F8FAFC !important;
    color: #0F172A !important;
}

.block-container {
    padding-top: 2.2rem !important;
    padding-bottom: 3rem !important;
    max-width: 1440px !important;
}

.modern-header {
    background-color: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 12px;
    padding: 24px 30px;
    margin-bottom: 20px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    box-shadow: 0 1px 3px rgba(15, 23, 42, 0.03);
}
.modern-badge {
    display: inline-block;
    background-color: #F1F5F9;
    color: #475569 !important;
    font-size: 11px;
    font-weight: 700;
    padding: 4px 10px;
    border-radius: 6px;
    letter-spacing: 0.8px;
    margin-bottom: 8px;
}
.modern-title {
    font-size: 24px;
    font-weight: 800;
    color: #0F172A !important;
    letter-spacing: -0.5px;
    margin: 0;
}
.modern-subtitle {
    font-size: 13.5px;
    color: #64748B !important;
    margin-top: 4px;
    font-weight: 400;
}

div[data-baseweb="tab-list"] {
    background-color: #E2E8F0 !important;
    padding: 5px !important;
    border-radius: 10px !important;
    gap: 6px !important;
    width: fit-content !important;
    border-bottom: none !important;
    margin-bottom: 18px !important;
}
button[data-baseweb="tab"] {
    background-color: transparent !important;
    border: none !important;
    border-radius: 7px !important;
    padding: 9px 22px !important;
    height: auto !important;
    box-shadow: none !important;
    transition: all 0.15s ease !important;
}
button[data-baseweb="tab"] p {
    font-size: 14.5px !important;
    font-weight: 600 !important;
    color: #475569 !important;
    margin: 0 !important;
}
button[data-baseweb="tab"]:hover {
    background-color: rgba(255, 255, 255, 0.5) !important;
}
button[data-baseweb="tab"][aria-selected="true"] {
    background-color: #FFFFFF !important;
    box-shadow: 0 1px 3px rgba(15, 23, 42, 0.1), 0 1px 2px rgba(15, 23, 42, 0.06) !important;
}
button[data-baseweb="tab"][aria-selected="true"] p {
    color: #0F172A !important;
    font-weight: 700 !important;
}
div[data-baseweb="tab-highlight"] {
    display: none !important;
}

span[data-baseweb="tag"] {
    background-color: #F1F5F9 !important;
    border: 1px solid #CBD5E1 !important;
    border-radius: 6px !important;
    padding: 2px 8px !important;
}
span[data-baseweb="tag"] span {
    color: #0F172A !important;
    font-weight: 600 !important;
    font-size: 13px !important;
}
span[data-baseweb="tag"] svg {
    fill: #475569 !important;
    color: #475569 !important;
}

div[data-baseweb="select"] > div {
    background-color: #FFFFFF !important;
    border: 1px solid #CBD5E1 !important;
    border-radius: 8px !important;
    min-height: 40px !important;
    box-shadow: none !important;
}
div[data-baseweb="select"] > div:hover {
    border-color: #64748B !important;
}

div.stButton > button, div.stDownloadButton > button {
    border-radius: 8px !important;
    font-weight: 600 !important;
    font-size: 14px !important;
    padding: 0.65rem 1.1rem !important;
    border: 1px solid #CBD5E1 !important;
    background-color: #FFFFFF !important;
    color: #1E293B !important;
    box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04) !important;
    transition: all 0.15s ease !important;
}
div.stButton > button:hover, div.stDownloadButton > button:hover {
    background-color: #F8FAFC !important;
    border-color: #64748B !important;
    color: #0F172A !important;
}
div.stButton > button[kind="primary"], div.stDownloadButton > button[kind="primary"] {
    background-color: #1D4ED8 !important;
    color: #FFFFFF !important;
    border: 1px solid #1D4ED8 !important;
    font-weight: 700 !important;
    box-shadow: 0 2px 6px rgba(29, 78, 216, 0.22) !important;
}
div.stButton > button[kind="primary"]:hover, div.stDownloadButton > button[kind="primary"]:hover {
    background-color: #1E40AF !important;
    border-color: #1E40AF !important;
}
div.stButton > button[kind="primary"] *, div.stDownloadButton > button[kind="primary"] * {
    color: #FFFFFF !important;
}

div[data-testid="stVerticalBlockBorderWrapper"] {
    background-color: #FFFFFF !important;
    border: 1px solid #E2E8F0 !important;
    border-radius: 12px !important;
    box-shadow: 0 1px 3px rgba(15, 23, 42, 0.03) !important;
}

.result-dashboard-card {
    background: linear-gradient(135deg, #0F172A 0%, #1E293B 100%);
    border-radius: 12px;
    padding: 22px 28px;
    color: #FFFFFF !important;
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 16px;
    box-shadow: 0 4px 12px rgba(15, 23, 42, 0.08);
}
.result-dashboard-title {
    font-size: 18px;
    font-weight: 800;
    color: #FFFFFF !important;
    margin-bottom: 4px;
}
.result-dashboard-sub {
    font-size: 13px;
    color: #CBD5E1 !important;
}
.kpi-group {
    display: flex;
    gap: 14px;
}
.kpi-box {
    background-color: rgba(255, 255, 255, 0.1);
    border: 1px solid rgba(255, 255, 255, 0.18);
    border-radius: 10px;
    padding: 10px 20px;
    text-align: center;
    min-width: 115px;
}
.kpi-label {
    font-size: 12px;
    color: #CBD5E1 !important;
    font-weight: 600;
    margin-bottom: 2px;
}
.kpi-value {
    font-size: 22px;
    color: #FFFFFF !important;
    font-weight: 800;
}

.action-card-title {
    font-size: 15.5px;
    font-weight: 800;
    color: #0F172A !important;
    margin-bottom: 4px;
}
.action-card-desc {
    font-size: 13px;
    color: #64748B !important;
    margin-bottom: 14px;
    min-height: 36px;
}

div[data-testid="stAlert"] {
    background-color: #F8FAFC !important;
    border: 1px solid #E2E8F0 !important;
    color: #334155 !important;
    border-radius: 8px !important;
}
</style>
""", unsafe_allow_html=True)


def resolve_local_file_path(item):
    return resolve_record_source_path(item)


def extract_single_pdf_page_bytes(pdf_path, page_num=1):
    try:
        return extract_single_pdf_page_bytes_exact(pdf_path, page_num=page_num)
    except Exception:
        return b""


def match_multi_categories(item_list_field, selected_list):
    if not selected_list:
        return True
    item_set = set(item_list_field or [])
    return any(sel in item_set for sel in selected_list)


def sort_by_arch_priority(items_or_slides, sel_discs):
    """
    사용자가 '토목/가시설'을 명시적으로 선택한 경우가 아니라면,
    단위세대·주동·기준층·골조·단열 등 건축 장표 및 파일을 최상단에 우선 정렬합니다.
    """
    if sel_discs and "토목/가시설" in sel_discs and len(sel_discs) == 1:
        return items_or_slides
    return sorted(
        items_or_slides,
        key=lambda x: (x.get("arch_priority", 0), -x.get("page_num", 1)),
        reverse=True
    )


def build_multi_project_merged_pdf(proj_slides_map, max_slides_per_project=None):
    fake_slides = []
    projects = sorted(list(proj_slides_map.keys()))
    trimmed_map = {}
    for proj_name in projects:
        s_list = proj_slides_map.get(proj_name, [])
        chosen = s_list[:max_slides_per_project] if max_slides_per_project is not None else list(s_list)
        trimmed_map[proj_name] = chosen
        fake_slides.extend(chosen)
    bundle = {
        "is_empty": len(fake_slides) == 0,
        "projects": projects,
        "proj_slides_map": trimmed_map,
        "slides": fake_slides,
    }
    pdf_bytes, manifest = build_evidence_pdf(bundle)
    return pdf_bytes, len(manifest)


def build_multi_project_structured_zip(proj_files_map, proj_slides_map, summary_md_text="", proj_quantities_map=None):
    proj_quantities_map = proj_quantities_map or {}
    projects = sorted(list(set(list(proj_files_map.keys()) + list(proj_slides_map.keys()) + list(proj_quantities_map.keys()))))
    slides = [s for p in projects for s in proj_slides_map.get(p, [])]
    quantities = [q for p in projects for q in proj_quantities_map.get(p, [])]
    source_files = [f for p in projects for f in proj_files_map.get(p, [])]
    bundle = {
        "selection_sig": "",
        "selection_hash": "legacy",
        "filters": {},
        "is_empty": (len(slides) == 0 and len(quantities) == 0 and len(source_files) == 0),
        "projects": projects,
        "slides": slides,
        "quantities": quantities,
        "source_files": source_files,
        "proj_slides_map": dict(proj_slides_map),
        "proj_quantities_map": dict(proj_quantities_map),
        "proj_files_map": dict(proj_files_map),
    }
    zip_bytes, _ = build_evidence_zip(bundle, comparison_md=summary_md_text)
    return zip_bytes or b""


st.markdown("""
<div class="modern-header">
    <div>
        <span class="modern-badge">BIM FACTORY INTERNAL SYSTEM</span>
        <h1 class="modern-title">비아이엠팩토리 사내 통합 자료 기반 AI 업무 지원 시스템</h1>
        <div class="modern-subtitle">프로젝트 산출물 아카이브 · 사내 표준 지식 AI 검색 · Revit 세팅 자동화</div>
    </div>
</div>
""", unsafe_allow_html=True)

@st.dialog("00_storage 분류안 검토", width="large")
def storage_sort_dialog():
    import pandas as pd

    rows = st.session_state.get("storage_plan_rows") or []
    plan_path = st.session_state.get("storage_plan_path", "")
    if not rows:
        st.info("00_storage 에 정리할 파일이 없습니다.")
        return
    counts, new_dirs = storage_sorter.summarize(rows)
    st.caption("아직 아무 파일도 옮기지 않았습니다. 분류안 파일: {0}".format(plan_path))
    st.markdown(" · ".join("{0} {1}건".format(k.replace("Manual_Folder/", ""), v) for k, v in sorted(counts.items())))
    if new_dirs:
        st.warning("새로 만들 폴더: " + ", ".join(new_dirs) + " (해당 행을 체크하면 승인으로 보고 만듭니다)")
    review_cnt = sum(1 for r in rows if r["판단"] == storage_sorter.ACTION_REVIEW)
    if review_cnt:
        st.warning("확인필요 {0}건은 체크가 꺼져 있습니다. 대상폴더를 고치고 체크하면 함께 옮깁니다.".format(review_cnt))

    df = pd.DataFrame([{
        "실행": r["실행"].upper() == "Y",
        "판단": r["판단"],
        "원본": r["원본"],
        "대상폴더": r["대상폴더"] if r["판단"] != storage_sorter.ACTION_DUP else "",
        "동일본": r["동일본"],
        "근거": r["근거"],
        "MB": r["크기MB"],
    } for r in rows])
    edited = st.data_editor(
        df,
        hide_index=True,
        use_container_width=True,
        height=420,
        disabled=["판단", "원본", "동일본", "근거", "MB"],
        column_config={"실행": st.column_config.CheckboxColumn("실행", width="small")},
        key="storage_plan_editor",
    )
    approved = int(edited["실행"].sum())
    if st.button("승인: 체크한 {0}건 이동·중복 삭제 후 BF 파일 분석 & 동기화".format(approved),
                 type="primary", use_container_width=True, disabled=approved == 0):
        for r, (_, e) in zip(rows, edited.iterrows()):
            r["실행"] = "Y" if bool(e["실행"]) else "N"
            if r["판단"] != storage_sorter.ACTION_DUP:
                r["대상폴더"] = str(e["대상폴더"] or "").strip()
                r["새폴더"] = r["대상폴더"] if r["대상폴더"] and not os.path.isdir(
                    os.path.join(SERVER_STORAGE_PATH, storage_sorter.ARCHIVE_DIR_NAME, *r["대상폴더"].split("/"))) else ""
        if plan_path:
            storage_sorter.save_plan_xlsx(rows, plan_path)
        with st.spinner("파일 이동 중..."):
            res = storage_sorter.apply_plan(rows, SERVER_STORAGE_PATH)
        st.success("이동 {0}건 / 중복 삭제 {1}건 / 건너뜀 {2}건. 기록: {3}".format(
            res["moved"], res["deleted"], len(res["skipped"]), res["log_path"]))
        for num, src, why in res["skipped"]:
            st.caption("건너뜀 #{0} {1}: {2}".format(num, src, why))
        if res["moved"] or res["deleted"]:
            with st.spinner("BF 파일 분석 & 동기화 중..."):
                items, slides, _ = scan_hybrid_server_and_update(sync_sheets=True, ingest_new_docs=True)
                get_cached_sheet_records(force_refresh=True)
            st.success("동기화 완료: 산출물 {0}건 / 장표 {1}장".format(len(items), len(slides)))
        st.session_state.pop("storage_plan_rows", None)


with st.sidebar:
    st.markdown("#### 사내 서버 동기화 제어")
    st.caption("연결 경로:\n{0}".format(SERVER_STORAGE_PATH))

    if st.button("BF 파일 분석 & 동기화", use_container_width=True, type="primary"):
        with st.spinner("99_bf_archive 전체 페이지 분석, 01_프로젝트_산출물 배포, Vector DB 및 관리대장 갱신 중..."):
            items, slides, _ = scan_hybrid_server_and_update(sync_sheets=True, ingest_new_docs=True)
            get_cached_sheet_records(force_refresh=True)
        st.success("동기화 완료: 산출물 {0}건 / 장표 {1}장".format(len(items), len(slides)))

    if st.button("00_storage 정리 (분류안 → 승인 → 이동·동기화)", use_container_width=True):
        try:
            with st.spinner("00_storage 분석 중 (파일은 옮기지 않습니다)..."):
                plan_rows = storage_sorter.build_plan(SERVER_STORAGE_PATH)
                plan_xlsx, _ = storage_sorter.write_plan(plan_rows, SERVER_STORAGE_PATH) if plan_rows else ("", "")
            st.session_state["storage_plan_rows"] = plan_rows
            st.session_state["storage_plan_path"] = plan_xlsx
            storage_sort_dialog()
        except Exception as e:
            st.error("00_storage 분류안을 만들지 못했습니다: {0}".format(e))

    if st.button("사내 서버 폴더 열기", use_container_width=True):
        try:
            os.startfile(SERVER_STORAGE_PATH)
        except Exception:
            pass

    if os.path.exists(EXCEL_LEDGER_PATH):
        try:
            with open(EXCEL_LEDGER_PATH, "rb") as f_xl:
                st.download_button(
                    "통합관리대장(.xlsx) 다운로드",
                    data=f_xl.read(),
                    file_name="BF_파일및벡터DB_관리대장.xlsx",
                    use_container_width=True
                )
        except Exception:
            pass

tab_archive, tab_qa, tab_revit = st.tabs([
    TAB1_TITLE,
    TAB2_TITLE,
    TAB3_TITLE
])

# ==============================================================================
# 1. 산출물 아카이브
# ==============================================================================
with tab_archive:
    all_slides = load_showcase_slides()
    all_items = load_showcase_catalog()
    all_quantities = load_showcase_quantities()

    available_projects = sorted(
        list(
            {
                r.get("project_name")
                for r in (all_slides + all_quantities)
                if r.get("project_name")
            }
            | {
                it.get("project_name")
                for it in all_items
                if it.get("project_name") and (it.get("slide_count", 0) > 0 or it.get("quantity_row_count", 0) > 0)
            }
        )
    )

    with st.container(border=True):
        st.markdown("##### STEP 1. 영업·실무 맞춤형 산출물 조건 선택")
        st.caption("현장·용도·공법·공종·업무를 선택하면 대외 제시 가능한 자사 근거(장표·수량 행)만 집계되며, PDF·비교 리포트·ZIP이 동일한 선택 범위를 따릅니다.")
        sel_projects = st.multiselect(
            "① 현장(프로젝트) 선택",
            available_projects,
            key="arch_sel_projects",
            placeholder="전체 수행 현장 (특정 현장 A/B 단독 또는 복수 선택 가능)",
        )
        fc1, fc2, fc3, fc4 = st.columns(4)
        with fc1:
            sel_usages = st.multiselect("② 용도 선택", list(TAXONOMY_USAGE.keys()), key="arch_sel_usages", placeholder="전체 용도 (데이터센터, 공동주택 등)")
        with fc2:
            sel_methods = st.multiselect("③ 공법 선택", list(TAXONOMY_METHOD.keys()), key="arch_sel_methods", placeholder="전체 공법 (탑다운, 순타, PC 등)")
        with fc3:
            sel_discs = st.multiselect("④ 공종 선택", list(TAXONOMY_DISCIPLINE.keys()), key="arch_sel_discs", placeholder="전체 공종 (RC, 철골, 단열 등)")
        with fc4:
            sel_tasks = st.multiselect("⑤ 업무 선택", list(TAXONOMY_TASK.keys()), key="arch_sel_tasks", placeholder="전체 업무 (설계검토, 수량 등)")

    bundle = select_evidence_bundle(
        catalog_items=all_items,
        slides=all_slides,
        quantities=all_quantities,
        sel_projects=sel_projects,
        sel_usages=sel_usages,
        sel_methods=sel_methods,
        sel_discs=sel_discs,
        sel_tasks=sel_tasks,
    )

    # 현장·필터 전환 또는 빈 결과 시 이전 비교 리포트·세션 상태 즉시 무효화
    session_ctrl = ArchiveSessionController(st.session_state)
    session_ctrl.sync_selection(bundle)
    active_comparison_md = session_ctrl.get_active_comparison_report(bundle)

    matched_slides = bundle["slides"]
    matched_quantities = bundle["quantities"]
    matched_files = bundle["source_files"]
    all_matched_projects = bundle["projects"]
    sel_hash = bundle["selection_hash"]

    active_filter_tags = sel_projects + sel_usages + sel_methods + sel_discs + sel_tasks
    filter_desc_str = " · ".join(active_filter_tags) if active_filter_tags else "전체 사내 프로젝트 산출물 기준"

    st.markdown(
        """
        <div class="result-dashboard-card">
            <div>
                <div class="result-dashboard-title">조회된 사내 산출물 현황</div>
                <div class="result-dashboard-sub">적용된 필터 조건: {0}</div>
            </div>
            <div class="kpi-group">
                <div class="kpi-box">
                    <div class="kpi-label">수행 프로젝트</div>
                    <div class="kpi-value">{1}개</div>
                </div>
                <div class="kpi-box">
                    <div class="kpi-label">채택 장표</div>
                    <div class="kpi-value">{2}장</div>
                </div>
                <div class="kpi-box">
                    <div class="kpi-label">채택 수량 행</div>
                    <div class="kpi-value">{3}행</div>
                </div>
                <div class="kpi-box">
                    <div class="kpi-label">원본 산출물 파일</div>
                    <div class="kpi-value">{4}건</div>
                </div>
            </div>
        </div>
        """.format(filter_desc_str, len(all_matched_projects), len(matched_slides), len(matched_quantities), len(matched_files)),
        unsafe_allow_html=True
    )

    card_col1, card_col2, card_col3 = st.columns(3)

    with card_col1:
        with st.container(border=True):
            st.markdown("<div class='action-card-title'>1. 발췌 장표 PDF 브리핑북</div>", unsafe_allow_html=True)
            st.markdown(
                "<div class='action-card-desc'>선택 조건에 부합하는 채택 PDF 장표만 원본 경로와 페이지 기준으로 추출·병합한 영업용 단일 PDF입니다.</div>",
                unsafe_allow_html=True
            )
            merged_pdf_data, pdf_manifest = build_evidence_pdf(bundle)
            if merged_pdf_data and not bundle["is_empty"]:
                st.download_button(
                    label="발췌 장표 PDF 다운로드 ({0}장)".format(len(pdf_manifest)),
                    data=merged_pdf_data,
                    file_name="비아이엠팩토리_산출물_발췌장표_{0}.pdf".format(sel_hash),
                    mime="application/pdf",
                    key="dl_pdf_{0}".format(sel_hash),
                    use_container_width=True,
                    type="primary"
                )
            else:
                st.button("추출 가능한 PDF 장표 없음", key="no_pdf_{0}".format(sel_hash), disabled=True, use_container_width=True)

    with card_col2:
        with st.container(border=True):
            st.markdown("<div class='action-card-title'>2. 프로젝트별 통합 패키지 (ZIP)</div>", unsafe_allow_html=True)
            st.markdown(
                "<div class='action-card-desc'>현재 선택된 채택 근거의 원본 파일, 발췌 장표, 수량표, 비교 리포트를 현장별 폴더로 묶어 다운로드합니다.</div>",
                unsafe_allow_html=True
            )
            if not bundle["is_empty"]:
                zip_pkg_data, _ = build_evidence_zip(bundle, comparison_md=active_comparison_md)
                st.download_button(
                    label="프로젝트별 통합 ZIP 다운로드 ({0}건)".format(len(matched_files)),
                    data=zip_pkg_data,
                    file_name="비아이엠팩토리_산출물_통합패키지_{0}.zip".format(sel_hash),
                    mime="application/zip",
                    key="dl_zip_{0}".format(sel_hash),
                    use_container_width=True,
                    type="primary"
                )
            else:
                st.button("다운로드할 산출물 없음", key="no_zip_{0}".format(sel_hash), disabled=True, use_container_width=True)

    with card_col3:
        with st.container(border=True):
            st.markdown("<div class='action-card-title'>3. 프로젝트 근거 비교·분석 리포트</div>", unsafe_allow_html=True)
            st.markdown(
                "<div class='action-card-desc'>현재 선택된 현장·필터의 채택 장표와 수량 행만 인용하여 원본 위치(페이지·시트·셀)까지 추적 가능한 비교 리포트를 생성합니다.</div>",
                unsafe_allow_html=True
            )
            if st.button("AI 프로젝트 통합 비교·분석 결과보기", key="btn_generate_comparison", use_container_width=True, type="primary"):
                if bundle["is_empty"]:
                    session_ctrl.clear_comparison()
                    st.warning("선택 조건에 해당하는 대외 제시 가능 자사 산출물 근거가 없습니다.")
                else:
                    report_md = build_evidence_comparison_report(bundle)
                    session_ctrl.set_comparison_report(bundle, report_md)
                    st.rerun()

    if active_comparison_md and not bundle["is_empty"]:
        with st.container(border=True):
            r_head1, r_head2 = st.columns([3.0, 1.0])
            with r_head1:
                st.markdown("#### 프로젝트 산출물 근거 비교·분석 리포트")
            with r_head2:
                st.download_button(
                    label="비교·분석 리포트(.md) 다운로드",
                    data=active_comparison_md.encode("utf-8-sig"),
                    file_name="비아이엠팩토리_산출물_근거비교리포트_{0}.md".format(sel_hash),
                    mime="text/markdown",
                    key="dl_comp_md_{0}".format(sel_hash),
                    use_container_width=True
                )
            st.markdown("---")
            st.markdown(active_comparison_md)

    if bundle["is_empty"]:
        st.info("현재 선택한 현장·필터 조건에 해당하는 대외 제시 가능 자사 근거가 없습니다.")
    else:
        if matched_slides:
            with st.expander("채택 장표 원본 추적 목록 ({0}장)".format(len(matched_slides)), expanded=False):
                slide_rows = []
                for s in matched_slides:
                    slide_rows.append({
                        "근거ID": s.get("evidence_id", ""),
                        "현장": s.get("project_name", ""),
                        "동": s.get("building", UNSPECIFIED_LABEL),
                        "층": s.get("floor", UNSPECIFIED_LABEL),
                        "세대타입": s.get("unit_type", UNSPECIFIED_LABEL),
                        "업무": ", ".join(s.get("tasks") or []),
                        "공종": ", ".join(s.get("disciplines") or []),
                        "원본문서": s.get("parent_file", ""),
                        "개정정보": s.get("document_revision", UNSPECIFIED_LABEL),
                        "원본위치": s.get("source_location") or "p.{0}".format(s.get("page_num", 1)),
                        "장표 제목": s.get("slide_title", ""),
                    })
                st.dataframe(slide_rows, use_container_width=True, hide_index=True)

        if matched_quantities:
            with st.expander("채택 수량 행 원본 추적 목록 ({0}행)".format(len(matched_quantities)), expanded=False):
                qty_rows = []
                for q in matched_quantities:
                    qty_rows.append({
                        "근거ID": q.get("evidence_id", ""),
                        "현장": q.get("project_name", ""),
                        "동": q.get("building", UNSPECIFIED_LABEL),
                        "층": q.get("floor", UNSPECIFIED_LABEL),
                        "세대타입": q.get("unit_type", UNSPECIFIED_LABEL),
                        "업무": ", ".join(q.get("tasks") or []),
                        "공종": ", ".join(q.get("disciplines") or []),
                        "원본문서": q.get("parent_file", ""),
                        "개정정보": q.get("document_revision", UNSPECIFIED_LABEL),
                        "시트·셀범위": q.get("source_location", ""),
                        "값셀": q.get("value_cell", ""),
                        "부위/품명": q.get("item_name", ""),
                        "규격": q.get("spec", UNSPECIFIED_LABEL),
                        "기준수량": q.get("baseline_value", ""),
                        "BIM수량": q.get("quantity_value", ""),
                        "단위": q.get("unit", UNSPECIFIED_LABEL),
                    })
                st.dataframe(qty_rows, use_container_width=True, hide_index=True)

        if matched_files:
            with st.expander("조회된 산출물 원본 파일 목록 ({0}개 프로젝트 · 총 {1}건)".format(len(all_matched_projects), len(matched_files)), expanded=False):
                summary_table = []
                for it in matched_files:
                    summary_table.append({
                        "프로젝트명": it.get("project_name", ""),
                        "파일명": it.get("file_name", ""),
                        "보관 상대경로": it.get("rel_path", ""),
                        "개정정보": it.get("document_revision", UNSPECIFIED_LABEL),
                        "용도": it.get("usage", ""),
                        "공종": it.get("discipline", ""),
                        "업무": it.get("task_type", ""),
                        "채택근거수": it.get("adopted_evidence_count", 0),
                    })
                st.dataframe(summary_table, use_container_width=True, hide_index=True)

# ==============================================================================
# 2. AI 지식 어시스턴트
# ==============================================================================
with tab_qa:
    with st.container(border=True):
        st.markdown("#### 사내 표준 지침 및 프로젝트 사례 AI 검색")
        st.caption("발주처 지침서(조달청·LH 등)를 포함한 전체 표준 문서와 과거 검토보고서를 통합 검색하고 관련 원본 파일을 즉시 다운로드합니다.")

        qa_c1, qa_c2, qa_c3, qa_c4 = st.columns(4)
        with qa_c1:
            q_usages = st.multiselect("① 용도", list(TAXONOMY_USAGE.keys()), key="qu", placeholder="전체 용도")
        with qa_c2:
            q_methods = st.multiselect("② 공법", list(TAXONOMY_METHOD.keys()), key="qm", placeholder="전체 공법")
        with qa_c3:
            q_discs = st.multiselect("③ 공종", list(TAXONOMY_DISCIPLINE.keys()), key="qd", placeholder="전체 공종")
        with qa_c4:
            q_tasks = st.multiselect("④ 업무", list(TAXONOMY_TASK.keys()), key="qt", placeholder="전체 업무")

        q_col_input, q_col_doc = st.columns([2.2, 1.2])
        with q_col_input:
            extra_query = st.text_input(
                "질문 또는 요청사항 입력",
                placeholder="예: 데이터센터 프로젝트들의 주요 간섭 검토 항목과 단열재 수량 산출 기준 알려줘"
            )
        with q_col_doc:
            manuals_all = get_indexed_manual_list()
            sel_mans_qa = st.multiselect("특정 문서만 지정 검색 (선택사항)", manuals_all, placeholder="비워두면 전체 자동 검색")

        if st.button("AI 실무 가이드 및 관련 자료 결과보기", type="primary", use_container_width=True):
            tag_parts = []
            if q_usages:
                tag_parts.append("용도({0})".format(", ".join(q_usages)))
            if q_methods:
                tag_parts.append("공법({0})".format(", ".join(q_methods)))
            if q_discs:
                tag_parts.append("공종({0})".format(", ".join(q_discs)))
            if q_tasks:
                tag_parts.append("업무({0})".format(", ".join(q_tasks)))

            synthesized_query = "{0} 관련 사내 기준, 주요 검토 사례 및 활용 가능한 산출물 파일을 정리해줘. {1}".format(
                " / ".join(tag_parts) if tag_parts else "전체 표준",
                extra_query.strip()
            ).strip()

            with st.spinner("사내 지식베이스를 고속 분석하고 있습니다..."):
                ans, m_ctx, f_ctx = get_ai_response(
                    synthesized_query,
                    return_context=True,
                    target_manuals=sel_mans_qa if sel_mans_qa else None,
                    channel="웹포털(AI지식검색)"
                )
            st.session_state["last_qa_answer"] = ans
            st.session_state["last_qa_ctx"] = (m_ctx, f_ctx)
            st.session_state["last_qa_files"] = find_referenced_server_files("{0}\n{1}".format(ans, m_ctx), max_files=6)

    if st.session_state.get("last_qa_answer"):
        with st.container(border=True):
            st.markdown(st.session_state["last_qa_answer"])

            ref_files = st.session_state.get("last_qa_files", [])
            if ref_files:
                st.markdown("---")
                st.markdown("##### 참조된 사내 서버 원본 자료 즉시 다운로드")
                dl_cols = st.columns(min(3, len(ref_files)))
                for idx, (r_fname, r_fpath) in enumerate(ref_files):
                    with dl_cols[idx % len(dl_cols)]:
                        try:
                            with open(r_fpath, "rb") as rf:
                                st.download_button(
                                    label="다운로드: {0}".format(r_fname[:28]),
                                    data=rf.read(),
                                    file_name=r_fname,
                                    key="qa_ref_dl_{0}_{1}".format(idx, r_fname),
                                    use_container_width=True
                                )
                        except Exception:
                            pass

            with st.expander("참조된 사내 문서 원문 조각 확인"):
                m_c, f_c = st.session_state.get("last_qa_ctx", ("", ""))
                st.text(m_c)
                st.text(f_c)

# ==============================================================================
# 3. Revit 자동 세팅
# ==============================================================================
with tab_revit:
    r_col1, r_col2 = st.columns(2)
    with r_col1:
        with st.container(border=True):
            st.markdown("#### 공유 매개변수(.txt) 자동 생성기")
            st.caption("사내 및 발주처(조달청·LH 등) 기준에 맞춘 UTF-16 표준 공유 매개변수 파일을 즉시 생성합니다.")
            param_req = st.text_area(
                "추가할 매개변수 조건 입력",
                placeholder="예: 조달청 기준 구조 및 마감 물량 산출용 필수 공유 매개변수 세트 생성",
                height=110
            )
            if st.button("공유 매개변수 파일(.txt) 생성", type="primary", use_container_width=True):
                if param_req.strip():
                    with st.spinner("Revit 공유 매개변수 규격 파일 생성 중..."):
                        txt_out, p_list = generate_revit_shared_param_file(param_req.strip())
                    st.success("총 {0}개 매개변수 세트 생성 완료".format(len(p_list)))
                    st.download_button(
                        "BF_Custom_SharedParams.txt 다운로드",
                        data=txt_out.encode("utf-16"),
                        file_name="BF_Custom_SharedParams.txt",
                        use_container_width=True
                    )
    with r_col2:
        with st.container(border=True):
            st.markdown("#### Revit 초기 세팅 코드(.py) 생성기")
            st.caption("프로젝트 층고·그리드·뷰 세팅 요구사항을 입력하면 즉시 실행 가능한 Revit API 파이썬 코드를 생성합니다.")
            script_req = st.text_area(
                "레벨 및 그리드 세팅 조건 입력",
                placeholder="예: 지하 2층(층고 4500mm) ~ 지상 5층(층고 4200mm) 레벨 및 8000mm 간격 그리드 자동 생성",
                height=110
            )
            if st.button("Revit 자동 세팅 코드(.py) 생성", type="primary", use_container_width=True):
                if script_req.strip():
                    with st.spinner("Revit API 트랜잭션 스크립트 작성 중..."):
                        desc_out, py_out, _ = generate_revit_setup_script(script_req.strip())
                    st.download_button(
                        "Revit_Auto_Setup.py 다운로드",
                        data=py_out.encode("utf-8-sig"),
                        file_name="Revit_Auto_Setup.py",
                        use_container_width=True
                    )
                    with st.expander("생성된 세팅 요약 및 파이썬 코드 보기", expanded=True):
                        st.markdown(desc_out)
