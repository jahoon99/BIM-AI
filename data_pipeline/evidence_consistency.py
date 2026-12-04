"""
1순위(현장과 근거 일치) 핵심 도메인 엔진.

책임 범위:
1. 대외 제시 가능 자사 산출물 판별 및 발주처 지침·표준양식·빈 표지·목차·끝표지 배제
2. 용도(공동주택 등) 오분류 방지 및 동명 파일이 있는 서로 다른 현장 구분
3. PDF/PPTX 장표와 Excel 수량 행의 원본 추적 메타데이터 추출
   (현장, 동·층·세대 타입, 업무, 공종, 원본 문서·개정정보, PDF 페이지 또는 시트·셀 범위·값·단위, 미기재 표기)
4. 단일 선택 근거 번들(EvidenceBundle)로부터 발췌 PDF · 비교 리포트 · 통합 ZIP 일관 생성
5. 현장·필터 전환 시 세션 상태 무효화(ArchiveSessionController)
6. 생성된 산출물 및 원본 대조 감사 유틸리티
"""

import csv
import hashlib
import io
import json
import os
import re
import zipfile
from collections import defaultdict

UNSPECIFIED_LABEL = "미기재"

SALES_OUTPUT_FOLDERS = {
    "04_bim검토보고서",
    "05_bim검토리스트",
    "06_bim수량산출서",
    "07_bim견적서",
    "08_bim기술제안및공정시뮬레이션",
}

GUIDELINE_STANDARD_FOLDERS = {
    "01_대외bim지침서",
    "02_bf_표준및세팅",
    "03_뷰어_협업가이드",
    "09_자재마감및스펙북",
}

NON_SALES_EXTS = {
    ".rte", ".rfa", ".txt", ".adsklib", ".rvt", ".nwc", ".nwd", ".dwg",
    ".db", ".ini", ".tmp", ".temp", ".lnk", ".log", ".bak", ".pyc", ".json", ".md",
}

ADMIN_OR_LIBRARY_KEYWORDS = (
    "파일관리대장", "관리대장", "bf_파일및벡터db_관리대장", "vectordb_현황",
    "프로젝트 패밀리", "프로젝트 템플릿", "재료 라이브러리",
    "표준공사코드", "공간분류코드", "세부공종분류코드",
)

GUIDELINE_OR_TEMPLATE_KEYWORDS = (
    "적용지침", "실무요령", "지침서", "지침", "가이드북", "가이드라인", "가이드",
    "guide", "매뉴얼", "manual", "요령", "업무수행계획", "수행계획", "bep",
    "스펙북", "기준서", "사전 검토 사항", "사전검토사항",
    "표준양식", "표준 양식", "체크리스트 양식", "양식",
)

# 프로젝트 대표 용도를 결정할 때 사용하는 강한 용도 신호 (단순 실내 공간명 오분류 차단)
PRIMARY_USAGE_KEYWORDS = {
    "데이터센터": [
        "데이터센터", "idc", "서버실", "전산동", "부평 데이터센터",
        "구로 데이터센터", "원창동데이터센터", "코로케이션",
    ],
    "공동주택": [
        "공동주택", "아파트", "주택재개발", "공공주택", "주택건설",
        "단위세대", "세대평면", "주동", "레이크시티", "갈매역세권",
        "수택지구", "수택e구역", "59a", "59b", "74a", "84a", "84b", "84c", "144a",
    ],
    "업무시설": [
        "업무시설", "사옥", "오피스", "키움", "파이낸스스퀘어",
        "kfsq", "무교다동", "무교", "본사", "임대오피스", "도시정비형",
    ],
    "공장": [
        "공장", "플랜트", "생산동", "제조", "클린룸", "반도체",
        "배터리", "산업시설", "바이오사이언스", "r&pd",
    ],
    "창고시설": [
        "창고", "물류센터", "냉동창고", "상온창고", "비축창고",
        "활성탄", "공동어시장", "어시장",
    ],
}

GENERIC_PROJECT_STOP_TOKENS = {
    "00", "01", "02", "03", "04", "05", "06", "07", "08", "09", "99",
    "bf", "archive", "bim", "file", "folder", "manual", "manual_folder",
    "bim_file_folder", "99_bf_archive", "비아이엠팩토리", "bimfactory",
    "01_대외bim지침서", "02_bf_표준및세팅", "03_뷰어_협업가이드",
    "04_bim검토보고서", "05_bim검토리스트", "06_bim수량산출서",
    "07_bim견적서", "08_bim기술제안및공정시뮬레이션", "09_자재마감및스펙북",
    "공동주택", "아파트", "단위세대", "설계검토", "설계검토보고서", "검토보고서",
    "검토보고", "결과보고서", "수량산출서", "수량비교표", "비교표", "산출서",
    "견적서", "내역서", "지침서", "체크리스트", "검토리스트", "보고서",
    "건축", "구조", "토목", "기계", "전기", "설비", "골조", "수장공사",
    "표준", "양식", "표준양식", "빈표지전용", "확장형", "기본", "시트뷰",
    "sm", "skep", "acc", "rev00", "rev01", "rev02", "최종", "통합",
}

DISCIPLINE_RULES = {
    "RC": ["rc", "철근콘크리트", "콘크리트", "철근", "거푸집", "골조", "슬래브", "벽체", "기초", "옹벽", "헌치", "버림콘", "조적", "미장", "오프닝"],
    "철골": ["철골", "steel", "h형강", "철골보", "철골기둥", "데크플레이트", "접합부", "트러스", "브레이싱", "앙카"],
    "단열공사": ["단열", "단열재", "압출법", "비드법", "경질우레탄", "pf보드", "그라스울", "미네랄울", "열관류율", "결로", "결로방지재", "외단열", "내단열", "수장", "수장공사", "석고보드", "흡음재"],
    "방수공사": ["방수", "우레탄방수", "시트방수", "도막방수", "액체방수", "지붕방수", "외벽방수", "방근", "코킹", "실란트", "치켜올림"],
    "MEP(기계/전기/설비)": ["mep", "설비", "기계", "전기", "배관", "배수배관", "오배수", "덕트", "공조", "소방", "케이블트레이", "위생", "스프링클러", "제연", "슬리브"],
    "토목/가시설": ["토목", "가시설", "흙막이", "띠장", "버팀보", "어스앙카", "h-pile", "cip", "슬러리월", "부대토목", "굴착"],
}

TASK_RULES = {
    "설계검토": ["설계검토", "검토보고", "검토리스트", "체크리스트", "간섭", "clash", "도서상이", "치수 상이", "오류", "누락", "시공성", "모델링 현황", "부재 간섭", "이슈"],
    "수량": ["수량", "물량", "산출", "산출서", "비교표", "견적", "견적서", "내역", "일위대가", "qto", "boq", "할증", "집계표"],
    "공정시뮬레이션": ["공정", "시뮬레이션", "기술제안", "4d", "타임라이너", "timeliner", "공기", "공정표", "애니메이션", "영상"],
    "표준세팅/가이드": ["템플릿", "패밀리", "매개변수", "파라미터", "지침", "가이드", "스펙북", "자재마감", "수행계획", "bep"],
}

# 표지/목차/끝표지 제외 판별용 실질 기술 본문 신호
SUBSTANTIVE_EVIDENCE_CUES = (
    "간섭", "누락", "상이", "단차", "조치", "반영", "협의", "검토 항목", "검토 내용",
    "모델링 현황", "3d뷰", "전개도", "h-pile", "어스앙카", "부재 간섭",
    "결로방지재", "치켜올림", "배수배관", "오배수", "슬리브", "오프닝",
    "경질우레탄", "압출법", "비드법", "석고보드", "액체방수", "콘크리트",
    "식별코드", "이슈", "변경사항", "시공성", "수량 산출", "물량 산출",
)

NON_QUANTITY_SHEET_KEYWORDS = (
    "표지", "cover", "목차", "index", "산출 근거", "산출근거",
    "검토대상", "특이사항", "피벗", "pivot", "참고", "안내",
)


def normalize_path_key(path_str):
    if not path_str:
        return ""
    return os.path.normcase(os.path.abspath(str(path_str).strip()))


def make_stable_hash(text_val, length=10):
    return hashlib.sha1((text_val or "").encode("utf-8")).hexdigest()[:length]


