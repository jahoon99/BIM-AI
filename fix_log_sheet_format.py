import os
import re
import sys
from dotenv import load_dotenv
import gspread

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

ENV_PATH = os.path.join(BASE_DIR, ".env")
load_dotenv(dotenv_path=ENV_PATH, override=True)

from backend.bim_agent import (
    CRED_PATH,
    SHEET_ID,
    find_referenced_server_files,
    search_manuals,
    save_qa_answer_markdown_file,
    _find_qa_log_worksheet
)


def infer_referenced_files_for_row(query_text, conclusion_text, f_col_val):
    """
    기존 로그 행의 질문 원문(G열), 한줄 결론(H열), 지정 문서(F열)를 바탕으로
    I열(참조된 사내 문서/파일)에 들어갈 정확한 사내 서버 파일 목록을 복원합니다.
    """
    combined = "{0} {1} {2}".format(f_col_val or "", query_text or "", conclusion_text or "")
    matched = find_referenced_server_files(combined, max_files=4)
    if matched:
        return [m[0] for m in matched]

    # 직접 파일명이 언급되지 않은 일반 질문의 경우, 검색 엔진으로 가장 연관도 높은 기준 문서 추출
    if query_text:
        m_ctx = search_manuals(query_text, top_k=3)
        matched2 = find_referenced_server_files(m_ctx, max_files=3)
        if matched2:
            return [m[0] for m in matched2]

    if "공유 매개변수" in combined or "매개변수" in combined:
        return ["BF_SharedParameters_Standard.txt", "조달청_BIM적용지침.pdf"]
    if "세팅" in combined or "레벨" in combined or "그리드" in combined:
        return ["live_setup.py", "BF_Revit_표준템플릿_가이드.pdf"]
    return ["사내 표준 BIM 지침 및 수행보고서"]


def repair_10col_log_sheet():
    if not CRED_PATH or not os.path.exists(CRED_PATH) or not SHEET_ID:
        print("[오류] .env에 GOOGLE_APPLICATION_CREDENTIALS 또는 SPREADSHEET_ID가 없습니다.")
        return

    gc = gspread.service_account(filename=CRED_PATH)
    sh = gc.open_by_key(SHEET_ID)
    ws_log = _find_qa_log_worksheet(sh)

    if ws_log is None:
        print("[안내] 질문 로그 시트를 찾을 수 없습니다.")
        return

    print("[10열 복원 시작] 대상 시트명:", ws_log.title)
    all_rows = ws_log.get_all_values()
    if not all_rows:
        return

    headers_10 = [
        "일시",
        "실행 채널 (채널명/ID)",
        "요청자 (이름/ID)",
        "작업 유형",
        "적용 분류 필터",
        "지정 참조 문서",
        "질문 원문 (한줄표시)",
        "AI 한줄 결론 (마우스 올리면 전문 팝업)",
        "참조된 사내 문서/파일",
        "답변 전문(.md) 파일 링크"
    ]

    repaired_rows = [headers_10]
    note_requests = []
    sheet_gid = ws_log.id

    for idx, r in enumerate(all_rows[1:], start=2):
        padded = list(r) + [""] * max(0, 10 - len(r))
        c_a, c_b, c_c, c_d, c_e, c_f, c_g, c_h, c_i, c_j = [
            re.sub(r"\s+", " ", str(x)).strip() for x in padded[:10]
        ]

        # 만약 F열(지정 참조 문서)에 이전에 참조 파일 목록이 들어갔던 행(11~12행)이라면 F열은 '전체 자동 분석'으로, 파일 목록은 I열로 이동
        if c_f and c_f != "전체 자동 분석" and (".pdf" in c_f.lower() or ".pptx" in c_f.lower() or ".xlsx" in c_f.lower()):
            if not c_i:
                c_i = c_f
            c_f = "전체 자동 분석"

        ref_files = [x.strip() for x in c_i.split(",") if x.strip()] if c_i else infer_referenced_files_for_row(c_g, c_h, c_f)
        if not c_i:
            c_i = ", ".join(ref_files)

        if not c_j:
            full_md_body = "■ 1. 한 줄 핵심 결론\n{0}\n\n■ 4. 관련 사내 서버 문서 및 산출물 파일 안내\n- {1}".format(
                c_h, "\n- ".join(ref_files)
            )
            c_j = save_qa_answer_markdown_file(c_a, c_g, full_md_body, ref_files)

        repaired_rows.append([c_a, c_b, c_c, c_d, c_e, c_f or "전체 자동 분석", c_g, c_h, c_i, c_j])

        # H열에 마우스 오버 팝업(Note)이 비어 있는 최신 행(11행 이후)에 팝업 메모 자동 설정
        if idx >= 11 and c_h:
            popup_txt = "[질문 원문]\n{0}\n\n[AI 핵심 결론]\n{1}\n\n[참조된 사내 문서]\n{2}\n\n[답변 전문 파일]\n{3}".format(
                c_g, c_h, c_i, c_j
            )
            note_requests.append({
                "updateCells": {
                    "range": {
                        "sheetId": sheet_gid,
                        "startRowIndex": idx - 1,
                        "endRowIndex": idx,
                        "startColumnIndex": 7,
                        "endColumnIndex": 8
                    },
                    "rows": [{"values": [{"note": popup_txt}]}],
                    "fields": "note"
                }
            })

    ws_log.update(range_name="A1", values=repaired_rows, value_input_option="RAW")

    format_requests = [
        {
            "repeatCell": {
                "range": {
                    "sheetId": sheet_gid,
                    "startRowIndex": 1
                },
                "cell": {
                    "userEnteredFormat": {
                        "wrapStrategy": "CLIP",
                        "verticalAlignment": "MIDDLE"
                    }
                },
                "fields": "userEnteredFormat(wrapStrategy,verticalAlignment)"
            }
        },
        {
            "updateDimensionProperties": {
                "range": {
                    "sheetId": sheet_gid,
                    "dimension": "ROWS",
                    "startIndex": 1,
                    "endIndex": max(500, len(repaired_rows) + 50)
                },
                "properties": {
                    "pixelSize": 21
                },
                "fields": "pixelSize"
            }
        }
    ] + note_requests

    sh.batch_update({"requests": format_requests})
    print("==================================================================")
    print("[구글 시트 I열(참조 문서) & J열(답변 전문 .md 링크) & H열 팝업 복원 완료!]")
    print(" - 총 {0}개 행의 A~J(10열) 데이터 및 행 높이(21px, 자르기) 적용 완료".format(len(repaired_rows) - 1))
    print("==================================================================")


if __name__ == "__main__":
    repair_10col_log_sheet()