def sanitize_filename_part(name, fallback="item"):
    cleaned = re.sub(r'[\\/:*?"<>|]+', "_", (name or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ._")
    return cleaned or fallback


def evaluate_file_sales_eligibility(rel_folder, file_name, body_text=""):
    """
    대외 제시 가능한 자사 수행 산출물 여부를 엄격히 판정한다.
    Returns: (is_sales_presentable: bool, asset_role: str, exclusion_reason: str)
    """
    f_low = (file_name or "").lower()
    folder_low = (rel_folder or "").replace("\\", "/").lower()
    ext_low = os.path.splitext(f_low)[1]

    if ext_low in NON_SALES_EXTS:
        return False, "지침/표준문서", "대외 제시 산출물 대상 확장자 아님({0})".format(ext_low or "없음")

    if any(ak in f_low for ak in ADMIN_OR_LIBRARY_KEYWORDS):
        return False, "지침/표준문서", "관리대장·패밀리·표준코드 파일"

    folder_parts = [p.strip() for p in folder_low.split("/") if p.strip()]
    for part in folder_parts:
        if part in GUIDELINE_STANDARD_FOLDERS:
            return False, "지침/표준문서", "기준/지침 폴더({0}) 소속".format(part)

    for g_folder in GUIDELINE_STANDARD_FOLDERS:
        if g_folder in folder_low:
            return False, "지침/표준문서", "기준/지침 폴더({0}) 소속".format(g_folder)

    in_output_folder = any(part in SALES_OUTPUT_FOLDERS for part in folder_parts) or any(
        o_folder in folder_low for o_folder in SALES_OUTPUT_FOLDERS
    )

    if any(gk in f_low for gk in GUIDELINE_OR_TEMPLATE_KEYWORDS):
        if not (in_output_folder and any(ok in f_low for ok in ("검토보고서", "결과보고서", "준공", "수량", "비교표", "견적", "기술제안"))):
            return False, "지침/표준문서", "파일명 지침·가이드·양식 키워드 포함"
        if any(tk in f_low for tk in ("표준양식", "표준 양식", "적용지침", "실무요령", "가이드북", "양식")):
            return False, "지침/표준문서", "파일명 표준양식·지침 키워드 포함"

    head_low = (body_text or "")[:1200].lower()
    if any(tk in head_low for tk in ("실제 현장 수행 근거가 아닙니다", "표준 양식입니다", "공동주택 bim 적용지침", "lh 공동주택 bim 실무요령")):
        return False, "지침/표준문서", "본문 발주처 지침 또는 표준 양식 문구 감지"

    if any(gk in head_low for gk in ("적용지침", "지침서", "가이드북", "업무수행계획서", "실무요령")):
        if not any(ok in f_low for ok in ("검토보고서", "결과보고서", "수량", "비교표")):
            return False, "지침/표준문서", "본문 지침·계획서 성격"

    if not in_output_folder and "bim_file_folder" in folder_low:
        return False, "실무모델/라이브러리", "BIM_File_Folder 실무 원본(영업 발췌 대상 아님)"

    return True, "사내아웃풋", ""


def extract_project_name_v2(rel_folder, file_name, body_text=""):
    """
    동명 파일이 서로 다른 현장 폴더에 존재하더라도 폴더명·본문 사업명/공사명에서
    현장명을 우선 판별한다.
    """
    header_text = (body_text or "")[:1500]
    combined = "{0} {1} {2}".format(rel_folder or "", file_name or "", header_text)
    low = combined.lower()

    # 1) 명시적 프로젝트 규칙 (폴더 + 파일명 + 본문 헤더)
    if "구로" in low and "데이터" in low:
        return "구로 데이터센터 프로젝트"
    if "부평" in low and "데이터" in low:
        return "부평 데이터센터 프로젝트"
    if "원창동" in low and "데이터" in low:
        return "원창동 데이터센터 프로젝트"
    if "수자원공사" in low or "활성탄" in low:
        return "한국수자원공사 활성탄 비축창고 프로젝트"
    if "구리" in low and ("수택" in low or "인창" in low):
        return "구리 수택지구 주택재개발 프로젝트"
    if ("갈매역세권" in low or "갈매" in low) and ("a-2bl" in low or "a2bl" in low):
        return "갈매역세권 A-2BL 공동주택 프로젝트"
    if ("갈매역세권" in low or "구리갈매" in low) and ("a-1bl" in low or "a1bl" in low):
        return "구리갈매역세권 A-1BL 공동주택 프로젝트"
    if "삼천동" in low or "레이크시티" in low:
        return "삼천동 공동주택(춘천 레이크시티 2차) 프로젝트"
    if any(k in low for k in ("키움", "파이낸스스퀘어", "kfsq")):
        return "키움 파이낸스스퀘어(사옥) 프로젝트"
    if "무교" in low or "다동" in low:
        return "무교다동 업무시설 프로젝트"
    if "바이오사이언스" in low or "r&pd" in low:
        return "SK바이오사이언스 R&PD 프로젝트"
    if "공동어시장" in low:
        return "부산공동어시장 현대화 프로젝트"

    # 2) 본문 헤더의 '공사명 :' / '사업명 :' 패턴
    m_proj = re.search(r"(?:공사명|사업명|현장명)\s*[:：]\s*([^\n\r|]{3,50})", header_text)
    if m_proj:
        raw_p = re.sub(r"\s*(?:신축공사|건설공사|정비사업|재건축|사업)$", "", m_proj.group(1).strip()).strip()
        if len(raw_p) >= 2 and raw_p.lower() not in GENERIC_PROJECT_STOP_TOKENS:
            return raw_p if raw_p.endswith("프로젝트") else "{0} 프로젝트".format(raw_p)

    # 3) 보관 폴더 하위 현장 폴더명 우선 (동명 보고서 구분 핵심!)
    parts = [p.strip() for p in re.split(r"[\\/]", rel_folder or "") if p.strip()]
    for p in reversed(parts):
        p_low = p.lower()
        if p_low in GUIDELINE_STANDARD_FOLDERS or p_low in SALES_OUTPUT_FOLDERS or p_low in GENERIC_PROJECT_STOP_TOKENS:
            continue
        clean_p = re.sub(r"^\d+[_\-\s]*", "", p).strip()
        clean_p_norm = clean_p.replace("_", " ").strip()
        if clean_p_norm and clean_p_norm.lower() not in GENERIC_PROJECT_STOP_TOKENS and len(clean_p_norm) >= 2:
            return clean_p_norm if clean_p_norm.endswith("프로젝트") else "{0} 프로젝트".format(clean_p_norm)

    # 4) 파일명 고유 토큰 (일반 분류어 제외)
    base = os.path.splitext(file_name or "")[0]
    base_clean = re.sub(r"^\[[^\]]+\]\s*", "", base)
    base_no_prefix = re.sub(r"^(20\d{2}|\d{6}|\d{4}|[aA]_|[sS]_|[cC]_|[mM]_)+[_\-\s]*", "", base_clean)
    tokens = [t.strip() for t in re.split(r"[_\-\s\[\]\(\)]", base_no_prefix) if len(t.strip()) >= 2]
    for tok in tokens:
        tok_low = tok.lower()
        if tok_low not in GENERIC_PROJECT_STOP_TOKENS and not re.match(r"^\d+$", tok_low):
            return "{0} 프로젝트".format(tok)

    return "사내 수행 프로젝트"


def resolve_primary_usages(rel_folder, file_name, header_text="", body_text="", fallback_taxonomy=None):
    """
    강한 용도 신호(폴더·파일명·문서 헤더/공사명)로 대표 용도를 먼저 확정한다.
    업무시설·데이터센터·창고·공장 문서가 본문 내 '현관/욕실/지하주차장/재건축' 단어 때문에
    공동주택으로 오분류되는 문제를 차단한다.
    """
    primary_ctx = "{0} {1} {2}".format(rel_folder or "", file_name or "", (header_text or "")[:1500]).lower()
    scored = []
    for usage, kws in PRIMARY_USAGE_KEYWORDS.items():
        hits = sum(1 for k in kws if k in primary_ctx)
        if hits > 0:
            scored.append((hits, usage))

    if scored:
        scored.sort(key=lambda x: x[0], reverse=True)
        top_hits = scored[0][0]
        # 압도적인 단일 주용도가 있으면 소수 우연 일치 제거
        strong = [u for h, u in scored if h == top_hits or (h >= 2 and top_hits <= 2)]
        # 데이터센터·업무시설·창고시설·공장 문서에 우연히 공동주택 키워드가 1개 섞인 경우 방지
        if any(u in strong for u in ("데이터센터", "업무시설", "창고시설", "공장")) and "공동주택" in strong:
            apt_hits = next((h for h, u in scored if u == "공동주택"), 0)
            other_max = max((h for h, u in scored if u != "공동주택"), default=0)
            if other_max >= apt_hits:
                strong = [u for u in strong if u != "공동주택"]
        return strong

    # 1차 신호가 없을 때만 전체 본문 기반 보완 판별
    if fallback_taxonomy:
        body_ctx = "{0} {1} {2}".format(rel_folder or "", file_name or "", (body_text or "")[:30000]).lower()
        fb = []
        for label, kw_list in fallback_taxonomy.items():
            cnt = sum(1 for k in kw_list if k in body_ctx)
            if cnt > 0:
                fb.append((cnt, label))
        fb.sort(key=lambda x: x[0], reverse=True)
        if fb:
            return [fb[0][1]]
    return ["일반건축"]


def extract_revision_info(file_name="", doc_header_text="", page_text=""):
    """
    원본 파일명 또는 본문 헤더에 명시된 개정번호·작성일자를 추출한다.
    원본에 개정/작성일 정보가 없으면 '미기재'를 반환한다(파일 mtime 추정 금지).
    """
    search_sources = [page_text or "", doc_header_text or "", file_name or ""]
    rev_token = ""
    date_token = ""

    for src in search_sources:
        if not src:
            continue
        if not rev_token:
            # 파일명의 '_Rev00'처럼 밑줄 뒤에 붙은 개정번호도 인식한다('\b'는 '_' 뒤에서 성립하지 않음).
            m_rev = re.search(
                r"(?<![A-Za-z])(Rev\.?\s*\d+(?:\.\d+)?|Ver\.?\s*\d+(?:\.\d+)?)(?![0-9A-Za-z])",
                src,
                re.IGNORECASE,
            )
            if m_rev:
                rev_token = re.sub(r"\s+", "", m_rev.group(1))
                if rev_token.lower().startswith("rev") and "." not in rev_token:
                    rev_token = "Rev." + rev_token[3:]
                elif rev_token.lower().startswith("ver") and "." not in rev_token:
                    rev_token = "Ver." + rev_token[3:]
        if not date_token:
            m_date = re.search(r"(20\d{2})\s*[-./]\s*(\d{1,2})(?:\s*[-./]\s*(\d{1,2}))?", src)
            if m_date:
                y, mo, d = m_date.group(1), int(m_date.group(2)), m_date.group(3)
                if 1 <= mo <= 12:
                    if d and 1 <= int(d) <= 31:
                        date_token = "{0}-{1:02d}-{2:02d}".format(y, mo, int(d))
                    else:
                        date_token = "{0}.{1:02d}".format(y, mo)

    # 파일명 선두 YYMMDD 또는 YYMM (예: 260901_..., 2604_...)
    if not date_token and file_name:
        m_yymmdd = re.match(r"^(2\d)(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(?:[_\-\s]|$)", file_name)
        if m_yymmdd:
            date_token = "20{0}-{1}-{2}".format(m_yymmdd.group(1), m_yymmdd.group(2), m_yymmdd.group(3))
        else:
            m_yymm = re.match(r"^(2\d)(0[1-9]|1[0-2])(?:[_\-\s]|$)", file_name)
            if m_yymm:
                date_token = "20{0}.{1}".format(m_yymm.group(1), m_yymm.group(2))

    if rev_token and date_token:
        return "{0} ({1})".format(rev_token, date_token)
    if rev_token:
        return rev_token
    if date_token:
        return date_token
    return UNSPECIFIED_LABEL


def extract_location_metadata(text="", building_val=None, floor_val=None, unit_type_val=None):
    """
    원본 텍스트 또는 시트 셀에서 동·층·세대 타입을 추출한다.
    원본에 기재되지 않은 항목은 반드시 '미기재'로 반환한다.
    """
    txt = text or ""

    def _clean_cell(val):
        if val is None:
            return ""
        s = str(val).strip()
        if s in ("", "-", "None", "none", "N/A", "미상"):
            return ""
        return s

    building = _clean_cell(building_val)
    if not building:
        # 101동, 201동, 101~109동 등 실제 동 표기만 인식 (삼천동·갈매동 등 지명 제외)
        m_b = re.search(r"(?<![가-힣0-9])(\d{3,4}(?:\s*[~-]\s*\d{3,4})?동|[A-Z]동)(?![가-힣])", txt)
        if m_b:
            building = re.sub(r"\s+", "", m_b.group(1))
    if not building:
        building = UNSPECIFIED_LABEL

    floor = _clean_cell(floor_val)
    if not floor:
        floor_patterns = [
            r"기준층\s*\(\s*B?\d+F\s*[~-]\s*B?\d+F\s*\)",
            r"(?<![A-Za-z0-9])(B?\d{1,2}F\s*[~-]\s*B?\d{1,2}F)(?![A-Za-z0-9])",
            r"(?<![A-Za-z0-9])(B\d{1,2}F|\d{1,2}F|RF|PH\d*F)(?![A-Za-z0-9])",
            r"(지하\s*\d{1,2}\s*[~-]?\s*\d*\s*층|지상\s*\d{1,2}\s*[~-]?\s*\d*\s*층|옥탑\d*층|기준층)",
        ]
        for pat in floor_patterns:
            m_f = re.search(pat, txt, re.IGNORECASE)
            if m_f:
                floor = re.sub(r"\s+", "", m_f.group(0))
                break
    if not floor:
        floor = UNSPECIFIED_LABEL

    unit_type = _clean_cell(unit_type_val)
    if not unit_type:
        m_u = re.search(
            r"(?<![A-Za-z0-9])(\d{2,3}\s*(?:㎡|m²|m2)?\s*[A-E](?:\s*타입)?|\d{2,3}\s*타입)(?![A-Za-z0-9])",
            txt,
            re.IGNORECASE,
        )
        if m_u:
            raw_u = re.sub(r"\s+", "", m_u.group(1)).upper()
            raw_u = raw_u.replace("㎡", "").replace("M²", "").replace("M2", "").replace("타입", "")
            unit_type = raw_u if raw_u else UNSPECIFIED_LABEL
    if not unit_type:
        unit_type = UNSPECIFIED_LABEL

    return {
        "building": building,
        "floor": floor,
        "unit_type": unit_type,
    }


def _strip_cover_boilerplate_lines(lines):
    """
    표지/메타 전용 줄을 제거하고 실질 본문 줄만 남긴다.
    """
    kept = []
    boilerplate_line_patterns = [
        r"^#?\d+$",
        r"^-\s*\d+\s*-$",
        r"^20\d{2}\s*[-./]\s*\d{1,2}(?:\s*[-./]\s*\d{1,2})?\.?$",
        r"^(?:rev|ver)\.?\s*\d+(?:\.\d+)?(?:\s*\|\s*작성일.*)?$",
        r"^(?:bim\s*factory|비아이엠팩토리|sk에코플랜트|현대산업개발|현대엔지니어링|한국토지주택공사)$",
        r"^(?:사업명|공사명|프로젝트명|프로젝트번호|작성일자|작성일|작성자|발주처|시공사|notice)\s*[:：]?.*$",
        r"^.{0,45}(?:설계검토보고서|검토보고서|결과보고서|수량산출서|수량비교표|기술제안서|월간공정보고|업무수행계획서|표준\s*양식)$",
        r"^.{0,45}(?:주택재개발|재정비촉진지구|정비사업|신축공사|건설공사)$",
        r"^(?:-\s*)?(?:실시설계|기본설계|시공단계)(?:\s*-)?$",
    ]
    for ln in lines:
        s = re.sub(r"\s+", " ", ln).strip()
        if not s:
            continue
        s_low = s.lower()
        if any(re.match(pat, s_low, re.IGNORECASE) for pat in boilerplate_line_patterns):
            continue
        kept.append(s)
    return kept


def classify_slide_evidence(page_num, total_pages, page_text, file_name="", rel_folder=""):
    """
    개별 장표(PDF 페이지 / PPTX 슬라이드)가 대외 제시 가능한 실질 수행 근거인지 판별한다.
    문서 태그만 물려받은 빈 표지·목차·끝표지·표준 양식 안내는 반드시 배제한다.
    Returns: (is_evidence: bool, page_role: str, exclusion_reason: str)
    """
    clean_txt = (page_text or "").strip()
    if len(clean_txt) < 15:
        return False, "empty", "추출 텍스트 없음(빈 페이지 또는 이미지 전용)"

    low = clean_txt.lower()
    lines = [ln.strip() for ln in clean_txt.splitlines() if ln.strip()]
    head_lines_low = " ".join(lines[:3]).lower()

    # 1) 표준 양식 안내 문구 차단
    if any(k in low for k in ("실제 현장 수행 근거가 아닙니다", "표준 양식입니다", "작성을 위한 사내 표준 양식")):
        return False, "template", "표준 양식 안내 페이지"

    # 2) 끝표지 / 문의 페이지 차단
    has_closing = any(k in low for k in ("감사합니다", "thank you", "문의사항", "문의처", "contact us"))
    has_substantive_cue = any(cue in low for cue in SUBSTANTIVE_EVIDENCE_CUES)
    if has_closing and not has_substantive_cue and len(clean_txt) < 220:
        return False, "closing", "끝표지/문의 페이지"

    # 3) 목차(TOC) 페이지 차단
    is_toc_heading = any(
        k in head_lines_low
        for k in ("table of contents", "contents", "목차", "목 차", "index")
    )
    if is_toc_heading:
        # 목차 줄에 점선(....)이나 p 표기가 많거나, 구체적 조치/수치/도면이 없으면 목차로 배제
        has_concrete_action = any(k in low for k in ("조치 방안", "반영 완료", "전개도", "h-pile", "식별코드", "m²", "m³"))
        if not has_concrete_action:
            return False, "toc", "목차(TOC) 페이지"

    # 4) 표지 / 간지 차단 (문서 태그만 물려받은 빈 표지 방지)
    substantive_lines = _strip_cover_boilerplate_lines(lines)
    substantive_joined = " ".join(substantive_lines)

    if len(substantive_joined) < 20 and not has_substantive_cue:
        return False, "cover", "표지/간지(문서 메타·제목만 포함, 수행 근거 본문 없음)"

    if page_num == 1 and not has_substantive_cue and len(substantive_joined) < 40 and len(lines) <= 8:
        return False, "cover", "1페이지 표지(수행 근거 본문 없음)"

    return True, "evidence", ""


def classify_page_disciplines_and_tasks(page_text, file_name="", rel_folder="", default_tasks=None, doc_discs=None):
    """
    페이지 자체 본문 기준으로 공종과 업무를 판별한다.
    문서 전체 태그를 무분별하게 물려주지 않도록 본문 신호를 우선한다.
    """
    f_low = (file_name or "").lower()
    t_low = (page_text or "").lower()

    # 전용 토목 보고서(_토목)는 공종을 토목/가시설로 엄격히 고정
    if "_토목" in f_low or "토목보고서" in f_low:
        disciplines = ["토목/가시설"]
    else:
        d_scored = []
        for label, kws in DISCIPLINE_RULES.items():
            hits = sum(1 for k in kws if k in t_low)
            if hits > 0:
                d_scored.append((hits, label))
        d_scored.sort(key=lambda x: x[0], reverse=True)
        disciplines = [m[1] for m in d_scored] if d_scored else list(doc_discs or ["RC"])

    # 업무는 페이지 본문 기준 우선, 명시된 '업무: ...' 라벨이 있으면 정확히 존중
    m_explicit_task = re.search(r"업무\s*[:：]\s*([^\n|]+)", page_text or "")
    if m_explicit_task:
        et_low = m_explicit_task.group(1).lower()
        explicit_tasks = [lbl for lbl, kws in TASK_RULES.items() if lbl.lower() in et_low or any(k in et_low for k in kws)]
        if explicit_tasks:
            return disciplines, explicit_tasks

    t_scored = []
    for label, kws in TASK_RULES.items():
        if label == "표준세팅/가이드":
            continue
        hits = sum(1 for k in kws if k in t_low)
        if hits > 0:
            t_scored.append((hits, label))
    t_scored.sort(key=lambda x: x[0], reverse=True)
    if t_scored:
        # 폴더가 검토보고서(04)인데 본문에 '수량' 단어가 단발성으로 섞이지 않은 이상 본문 최상위 업무 채택
        tasks = [m[1] for m in t_scored]
    else:
        tasks = list(default_tasks or ["설계검토"])

    return disciplines, tasks


def _col_idx_to_letter(col_idx):
    letters = ""
    n = int(col_idx)
    while n > 0:
        n, rem = divmod(n - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


def _parse_numeric_value(val):
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip().replace(",", "")
    if not s or s.startswith("#") or s in ("-", "N/A"):
        return None
    try:
        return float(s)
    except Exception:
        return None


def _extract_unit_from_header(header_text):
    if not header_text:
        return ""
    m = re.search(r"\((m²|m³|m2|m3|ton|kg|ea|개소|개|본|m|식)\)", str(header_text), re.IGNORECASE)
    if m:
        return m.group(1)
    return ""


def _infer_row_disciplines(row_text, default_discs):
    low = (row_text or "").lower()
    scored = []
    for label, kws in DISCIPLINE_RULES.items():
        hits = sum(1 for k in kws if k in low)
        if hits > 0:
            scored.append((hits, label))
    scored.sort(key=lambda x: x[0], reverse=True)
    if scored:
        return [m[1] for m in scored]
    return list(default_discs or ["RC"])


def extract_quantity_rows_from_excel(
    file_path,
    rel_folder="",
    project_name="",
    usages=None,
    methods=None,
    default_disciplines=None,
    is_sales_presentable=True,
    rel_path="",
):
    """
    Excel 수량산출서/비교표에서 행 단위 수량 근거를 추출한다.
    모든 수량 행은 원본 시트명, 정확한 셀 범위(예: A4:K4), 값 셀 주소(예: I4),
    수치 값, 단위, 동·층·세대 타입, 개정정보를 포함한다.
    """
    if not is_sales_presentable:
        return []

    import openpyxl

    fname = os.path.basename(file_path)
    rel_key = rel_path or os.path.join(rel_folder, fname)
    wb = openpyxl.load_workbook(file_path, data_only=True)
    quantity_rows = []

    # 전체 워크북 첫 시트 상단 헤더에서 공통 개정정보 보조 추출
    wb_header_chunks = []
    for sn in wb.sheetnames[:3]:
        ws_tmp = wb[sn]
        for r_i in range(1, min(ws_tmp.max_row + 1, 25)):
            row_vals = [ws_tmp.cell(r_i, c_i).value for c_i in range(1, min(ws_tmp.max_column + 1, 12))]
            if any(v is not None for v in row_vals):
                wb_header_chunks.append(" ".join(str(v).strip() for v in row_vals if v is not None))
    wb_header_text = "\n".join(wb_header_chunks[:25])

    for sheet_name in wb.sheetnames:
        sn_low = sheet_name.lower()
        if any(nk in sn_low for nk in NON_QUANTITY_SHEET_KEYWORDS):
            continue

        ws = wb[sheet_name]
        if ws.max_row < 3 or ws.max_column < 2:
            continue

        max_c = min(ws.max_column, 24)
        max_r = min(ws.max_row, 500)

        sheet_top_lines = []
        for r_i in range(1, min(max_r + 1, 6)):
            vals = [ws.cell(r_i, c_i).value for c_i in range(1, max_c + 1)]
            if any(v is not None for v in vals):
                sheet_top_lines.append(" ".join(str(v).strip() for v in vals if v is not None))
        sheet_header_text = "\n".join(sheet_top_lines)
        doc_rev = extract_revision_info(fname, sheet_header_text + "\n" + wb_header_text)

        # ------------------------------------------------------------------
        # Mode 1: 행 기반 수량표 (품명/부재 + 수량/BIM수량 헤더 탐지)
        # ------------------------------------------------------------------
        header_row_idx = None
        col_map = {}
        for r_i in range(1, min(max_r + 1, 12)):
            vals = [ws.cell(r_i, c_i).value for c_i in range(1, max_c + 1)]
            norm_vals = [re.sub(r"\s+", "", str(v)).lower() if v is not None else "" for v in vals]
            has_item = any(any(k in nv for k in ("품명", "항목", "자재명")) for nv in norm_vals)
            has_qty = any(any(k in nv for k in ("bim수량", "수량", "검토수량", "물량")) for nv in norm_vals)
            if has_item and has_qty:
                header_row_idx = r_i
                for c_idx, nv in enumerate(norm_vals, start=1):
                    if not nv:
                        continue
                    if nv in ("동", "동명") and "building" not in col_map:
                        col_map["building"] = c_idx
                    elif nv in ("층", "층별") and "floor" not in col_map:
                        col_map["floor"] = c_idx
                    elif any(k in nv for k in ("세대타입", "타입", "평형")) and "unit_type" not in col_map:
                        col_map["unit_type"] = c_idx
                    elif nv in ("공종", "공종명") and "discipline" not in col_map:
                        col_map["discipline"] = c_idx
                    elif nv in ("구분", "산출구분") and "section" not in col_map:
                        col_map["section"] = c_idx
                    elif any(k in nv for k in ("품명", "항목", "자재명")) and "item" not in col_map:
                        col_map["item"] = c_idx
                    elif "규격" in nv and "spec" not in col_map:
                        col_map["spec"] = c_idx
                    elif "단위" in nv and "unit" not in col_map:
                        col_map["unit"] = c_idx
                    elif any(k in nv for k in ("bim수량", "검토수량", "실시도서")) and "qty" not in col_map:
                        col_map["qty"] = c_idx
                    elif any(k in nv for k in ("내역서수량", "기준수량", "실시검토")) and "baseline" not in col_map:
                        col_map["baseline"] = c_idx
                    elif "증감" in nv and "률" not in nv and "delta" not in col_map:
                        col_map["delta"] = c_idx
                    elif "비고" in nv and "note" not in col_map:
                        col_map["note"] = c_idx
                if "qty" not in col_map:
                    for c_idx, nv in enumerate(norm_vals, start=1):
                        if nv == "수량" or ("수량" in nv and "내역" not in nv and "기준" not in nv):
                            col_map["qty"] = c_idx
                            break
                break

        if header_row_idx is not None and "item" in col_map and "qty" in col_map:
            last_col_used = max(col_map.values())
            for r_i in range(header_row_idx + 1, max_r + 1):
                row_vals = [ws.cell(r_i, c_i).value for c_i in range(1, last_col_used + 1)]
                if not any(v is not None for v in row_vals):
                    continue
                item_val = ws.cell(r_i, col_map["item"]).value
                if item_val is None or not str(item_val).strip():
                    continue
                item_str = str(item_val).strip()
                if item_str.lower() in ("품명", "합계", "소계", "총계") and "전체" not in str(row_vals):
                    continue

                qty_col = col_map["qty"]
                qty_num = _parse_numeric_value(ws.cell(r_i, qty_col).value)
                if qty_num is None:
                    continue

                base_num = _parse_numeric_value(ws.cell(r_i, col_map["baseline"]).value) if "baseline" in col_map else None
                delta_num = _parse_numeric_value(ws.cell(r_i, col_map["delta"]).value) if "delta" in col_map else None

                unit_raw = ws.cell(r_i, col_map["unit"]).value if "unit" in col_map else None
                unit_str = str(unit_raw).strip() if unit_raw is not None and str(unit_raw).strip() else ""
                if not unit_str:
                    unit_str = _extract_unit_from_header(ws.cell(header_row_idx, qty_col).value) or UNSPECIFIED_LABEL

                spec_val = ws.cell(r_i, col_map["spec"]).value if "spec" in col_map else None
                spec_str = str(spec_val).strip() if spec_val is not None else ""
                note_val = ws.cell(r_i, col_map["note"]).value if "note" in col_map else None
                note_str = str(note_val).strip() if note_val is not None else ""
                sec_val = ws.cell(r_i, col_map["section"]).value if "section" in col_map else None
                sec_str = str(sec_val).strip() if sec_val is not None else ""

                b_cell = ws.cell(r_i, col_map["building"]).value if "building" in col_map else None
                f_cell = ws.cell(r_i, col_map["floor"]).value if "floor" in col_map else None
                u_cell = ws.cell(r_i, col_map["unit_type"]).value if "unit_type" in col_map else None
                disc_cell = ws.cell(r_i, col_map["discipline"]).value if "discipline" in col_map else None

                # 층 정보가 구분/규격에 명시된 경우 보조 인식 (단, 셀이 비어 있고 본문에도 없으면 미기재 유지)
                loc_meta = extract_location_metadata(
                    text="{0} {1}".format(sec_str, spec_str),
                    building_val=b_cell,
                    floor_val=f_cell,
                    unit_type_val=u_cell,
                )

                row_disc_ctx = "{0} {1} {2} {3}".format(disc_cell or "", item_str, spec_str, note_str)
                row_discs = _infer_row_disciplines(row_disc_ctx, default_disciplines)

                # 실제 값이 존재하는 첫 열~마지막 열 범위 기록
                non_empty_cols = [c_i for c_i in range(1, last_col_used + 1) if ws.cell(r_i, c_i).value is not None]
                c_start = 1
                c_end = max(non_empty_cols[-1], last_col_used) if non_empty_cols else last_col_used
                cell_range = "{0}{1}:{2}{1}".format(_col_idx_to_letter(c_start), r_i, _col_idx_to_letter(c_end))
                value_cell = "{0}{1}".format(_col_idx_to_letter(qty_col), r_i)

                ev_id = "QTY-{0}".format(make_stable_hash("{0}|{1}|{2}".format(rel_key, sheet_name, cell_range), 10))
                quantity_rows.append({
                    "evidence_id": ev_id,
                    "evidence_type": "quantity_row",
                    "project_name": project_name,
                    "parent_file": fname,
                    "parent_path": file_path,
                    "source_path": file_path,
                    "rel_folder": rel_folder,
                    "rel_path": rel_key,
                    "is_inhouse_output": True,
                    "is_sales_evidence": True,
                    "document_revision": doc_rev,
                    "building": loc_meta["building"],
                    "floor": loc_meta["floor"],
                    "unit_type": loc_meta["unit_type"],
                    "usages": list(usages or ["일반건축"]),
                    "methods": list(methods or ["일반공법"]),
                    "disciplines": row_discs,
                    "tasks": ["수량"],
                    "sheet_name": sheet_name,
                    "row_num": r_i,
                    "cell_range": cell_range,
                    "value_cell": value_cell,
                    "source_location": "{0}!{1}".format(sheet_name, cell_range),
                    "item_name": item_str,
                    "spec": spec_str or UNSPECIFIED_LABEL,
                    "baseline_value": base_num,
                    "quantity_value": qty_num,
                    "delta_value": delta_num,
                    "unit": unit_str,
                    "note": note_str,
                })
            continue

        # ------------------------------------------------------------------
        # Mode 2: 다단 헤더 행렬형 집계/비교 시트 (골조 콘크리트 비교표·총괄분석표 등)
        # ------------------------------------------------------------------
        matrix_header_row = None
        matrix_data_start = None
        qty_col_idx = None
        baseline_col_idx = None
        unit_col_idx = None
        unit_from_hdr = ""
        item_col_idx = 1
        building_col_idx = None
        floor_col_idx = None

        for r_i in range(1, min(max_r + 1, 10)):
            vals = [ws.cell(r_i, c_i).value for c_i in range(1, max_c + 1)]
            norm_vals = [re.sub(r"\s+", "", str(v)).lower() if v is not None else "" for v in vals]
            has_cat = any(nv in ("구분", "동명", "부재", "층") for nv in norm_vals[:3])
            has_metric_hdr = any(
                any(k in nv for k in ("총수량", "콘크리트", "수평재", "철골"))
                for nv in norm_vals
            )
            if has_cat and has_metric_hdr:
                matrix_header_row = r_i
                for c_idx, nv in enumerate(norm_vals[:4], start=1):
                    if nv == "동명":
                        building_col_idx = c_idx
                    elif nv == "부재":
                        item_col_idx = c_idx
                    elif nv == "층":
                        floor_col_idx = c_idx
                    elif nv == "구분":
                        item_col_idx = c_idx

                # 다단 서브헤더(r_i+1, r_i+2) 확인
                sub1 = [re.sub(r"\s+", "", str(ws.cell(r_i + 1, c).value or "")).lower() for c in range(1, max_c + 1)]
                sub2 = [re.sub(r"\s+", "", str(ws.cell(r_i + 2, c).value or "")).lower() for c in range(1, max_c + 1)]

                if any("실시도서" in s for s in sub2):
                    # 예: 골조 수량 산출 비교 (R3: 총 수량(m³), R5: 실시검토용 1차(A) | 실시도서(B))
                    matrix_data_start = r_i + 3
                    for c_idx in range(2, max_c + 1):
                        if "실시도서" in sub2[c_idx - 1]:
                            qty_col_idx = c_idx
                            break
                    for c_idx in range(2, max_c + 1):
                        if "실시검토" in sub2[c_idx - 1]:
                            baseline_col_idx = c_idx
                            break
                    # 단위 추출 (상위 헤더 R3에서 가장 가까운 왼쪽 비어있지 않은 셀)
                    for back_c in range(qty_col_idx or 2, 0, -1):
                        u_try = _extract_unit_from_header(ws.cell(r_i, back_c).value)
                        if u_try:
                            unit_from_hdr = u_try
                            break
                elif any(s in ("기초", "슬래브", "c30", "c35") for s in sub1):
                    matrix_data_start = r_i + 2
                    for c_idx in range(2, max_c + 1):
                        if sub1[c_idx - 1] in ("기초", "슬래브", "c30", "c35"):
                            qty_col_idx = c_idx
                            break
                    for back_c in range(qty_col_idx or 2, 0, -1):
                        u_try = _extract_unit_from_header(ws.cell(r_i, back_c).value)
                        if u_try:
                            unit_from_hdr = u_try
                            break
                else:
                    # 예: 총괄분석표A (R4: 구 분 | 콘 크 리 트(M3) | None ...)
                    matrix_data_start = r_i + 1
                    for c_idx in range(2, max_c + 1):
                        u_try = _extract_unit_from_header(ws.cell(r_i, c_idx).value)
                        if u_try:
                            qty_col_idx = c_idx
                            unit_from_hdr = u_try
                            if c_idx + 1 <= max_c and ws.cell(r_i, c_idx + 1).value is None:
                                unit_col_idx = c_idx + 1
                            break
                break

        if matrix_header_row is not None and qty_col_idx is not None:
            for r_i in range(matrix_data_start, max_r + 1):
                item_val = ws.cell(r_i, item_col_idx).value
                if item_val is None or not str(item_val).strip():
                    continue
                item_str = re.sub(r"\s+", " ", str(item_val)).strip()
                if item_str.lower() in ("구분", "구 분", "연 면 적", "평 당", "콘크리트"):
                    continue

                qty_num = _parse_numeric_value(ws.cell(r_i, qty_col_idx).value)
                if qty_num is None:
                    continue

                base_num = _parse_numeric_value(ws.cell(r_i, baseline_col_idx).value) if baseline_col_idx else None
                delta_num = round(qty_num - base_num, 4) if base_num is not None else None

                unit_str = unit_from_hdr
                if unit_col_idx:
                    uv = ws.cell(r_i, unit_col_idx).value
                    if uv is not None and str(uv).strip() and not _parse_numeric_value(uv):
                        unit_str = str(uv).strip()
                unit_str = unit_str or UNSPECIFIED_LABEL

                b_val = ws.cell(r_i, building_col_idx).value if building_col_idx else None
                f_val = ws.cell(r_i, floor_col_idx).value if floor_col_idx else None
                # item_str 자체가 층(B7F, 1F, 지하층, 지상층)인 경우 층으로 인식
                loc_meta = extract_location_metadata(
                    text="{0}".format(item_str),
                    building_val=b_val,
                    floor_val=f_val,
                )

                # 현재 행의 주요 컬럼 헤더명을 규격으로 기록해 원본 대조 명확화
                col_hdr_parts = [
                    str(ws.cell(hr, qty_col_idx).value).strip()
                    for hr in range(matrix_header_row, matrix_data_start)
                    if ws.cell(hr, qty_col_idx).value is not None
                ]
                spec_str = " / ".join(col_hdr_parts) if col_hdr_parts else sheet_name

                end_c = max(qty_col_idx, unit_col_idx or qty_col_idx, item_col_idx)
                cell_range = "{0}{1}:{2}{1}".format(_col_idx_to_letter(1), r_i, _col_idx_to_letter(end_c))
                value_cell = "{0}{1}".format(_col_idx_to_letter(qty_col_idx), r_i)

                ev_id = "QTY-{0}".format(make_stable_hash("{0}|{1}|{2}".format(rel_key, sheet_name, cell_range), 10))
                row_discs = _infer_row_disciplines("{0} {1} {2}".format(sheet_name, item_str, spec_str), default_disciplines)

                quantity_rows.append({
                    "evidence_id": ev_id,
                    "evidence_type": "quantity_row",
                    "project_name": project_name,
                    "parent_file": fname,
                    "parent_path": file_path,
                    "source_path": file_path,
                    "rel_folder": rel_folder,
                    "rel_path": rel_key,
                    "is_inhouse_output": True,
                    "is_sales_evidence": True,
                    "document_revision": doc_rev,
                    "building": loc_meta["building"],
                    "floor": loc_meta["floor"],
                    "unit_type": loc_meta["unit_type"],
                    "usages": list(usages or ["일반건축"]),
                    "methods": list(methods or ["일반공법"]),
                    "disciplines": row_discs,
                    "tasks": ["수량"],
                    "sheet_name": sheet_name,
                    "row_num": r_i,
                    "cell_range": cell_range,
                    "value_cell": value_cell,
                    "source_location": "{0}!{1}".format(sheet_name, cell_range),
                    "item_name": item_str,
                    "spec": spec_str,
                    "baseline_value": base_num,
                    "quantity_value": qty_num,
                    "delta_value": delta_num,
                    "unit": unit_str,
                    "note": "",
                })

    return quantity_rows


def _match_multi(item_values, selected_values):
    if not selected_values:
        return True
    item_set = set(item_values or [])
    return any(sel in item_set for sel in selected_values)


def compute_selection_signature(sel_projects=None, sel_usages=None, sel_methods=None, sel_discs=None, sel_tasks=None):
    canonical = {
        "projects": sorted(list(sel_projects or [])),
        "usages": sorted(list(sel_usages or [])),
        "methods": sorted(list(sel_methods or [])),
        "disciplines": sorted(list(sel_discs or [])),
        "tasks": sorted(list(sel_tasks or [])),
    }
    raw = json.dumps(canonical, ensure_ascii=False, sort_keys=True)
    return "{0}:{1}".format(make_stable_hash(raw, 12), raw)


def resolve_record_source_path(record):
    for key in ("source_path", "parent_path", "server_path", "slide_pdf_path", "distributed_path", "drive_link"):
        p = str(record.get(key, "") or "").strip()
        if p and os.path.exists(p) and os.path.isfile(p):
            return p
    return ""


def select_evidence_bundle(
    catalog_items,
    slides,
    quantities,
    sel_projects=None,
    sel_usages=None,
    sel_methods=None,
    sel_discs=None,
    sel_tasks=None,
):
    """
    현장·용도·공법·공종·업무 선택 조건에 대해 대외 제시 가능 자사 근거만을 필터링하여
    PDF · 비교 리포트 · ZIP 세 산출물이 공유할 단일 EvidenceBundle 딕셔너리를 반환한다.
    """
    sel_projects = list(sel_projects or [])
    sel_usages = list(sel_usages or [])
    sel_methods = list(sel_methods or [])
    sel_discs = list(sel_discs or [])
    sel_tasks = list(sel_tasks or [])

    sel_sig = compute_selection_signature(sel_projects, sel_usages, sel_methods, sel_discs, sel_tasks)

    # 1) 채택 장표 필터링 (대외 제시 가능 자사 근거만 허용)
    matched_slides = []
    for s in (slides or []):
        if not s.get("is_inhouse_output", False):
            continue
        if not s.get("is_sales_evidence", True):
            continue
        p_name = s.get("project_name") or "사내 수행 프로젝트"
        if sel_projects and p_name not in sel_projects:
            continue
        if not (
            _match_multi(s.get("usages"), sel_usages)
            and _match_multi(s.get("methods"), sel_methods)
            and _match_multi(s.get("disciplines"), sel_discs)
            and _match_multi(s.get("tasks"), sel_tasks)
        ):
            continue
        matched_slides.append(s)

    # 정렬: 토목/가시설 단독 선택이 아니면 건축·단위세대 우선, 동일 파일 내에서는 페이지 오름차순
    if sel_discs and "토목/가시설" in sel_discs and len(sel_discs) == 1:
        matched_slides.sort(key=lambda x: (x.get("project_name", ""), x.get("parent_file", ""), int(x.get("page_num", 1))))
    else:
        matched_slides.sort(
            key=lambda x: (
                x.get("project_name", ""),
                -int(x.get("arch_priority", 0)),
                x.get("parent_file", ""),
                int(x.get("page_num", 1)),
            )
        )

    # 2) 채택 수량 행 필터링
    matched_quantities = []
    for q in (quantities or []):
        if not q.get("is_inhouse_output", False):
            continue
        if not q.get("is_sales_evidence", True):
            continue
        p_name = q.get("project_name") or "사내 수행 프로젝트"
        if sel_projects and p_name not in sel_projects:
            continue
        if not (
            _match_multi(q.get("usages"), sel_usages)
            and _match_multi(q.get("methods"), sel_methods)
            and _match_multi(q.get("disciplines"), sel_discs)
            and _match_multi(q.get("tasks"), sel_tasks)
        ):
            continue
        matched_quantities.append(q)

    matched_quantities.sort(
        key=lambda x: (x.get("project_name", ""), x.get("parent_file", ""), x.get("sheet_name", ""), int(x.get("row_num", 0)))
    )

    # 3) 채택된 장표·수량 행의 실제 원본 파일만 source_files로 결속 (빈 표지 전용 파일·지침서 배제)
    catalog_by_path = {}
    for it in (catalog_items or []):
        sp = normalize_path_key(it.get("server_path") or it.get("drive_link") or "")
        if sp:
            catalog_by_path[sp] = it

    source_files_by_path = {}
    evidence_count_by_path = defaultdict(int)

    for rec in matched_slides + matched_quantities:
        raw_p = resolve_record_source_path(rec) or rec.get("source_path") or rec.get("parent_path") or ""
        norm_p = normalize_path_key(raw_p)
        if not norm_p:
            continue
        evidence_count_by_path[norm_p] += 1
        if norm_p not in source_files_by_path:
            cat_meta = catalog_by_path.get(norm_p, {})
            source_files_by_path[norm_p] = {
                "project_name": rec.get("project_name") or cat_meta.get("project_name") or "사내 수행 프로젝트",
                "file_name": rec.get("parent_file") or cat_meta.get("file_name") or os.path.basename(raw_p),
                "source_path": raw_p,
                "server_path": raw_p,
                "rel_folder": rec.get("rel_folder") or cat_meta.get("rel_folder") or "",
                "rel_path": rec.get("rel_path") or cat_meta.get("rel_path") or os.path.basename(raw_p),
                "document_revision": rec.get("document_revision") or cat_meta.get("document_revision") or UNSPECIFIED_LABEL,
                "usage": cat_meta.get("usage") or ", ".join(rec.get("usages") or []),
                "method_type": cat_meta.get("method_type") or ", ".join(rec.get("methods") or []),
                "discipline": cat_meta.get("discipline") or ", ".join(rec.get("disciplines") or []),
                "task_type": cat_meta.get("task_type") or ", ".join(rec.get("tasks") or []),
                "media_type": cat_meta.get("media_type") or os.path.splitext(raw_p)[1].lstrip(".").upper(),
                "size_mb": cat_meta.get("size_mb", 0.0),
                "arch_priority": cat_meta.get("arch_priority", 0),
                "adopted_evidence_count": 0,
            }

    # 공정시뮬레이션 영상/이미지 등 비-장표·비-엑셀 시각 산출물만 조건에 명시 매칭될 때 보완 포함
    for it in (catalog_items or []):
        if not it.get("is_inhouse_output", False) or not it.get("is_sales_presentable", True):
            continue
        ext_low = os.path.splitext(it.get("file_name", ""))[1].lower()
        if ext_low not in {".mp4", ".webm", ".mov", ".avi", ".png", ".jpg", ".jpeg", ".webp"}:
            continue
        p_name = it.get("project_name") or "사내 수행 프로젝트"
        if sel_projects and p_name not in sel_projects:
            continue
        if not (
            _match_multi(it.get("usages"), sel_usages)
            and _match_multi(it.get("methods"), sel_methods)
            and _match_multi(it.get("disciplines"), sel_discs)
            and _match_multi(it.get("tasks"), sel_tasks)
        ):
            continue
        raw_p = resolve_record_source_path(it) or it.get("server_path") or ""
        norm_p = normalize_path_key(raw_p)
        if norm_p and norm_p not in source_files_by_path:
            source_files_by_path[norm_p] = {
                "project_name": p_name,
                "file_name": it.get("file_name", ""),
                "source_path": raw_p,
                "server_path": raw_p,
                "rel_folder": it.get("rel_folder", ""),
                "rel_path": it.get("rel_path") or it.get("file_name", ""),
                "document_revision": it.get("document_revision", UNSPECIFIED_LABEL),
                "usage": it.get("usage", ""),
                "method_type": it.get("method_type", ""),
                "discipline": it.get("discipline", ""),
                "task_type": it.get("task_type", ""),
                "media_type": it.get("media_type", ""),
                "size_mb": it.get("size_mb", 0.0),
                "arch_priority": it.get("arch_priority", 0),
                "adopted_evidence_count": 1,
            }

    source_files = []
    for norm_p, sf in source_files_by_path.items():
        if norm_p in evidence_count_by_path:
            sf["adopted_evidence_count"] = evidence_count_by_path[norm_p]
        source_files.append(sf)

    source_files.sort(key=lambda x: (x.get("project_name", ""), x.get("rel_path", ""), x.get("file_name", "")))

    proj_slides_map = defaultdict(list)
    for s in matched_slides:
        proj_slides_map[s.get("project_name") or "사내 수행 프로젝트"].append(s)

    proj_quantities_map = defaultdict(list)
    for q in matched_quantities:
        proj_quantities_map[q.get("project_name") or "사내 수행 프로젝트"].append(q)

    proj_files_map = defaultdict(list)
    for sf in source_files:
        proj_files_map[sf.get("project_name") or "사내 수행 프로젝트"].append(sf)

    projects = sorted(
        list(set(list(proj_slides_map.keys()) + list(proj_quantities_map.keys()) + list(proj_files_map.keys())))
    )

    is_empty = (len(matched_slides) == 0 and len(matched_quantities) == 0 and len(source_files) == 0)

    return {
        "selection_sig": sel_sig,
        "selection_hash": sel_sig.split(":", 1)[0],
        "filters": {
            "projects": sel_projects,
            "usages": sel_usages,
            "methods": sel_methods,
            "disciplines": sel_discs,
            "tasks": sel_tasks,
        },
        "projects": projects,
        "slides": matched_slides,
        "quantities": matched_quantities,
        "source_files": source_files,
        "proj_slides_map": dict(proj_slides_map),
        "proj_quantities_map": dict(proj_quantities_map),
        "proj_files_map": dict(proj_files_map),
        "evidence_ids": [s.get("evidence_id", "") for s in matched_slides] + [q.get("evidence_id", "") for q in matched_quantities],
        "is_empty": is_empty,
    }


def extract_single_pdf_page_bytes_exact(pdf_path, page_num):
    import pypdf

    reader = pypdf.PdfReader(pdf_path)
    p_idx = int(page_num) - 1
    if p_idx < 0 or p_idx >= len(reader.pages):
        raise IndexError("페이지 범위 초과: {0} p.{1}/{2}".format(pdf_path, page_num, len(reader.pages)))
    writer = pypdf.PdfWriter()
    writer.add_page(reader.pages[p_idx])
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def build_evidence_pdf(bundle):
    """
    EvidenceBundle에 채택된 PDF 장표만 각 장표의 고유 source_path와 정확한 page_num으로 발췌·병합한다.
    Returns: (pdf_bytes_or_None, pdf_manifest_list)
    """
    if not bundle or bundle.get("is_empty"):
        return None, []

    import pypdf

    writer = pypdf.PdfWriter()
    reader_cache = {}
    manifest = []

    for proj_name in bundle.get("projects", []):
        for s in bundle.get("proj_slides_map", {}).get(proj_name, []):
            src_path = resolve_record_source_path(s)
            if not src_path or not src_path.lower().endswith(".pdf"):
                continue
            p_num = int(s.get("page_num", 1))
            if src_path not in reader_cache:
                reader_cache[src_path] = pypdf.PdfReader(src_path)
            reader = reader_cache[src_path]
            p_idx = p_num - 1
            if p_idx < 0 or p_idx >= len(reader.pages):
                continue
            writer.add_page(reader.pages[p_idx])
            manifest.append({
                "merged_page_num": len(manifest) + 1,
                "evidence_id": s.get("evidence_id", ""),
                "project_name": proj_name,
                "parent_file": s.get("parent_file", ""),
                "source_path": src_path,
                "rel_path": s.get("rel_path", ""),
                "orig_page_num": p_num,
                "document_revision": s.get("document_revision", UNSPECIFIED_LABEL),
                "building": s.get("building", UNSPECIFIED_LABEL),
                "floor": s.get("floor", UNSPECIFIED_LABEL),
                "unit_type": s.get("unit_type", UNSPECIFIED_LABEL),
                "slide_title": s.get("slide_title", ""),
            })

    if not manifest:
        return None, []

    out_buf = io.BytesIO()
    writer.write(out_buf)
    return out_buf.getvalue(), manifest


def _format_num(val):
    if val is None:
        return UNSPECIFIED_LABEL
    if abs(val - round(val)) < 1e-6:
        return "{0:,.0f}".format(val)
    return "{0:,.2f}".format(val)


def _md_escape(val):
    s = str(val if val is not None else "").replace("\r", " ").replace("\n", " ").replace("|", "/")
    return re.sub(r"\s+", " ", s).strip() or UNSPECIFIED_LABEL


def build_evidence_comparison_report(bundle, ai_narrative=""):
    """
    현재 선택된 EvidenceBundle의 채택 근거만을 사용해 프로젝트 비교 리포트 Markdown을 생성한다.
    전역 VectorDB나 미선택 현장·제외 문서(지침서·표지)는 절대 포함하지 않는다.
    """
    if not bundle or bundle.get("is_empty"):
        return ""

    flt = bundle.get("filters", {})
    projects = bundle.get("projects", [])
    slides = bundle.get("slides", [])
    quantities = bundle.get("quantities", [])
    source_files = bundle.get("source_files", [])

    pdf_slide_cnt = sum(1 for s in slides if str(s.get("parent_file", "")).lower().endswith(".pdf"))
    pptx_slide_cnt = sum(1 for s in slides if str(s.get("parent_file", "")).lower().endswith(".pptx"))

    lines = [
        "# 비아이엠팩토리 영업용 프로젝트 근거 비교 리포트",
        "",
        "## 1. 선택 조건 및 근거 범위",
        "- **선택 시그니처:** `{0}`".format(bundle.get("selection_hash", "")),
        "- **선택 현장:** {0}".format(", ".join(flt.get("projects") or ["전체(조건 일치 현장)"])),
        "- **조회된 현장({0}개):** {1}".format(len(projects), ", ".join(projects)),
        "- **적용 필터:** 용도({0}) | 공법({1}) | 공종({2}) | 업무({3})".format(
            ", ".join(flt.get("usages") or ["전체"]),
            ", ".join(flt.get("methods") or ["전체"]),
            ", ".join(flt.get("disciplines") or ["전체"]),
            ", ".join(flt.get("tasks") or ["전체"]),
        ),
        "- **채택 근거 수:** 장표 {0}장 (PDF 발췌 {1}장 / PPTX {2}장) · 수량 행 {3}건 · 원본 파일 {4}건".format(
            len(slides), pdf_slide_cnt, pptx_slide_cnt, len(quantities), len(source_files)
        ),
        "",
    ]

    if ai_narrative and ai_narrative.strip():
        lines.extend([
            "## 2. AI 요약 브리핑 (선택 근거 범위 한정)",
            ai_narrative.strip(),
            "",
        ])

    lines.append("## 3. 현장별 채택 근거 요약")
    for p_name in projects:
        p_slides = bundle.get("proj_slides_map", {}).get(p_name, [])
        p_quants = bundle.get("proj_quantities_map", {}).get(p_name, [])
        p_files = bundle.get("proj_files_map", {}).get(p_name, [])
        lines.append("### ■ {0}".format(p_name))
        lines.append(
            "- **포함 원본 파일({0}건):** {1}".format(
                len(p_files),
                ", ".join("`{0}` ({1})".format(f["file_name"], f.get("rel_path") or f["file_name"]) for f in p_files),
            )
        )
        if p_slides:
            lines.append("- **채택 장표({0}장):**".format(len(p_slides)))
            for s in p_slides:
                raw_text = (s.get("slide_text") or "").strip()
                title_str = (s.get("slide_title") or "").strip()
                if title_str and raw_text.startswith(title_str):
                    raw_text = raw_text[len(title_str):].strip()
                snippet = _md_escape(raw_text[:550])
                lines.append(
                    "  - `[{eid}]` `{fn}` **p.{pg}** (개정: {rev} | 동: {b} | 층: {fl} | 세대타입: {ut} | 업무: {tk} | 공종: {dc}) — {title}: {snip}".format(
                        eid=s.get("evidence_id", ""),
                        fn=s.get("parent_file", ""),
                        pg=s.get("page_num", 1),
                        rev=s.get("document_revision", UNSPECIFIED_LABEL),
                        b=s.get("building", UNSPECIFIED_LABEL),
                        fl=s.get("floor", UNSPECIFIED_LABEL),
                        ut=s.get("unit_type", UNSPECIFIED_LABEL),
                        tk="/".join(s.get("tasks") or []),
                        dc="/".join(s.get("disciplines") or []),
                        title=_md_escape(title_str),
                        snip=snippet,
                    )
                )
        else:
            lines.append("- **채택 장표:** 없음 (0장)")

        if p_quants:
            lines.append("- **채택 수량 행({0}건):**".format(len(p_quants)))
            for q in p_quants:
                lines.append(
                    "  - `[{eid}]` `{fn}` **{loc}** (값 셀 `{vc}`, 개정: {rev} | 동: {b} | 층: {fl} | 세대타입: {ut}) — {item} ({spec}): BIM **{qv} {unit}** (기준 {bv} {unit})".format(
                        eid=q.get("evidence_id", ""),
                        fn=q.get("parent_file", ""),
                        loc=q.get("source_location", ""),
                        vc=q.get("value_cell", ""),
                        rev=q.get("document_revision", UNSPECIFIED_LABEL),
                        b=q.get("building", UNSPECIFIED_LABEL),
                        fl=q.get("floor", UNSPECIFIED_LABEL),
                        ut=q.get("unit_type", UNSPECIFIED_LABEL),
                        item=_md_escape(q.get("item_name", "")),
                        spec=_md_escape(q.get("spec", "")),
                        qv=_format_num(q.get("quantity_value")),
                        bv=_format_num(q.get("baseline_value")),
                        unit=_md_escape(q.get("unit", UNSPECIFIED_LABEL)),
                    )
                )
        else:
            lines.append("- **채택 수량 행:** 없음 (0건)")
        lines.append("")

    if slides:
        lines.extend([
            "## 4. 채택 장표 원본 추적표",
            "| 근거ID | 현장 | 동 | 층 | 세대타입 | 업무 | 공종 | 원본문서 | 개정정보 | 원본위치 | 장표 제목 |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ])
        for s in slides:
            lines.append(
                "| {eid} | {proj} | {b} | {fl} | {ut} | {tk} | {dc} | {fn} | {rev} | {loc} | {title} |".format(
                    eid=_md_escape(s.get("evidence_id", "")),
                    proj=_md_escape(s.get("project_name", "")),
                    b=_md_escape(s.get("building", UNSPECIFIED_LABEL)),
                    fl=_md_escape(s.get("floor", UNSPECIFIED_LABEL)),
                    ut=_md_escape(s.get("unit_type", UNSPECIFIED_LABEL)),
                    tk=_md_escape("/".join(s.get("tasks") or [])),
                    dc=_md_escape("/".join(s.get("disciplines") or [])),
                    fn=_md_escape(s.get("parent_file", "")),
                    rev=_md_escape(s.get("document_revision", UNSPECIFIED_LABEL)),
                    loc=_md_escape(s.get("source_location") or "p.{0}".format(s.get("page_num", 1))),
                    title=_md_escape(s.get("slide_title", "")),
                )
            )
        lines.append("")

    if quantities:
        lines.extend([
            "## 5. 채택 수량 행 원본 추적표",
            "| 근거ID | 현장 | 동 | 층 | 세대타입 | 업무 | 공종 | 원본문서 | 개정정보 | 시트·셀범위 | 값셀 | 부위/품명 | 규격 | 기준수량 | BIM수량 | 단위 |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ])
        for q in quantities:
            lines.append(
                "| {eid} | {proj} | {b} | {fl} | {ut} | {tk} | {dc} | {fn} | {rev} | {loc} | {vc} | {item} | {spec} | {bv} | {qv} | {unit} |".format(
                    eid=_md_escape(q.get("evidence_id", "")),
                    proj=_md_escape(q.get("project_name", "")),
                    b=_md_escape(q.get("building", UNSPECIFIED_LABEL)),
                    fl=_md_escape(q.get("floor", UNSPECIFIED_LABEL)),
                    ut=_md_escape(q.get("unit_type", UNSPECIFIED_LABEL)),
                    tk=_md_escape("/".join(q.get("tasks") or [])),
                    dc=_md_escape("/".join(q.get("disciplines") or [])),
                    fn=_md_escape(q.get("parent_file", "")),
                    rev=_md_escape(q.get("document_revision", UNSPECIFIED_LABEL)),
                    loc=_md_escape(q.get("source_location", "")),
                    vc=_md_escape(q.get("value_cell", "")),
                    item=_md_escape(q.get("item_name", "")),
                    spec=_md_escape(q.get("spec", UNSPECIFIED_LABEL)),
                    bv=_format_num(q.get("baseline_value")),
                    qv=_format_num(q.get("quantity_value")),
                    unit=_md_escape(q.get("unit", UNSPECIFIED_LABEL)),
                )
            )
        lines.append("")

    lines.extend([
        "## 6. 포함 원본 파일 목록 (동명 파일 경로 구분)",
        "| 현장 | 파일명 | 보관 상대경로 | 개정정보 | 채택 근거 수 |",
        "| --- | --- | --- | --- | --- |",
    ])
    for sf in source_files:
        lines.append(
            "| {proj} | {fn} | `{rp}` | {rev} | {cnt} |".format(
                proj=_md_escape(sf.get("project_name", "")),
                fn=_md_escape(sf.get("file_name", "")),
                rp=_md_escape(sf.get("rel_path") or sf.get("file_name", "")),
                rev=_md_escape(sf.get("document_revision", UNSPECIFIED_LABEL)),
                cnt=sf.get("adopted_evidence_count", 0),
            )
        )
    lines.append("")
    return "\n".join(lines)


def _file_sha256(path_str):
    h = hashlib.sha256()
    with open(path_str, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def build_evidence_zip(bundle, comparison_md=""):
    """
    단일 EvidenceBundle 기준으로 프로젝트별 통합 ZIP 패키지를 생성한다.
    동명 파일은 프로젝트별 폴더와 고유 경로 기반 이름으로 분리하여 오첨부·덮어쓰기를 원천 차단한다.
    Returns: (zip_bytes_or_None, zip_manifest_dict)
    """
    if not bundle or bundle.get("is_empty"):
        return None, {}

    merged_pdf_bytes, pdf_manifest = build_evidence_pdf(bundle)
    zip_buf = io.BytesIO()
    zip_manifest = {
        "selection_sig": bundle.get("selection_sig", ""),
        "selection_hash": bundle.get("selection_hash", ""),
        "filters": bundle.get("filters", {}),
        "projects": bundle.get("projects", []),
        "has_comparison_report": bool(comparison_md),
        "merged_pdf_pages": len(pdf_manifest),
        "merged_pdf_manifest": pdf_manifest,
        "originals": [],
        "excerpts": [],
        "quantity_exports": [],
    }

    with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as zf:
        if comparison_md:
            zf.writestr("00_프로젝트별_산출물_AI비교분석.md", comparison_md.encode("utf-8-sig"))

        if merged_pdf_bytes:
            merged_arc = "01_핵심장표_통합발췌본({0}장).pdf".format(len(pdf_manifest))
            zf.writestr(merged_arc, merged_pdf_bytes)
            zip_manifest["merged_pdf_arcname"] = merged_arc

        for proj_name in bundle.get("projects", []):
            safe_proj = sanitize_filename_part(proj_name, "프로젝트")
            used_orig_names = set()
            path_to_stem = {}

            for sf in bundle.get("proj_files_map", {}).get(proj_name, []):
                lp = resolve_record_source_path(sf)
                if not lp:
                    continue
                fname = sf.get("file_name") or os.path.basename(lp)
                out_name = fname
                if out_name.lower() in used_orig_names:
                    stem, ext = os.path.splitext(fname)
                    out_name = "{0}_{1}{2}".format(stem, make_stable_hash(lp, 6), ext)
                used_orig_names.add(out_name.lower())
                path_to_stem[normalize_path_key(lp)] = os.path.splitext(out_name)[0]

                arcname = "{0}/원본파일/{1}".format(safe_proj, out_name)
                zf.write(lp, arcname=arcname)
                zip_manifest["originals"].append({
                    "project_name": proj_name,
                    "file_name": fname,
                    "arcname": arcname,
                    "source_path": lp,
                    "rel_path": sf.get("rel_path", ""),
                    "sha256": _file_sha256(lp),
                })

            for s in bundle.get("proj_slides_map", {}).get(proj_name, []):
                lp = resolve_record_source_path(s)
                if not lp or not lp.lower().endswith(".pdf"):
                    continue
                p_num = int(s.get("page_num", 1))
                stem = path_to_stem.get(normalize_path_key(lp)) or os.path.splitext(s.get("parent_file", "장표"))[0]
                page_bytes = extract_single_pdf_page_bytes_exact(lp, p_num)
                arcname = "{0}/발췌장표/{1}_p{2:02d}.pdf".format(safe_proj, sanitize_filename_part(stem, "장표"), p_num)
                zf.writestr(arcname, page_bytes)
                zip_manifest["excerpts"].append({
                    "evidence_id": s.get("evidence_id", ""),
                    "project_name": proj_name,
                    "parent_file": s.get("parent_file", ""),
                    "source_path": lp,
                    "orig_page_num": p_num,
                    "arcname": arcname,
                })

            p_quants = bundle.get("proj_quantities_map", {}).get(proj_name, [])
            if p_quants:
                csv_buf = io.StringIO()
                writer = csv.writer(csv_buf)
                writer.writerow([
                    "근거ID", "현장", "동", "층", "세대타입", "업무", "공종",
                    "원본문서", "개정정보", "시트명", "셀범위", "값셀",
                    "부위/품명", "규격", "기준수량", "BIM수량", "증감", "단위", "비고", "원본경로",
                ])
                for q in p_quants:
                    writer.writerow([
                        q.get("evidence_id", ""),
                        q.get("project_name", ""),
                        q.get("building", UNSPECIFIED_LABEL),
                        q.get("floor", UNSPECIFIED_LABEL),
                        q.get("unit_type", UNSPECIFIED_LABEL),
                        "/".join(q.get("tasks") or []),
                        "/".join(q.get("disciplines") or []),
                        q.get("parent_file", ""),
                        q.get("document_revision", UNSPECIFIED_LABEL),
                        q.get("sheet_name", ""),
                        q.get("cell_range", ""),
                        q.get("value_cell", ""),
                        q.get("item_name", ""),
                        q.get("spec", UNSPECIFIED_LABEL),
                        q.get("baseline_value", ""),
                        q.get("quantity_value", ""),
                        q.get("delta_value", ""),
                        q.get("unit", UNSPECIFIED_LABEL),
                        q.get("note", ""),
                        q.get("source_path", ""),
                    ])
                q_arc = "{0}/수량근거/{0}_채택수량행.csv".format(safe_proj)
                zf.writestr(q_arc, csv_buf.getvalue().encode("utf-8-sig"))
                zip_manifest["quantity_exports"].append({
                    "project_name": proj_name,
                    "arcname": q_arc,
                    "row_count": len(p_quants),
                })

        zf.writestr(
            "00_선택범위_근거매니페스트.json",
            json.dumps(zip_manifest, indent=2, ensure_ascii=False).encode("utf-8"),
        )

    return zip_buf.getvalue(), zip_manifest


class ArchiveSessionController:
    """
    현장·필터 전환 시 이전 비교 리포트·페이지·다운로드 상태가 남지 않도록 보장하는 세션 제어기.
    Streamlit의 st.session_state 및 단위 테스트용 일반 dict 모두 호환한다.
    """

    KEY_SIG = "archive_selection_sig"
    KEY_REPORT_MD = "multi_proj_summary_md"
    KEY_REPORT_SIG = "archive_comparison_sig"
    KEY_REPORT_PROJECTS = "archive_comparison_projects"

    def __init__(self, state_dict):
        self.state = state_dict

    def sync_selection(self, bundle):
        current_sig = bundle.get("selection_sig", "") if bundle else ""
        prev_sig = self.state.get(self.KEY_SIG)
        if prev_sig != current_sig or not bundle or bundle.get("is_empty"):
            self.clear_comparison()
            self.state[self.KEY_SIG] = current_sig
            return True
        return False

    def clear_comparison(self):
        self.state[self.KEY_REPORT_MD] = ""
        self.state[self.KEY_REPORT_SIG] = ""
        self.state[self.KEY_REPORT_PROJECTS] = []

    def set_comparison_report(self, bundle, report_md):
        if not bundle or bundle.get("is_empty") or not report_md:
            self.clear_comparison()
            return False
        sig = bundle.get("selection_sig", "")
        self.state[self.KEY_SIG] = sig
        self.state[self.KEY_REPORT_MD] = report_md
        self.state[self.KEY_REPORT_SIG] = sig
        self.state[self.KEY_REPORT_PROJECTS] = list(bundle.get("projects", []))
        return True

    def get_active_comparison_report(self, bundle):
        if not bundle or bundle.get("is_empty"):
            return ""
        if self.state.get(self.KEY_REPORT_SIG) != bundle.get("selection_sig", ""):
            return ""
        return self.state.get(self.KEY_REPORT_MD, "") or ""


def verify_evidence_against_source(bundle):
    """
    채택된 모든 장표와 수량 행을 실제 원본 파일(PDF/PPTX/Excel)과 직접 열어 1:1 대조한다.
    채택 건수가 0이면 verdict='미확인'을 반환한다.
    """
    import openpyxl
    import pypdf

    slides = list(bundle.get("slides", [])) if bundle else []
    quantities = list(bundle.get("quantities", [])) if bundle else []
    total = len(slides) + len(quantities)

    if total == 0:
        return {
            "total_adopted": 0,
            "verified_count": 0,
            "rate": None,
            "verdict": "미확인",
            "details": [],
            "mismatches": [],
        }

    verified = 0
    details = []
    mismatches = []
    pdf_cache = {}
    wb_cache = {}

    for s in slides:
        src = resolve_record_source_path(s)
        p_num = int(s.get("page_num", 1))
        ok = False
        reason = ""
        if not src or not os.path.exists(src):
            reason = "원본 파일 없음"
        elif src.lower().endswith(".pdf"):
            if src not in pdf_cache:
                pdf_cache[src] = pypdf.PdfReader(src)
            reader = pdf_cache[src]
            if 1 <= p_num <= len(reader.pages):
                orig_txt = (reader.pages[p_num - 1].extract_text() or "").strip()
                norm_orig = re.sub(r"\s+", "", orig_txt)
                norm_title = re.sub(r"\s+", "", s.get("slide_title", ""))
                norm_snip = re.sub(r"\s+", "", (s.get("slide_text") or "")[:80])
                if norm_orig and ((norm_title and norm_title[:15] in norm_orig) or (norm_snip and norm_snip[:20] in norm_orig)):
                    ok = True
                else:
                    reason = "원본 p.{0} 본문과 장표 텍스트 불일치".format(p_num)
            else:
                reason = "페이지 번호 범위 초과({0}/{1})".format(p_num, len(reader.pages))
        elif src.lower().endswith(".pptx"):
            from pptx import Presentation

            prs = Presentation(src)
            if 1 <= p_num <= len(prs.slides):
                s_txt = "\n".join(sh.text_frame.text.strip() for sh in prs.slides[p_num - 1].shapes if sh.has_text_frame)
                if re.sub(r"\s+", "", s.get("slide_title", ""))[:12] in re.sub(r"\s+", "", s_txt):
                    ok = True
                else:
                    reason = "원본 PPTX Slide {0} 본문 불일치".format(p_num)
            else:
                reason = "PPTX 슬라이드 범위 초과"

        entry = {
            "evidence_id": s.get("evidence_id", ""),
            "type": "slide",
            "project_name": s.get("project_name", ""),
            "file_name": s.get("parent_file", ""),
            "location": "p.{0}".format(p_num),
            "verified": ok,
            "reason": reason,
        }
        details.append(entry)
        if ok:
            verified += 1
        else:
            mismatches.append(entry)

    for q in quantities:
        src = resolve_record_source_path(q)
        sname = q.get("sheet_name", "")
        vcell = q.get("value_cell", "")
        r_num = int(q.get("row_num", 0))
        ok = False
        reason = ""
        if not src or not os.path.exists(src):
            reason = "원본 엑셀 없음"
        else:
            if src not in wb_cache:
                wb_cache[src] = openpyxl.load_workbook(src, data_only=True)
            wb = wb_cache[src]
            if sname not in wb.sheetnames:
                reason = "시트 없음({0})".format(sname)
            else:
                ws = wb[sname]
                raw_val = _parse_numeric_value(ws[vcell].value) if vcell else None
                exp_val = q.get("quantity_value")
                row_texts = " ".join(
                    str(ws.cell(r_num, c).value).strip()
                    for c in range(1, min(ws.max_column + 1, 20))
                    if ws.cell(r_num, c).value is not None
                )
                item_norm = re.sub(r"\s+", "", str(q.get("item_name", "")))
                row_norm = re.sub(r"\s+", "", row_texts)
                if raw_val is not None and exp_val is not None and abs(raw_val - float(exp_val)) <= 1e-4 and item_norm in row_norm:
                    ok = True
                else:
                    reason = "원본 {0}!{1} 값({2}) vs 채택({3}) 또는 품명 불일치".format(sname, vcell, raw_val, exp_val)

        entry = {
            "evidence_id": q.get("evidence_id", ""),
            "type": "quantity_row",
            "project_name": q.get("project_name", ""),
            "file_name": q.get("parent_file", ""),
            "location": q.get("source_location", ""),
            "value_cell": vcell,
            "value": q.get("quantity_value"),
            "unit": q.get("unit"),
            "verified": ok,
            "reason": reason,
        }
        details.append(entry)
        if ok:
            verified += 1
        else:
            mismatches.append(entry)

    rate = verified / float(total)
    return {
        "total_adopted": total,
        "verified_count": verified,
        "rate": rate,
        "verdict": "충족" if verified == total else "미충족",
        "details": details,
        "mismatches": mismatches,
    }
