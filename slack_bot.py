import os
import io
import re
import sys
import json
import threading
from dotenv import load_dotenv
from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

ENV_PATH = os.path.join(BASE_DIR, ".env")
load_dotenv(dotenv_path=ENV_PATH, override=True)


def _clean_env(key, default=""):
    val = os.getenv(key, default)
    return val.strip().strip('"').strip("'").strip() if val else default


SLACK_BOT_TOKEN = _clean_env("SLACK_BOT_TOKEN")
SLACK_APP_TOKEN = _clean_env("SLACK_APP_TOKEN")

from backend.bim_agent import (
    get_ai_response,
    get_indexed_manual_list,
    find_referenced_server_files,
    generate_revit_shared_param_file,
    generate_revit_setup_script
)
from data_pipeline.hybrid_server_sync import (
    TAXONOMY_USAGE,
    TAXONOMY_METHOD,
    TAXONOMY_DISCIPLINE,
    TAXONOMY_TASK
)

app = App(token=SLACK_BOT_TOKEN)

_USER_NAME_CACHE = {}
_CHANNEL_NAME_CACHE = {}


def resolve_slack_user_display(client, user_id, fallback_name=""):
    """
    기존 시트(2~10행) 포맷과 동일하게 'jahoon.koo (U06AS4NGV9N)' 형태로 요청자 정보를 생성합니다.
    """
    if not user_id:
        return "슬랙사용자"
    if user_id in _USER_NAME_CACHE:
        return _USER_NAME_CACHE[user_id]
    u_name = fallback_name
    if not u_name:
        try:
            res = client.users_info(user=user_id)
            u_obj = res.get("user", {})
            u_name = (
                u_obj.get("name")
                or u_obj.get("profile", {}).get("display_name")
                or u_obj.get("real_name")
                or user_id
            )
        except Exception:
            u_name = user_id
    formatted = "{0} ({1})".format(u_name, user_id)
    _USER_NAME_CACHE[user_id] = formatted
    return formatted


def resolve_slack_channel_display(client, channel_id, user_display=""):
    """
    기존 시트(2~10행) 포맷과 동일하게 '#채널명 (C0AJNQSUNRG)' 또는 '개인DM - 이름 (D0CFFPNELF)' 형태로 생성합니다.
    """
    if not channel_id:
        return "Slack_Channel"
    if channel_id in _CHANNEL_NAME_CACHE:
        return _CHANNEL_NAME_CACHE[channel_id]

    if channel_id.startswith("D"):
        u_short = user_display.split(" (")[0] if user_display else "User"
        formatted = "개인DM - {0} ({1})".format(u_short, channel_id)
        _CHANNEL_NAME_CACHE[channel_id] = formatted
        return formatted

    c_name = ""
    try:
        res = client.conversations_info(channel=channel_id)
        c_obj = res.get("channel", {})
        c_name = c_obj.get("name", "")
    except Exception:
        c_name = ""

    if c_name:
        formatted = "#{0} ({1})".format(c_name, channel_id)
    else:
        formatted = "채널 ({0})".format(channel_id)
    _CHANNEL_NAME_CACHE[channel_id] = formatted
    return formatted


def convert_md_to_slack_mrkdwn(md_text):
    text = md_text or ""
    text = re.sub(r'^#{1,4}\s*(.+)$', r'*\1*', text, flags=re.MULTILINE)
    text = re.sub(r'\*\*(.+?)\*\*', r'*\1*', text)
    return text.strip()


def split_text_for_slack(text, max_len=2600):
    if len(text) <= max_len:
        return [text]
    chunks = []
    lines = text.splitlines()
    cur = []
    cur_len = 0
    for ln in lines:
        if cur_len + len(ln) + 1 > max_len and cur:
            chunks.append("\n".join(cur))
            cur = [ln]
            cur_len = len(ln) + 1
        else:
            cur.append(ln)
            cur_len += len(ln) + 1
    if cur:
        chunks.append("\n".join(cur))
    return chunks


def post_answer_to_main_channel(client, channel_id, status_ts, user_query, ai_answer, manual_ctx=""):
    slack_formatted = convert_md_to_slack_mrkdwn(ai_answer)
    chunks = split_text_for_slack(slack_formatted, max_len=2600)
    total_c = len(chunks)

    first_header = "*[BF AI 실무 가이드 답변{0}]*\n> *질문:* {1}\n\n".format(
        " (1/{0})".format(total_c) if total_c > 1 else "",
        user_query[:180]
    )
    first_body = first_header + chunks[0]

    if status_ts:
        try:
            client.chat_update(
                channel=channel_id,
                ts=status_ts,
                text=first_body
            )
        except Exception:
            client.chat_postMessage(channel=channel_id, text=first_body)
    else:
        client.chat_postMessage(channel=channel_id, text=first_body)

    for idx in range(1, total_c):
        part_text = "*[BF AI 실무 가이드 답변 ({0}/{1})]*\n\n{2}".format(idx + 1, total_c, chunks[idx])
        try:
            client.chat_postMessage(channel=channel_id, text=part_text)
        except Exception:
            pass

    try:
        md_bytes = ai_answer.encode("utf-8-sig")
        client.files_upload_v2(
            channel=channel_id,
            content=md_bytes,
            filename="BF_AI_실무가이드_상세전문.md",
            title="BF_AI_실무가이드_상세전문.md",
            initial_comment="*[상세 리포트 전문 (.md)]* 표와 전체 설명이 포함된 마크다운 원문 파일입니다."
        )
    except Exception:
        pass

    ref_files = find_referenced_server_files("{0}\n{1}".format(ai_answer, manual_ctx), max_files=3)
    for r_fname, r_fpath in ref_files:
        try:
            if os.path.exists(r_fpath) and os.path.getsize(r_fpath) <= 25 * 1024 * 1024:
                with open(r_fpath, "rb") as rf:
                    client.files_upload_v2(
                        channel=channel_id,
                        file=rf,
                        filename=r_fname,
                        title=r_fname,
                        initial_comment="*[사내 서버 참조 원본 파일]* `{0}`".format(r_fname)
                    )
        except Exception:
            continue


def run_async_qa_pipeline(
    client,
    channel_id,
    status_ts,
    synthesized_query,
    target_manuals=None,
    channel_display="Slack_Channel",
    requester_display="슬랙사용자",
    task_type="AI 자동 통합 검색",
    applied_filter="전체 분류",
    raw_user_query=None
):
    try:
        ans, m_ctx, _ = get_ai_response(
            synthesized_query,
            return_context=True,
            target_manuals=target_manuals,
            channel=channel_display,
            requester=requester_display,
            task_type=task_type,
            applied_filter=applied_filter,
            raw_user_query=raw_user_query if raw_user_query else synthesized_query
        )
        post_answer_to_main_channel(client, channel_id, status_ts, raw_user_query or synthesized_query, ans, manual_ctx=m_ctx)
    except Exception as e:
        err_txt = "*[오류 안내]* 질문 처리 중 예외가 발생했습니다: `{0}`".format(e)
        if status_ts:
            try:
                client.chat_update(channel=channel_id, ts=status_ts, text=err_txt)
                return
            except Exception:
                pass
        client.chat_postMessage(channel=channel_id, text=err_txt)


def build_bf_assistant_modal():
    usage_opts = [{"text": {"type": "plain_text", "text": k}, "value": k} for k in TAXONOMY_USAGE.keys()]
    method_opts = [{"text": {"type": "plain_text", "text": k}, "value": k} for k in TAXONOMY_METHOD.keys()]
    disc_opts = [{"text": {"type": "plain_text", "text": k}, "value": k} for k in TAXONOMY_DISCIPLINE.keys()]
    task_opts = [{"text": {"type": "plain_text", "text": k}, "value": k} for k in TAXONOMY_TASK.keys()]

    return {
        "type": "modal",
        "callback_id": "bf_ai_modal_submit",
        "title": {"type": "plain_text", "text": "BF AI 지식 어시스턴트"},
        "submit": {"type": "plain_text", "text": "질문 실행"},
        "close": {"type": "plain_text", "text": "닫기"},
        "blocks": [
            {
                "type": "input",
                "block_id": "blk_usage",
                "optional": True,
                "label": {"type": "plain_text", "text": "① 건물 용도 선택 (다중 선택 가능)"},
                "element": {
                    "type": "multi_static_select",
                    "action_id": "act_usage",
                    "placeholder": {"type": "plain_text", "text": "데이터센터, 공동주택, 업무시설 등"},
                    "options": usage_opts
                }
            },
            {
                "type": "input",
                "block_id": "blk_method",
                "optional": True,
                "label": {"type": "plain_text", "text": "② 적용 공법 선택"},
                "element": {
                    "type": "multi_static_select",
                    "action_id": "act_method",
                    "placeholder": {"type": "plain_text", "text": "탑다운, 순타, PC, 모듈"},
                    "options": method_opts
                }
            },
            {
                "type": "input",
                "block_id": "blk_disc",
                "optional": True,
                "label": {"type": "plain_text", "text": "③ 관련 공종 선택"},
                "element": {
                    "type": "multi_static_select",
                    "action_id": "act_disc",
                    "placeholder": {"type": "plain_text", "text": "RC, 철골, 단열공사, 방수공사 등"},
                    "options": disc_opts
                }
            },
            {
                "type": "input",
                "block_id": "blk_task",
                "optional": True,
                "label": {"type": "plain_text", "text": "④ 수행 업무 선택"},
                "element": {
                    "type": "multi_static_select",
                    "action_id": "act_task",
                    "placeholder": {"type": "plain_text", "text": "설계검토, 수량, 공정시뮬레이션 등"},
                    "options": task_opts
                }
            },
            {
                "type": "input",
                "block_id": "blk_query",
                "optional": False,
                "label": {"type": "plain_text", "text": "⑤ 상세 질문 또는 필요한 자료 입력"},
                "element": {
                    "type": "plain_text_input",
                    "action_id": "act_query",
                    "multiline": True,
                    "placeholder": {"type": "plain_text", "text": "예: 공동주택 단위세대 설계검토 중점 사항과 수량 산출 기준 알려줘"}
                }
            }
        ]
    }


@app.command("/bf")
@app.command("/bim")
def handle_slash_command(ack, body, client):
    ack()
    text_arg = (body.get("text") or "").strip()
    channel_id = body.get("channel_id")
    user_id = body.get("user_id")
    user_name = body.get("user_name", "")
    chan_name = body.get("channel_name", "")

    req_disp = resolve_slack_user_display(client, user_id, fallback_name=user_name)
    if chan_name and chan_name != "directmessage":
        chan_disp = "#{0} ({1})".format(chan_name, channel_id)
    else:
        chan_disp = resolve_slack_channel_display(client, channel_id, user_display=req_disp)

    if text_arg:
        res = client.chat_postMessage(
            channel=channel_id,
            text="*질문 분석 및 사내 서버 자료 고속 탐색 중입니다... (약 5~8초 소요)*\n> *요청 내용:* {0}".format(text_arg)
        )
        status_ts = res.get("ts")
        t = threading.Thread(
            target=run_async_qa_pipeline,
            args=(client, channel_id, status_ts, text_arg, None, chan_disp, req_disp, "AI 자동 통합 검색", "전체 분류", text_arg),
            daemon=True
        )
        t.start()
        return

    modal_view = build_bf_assistant_modal()
    modal_view["private_metadata"] = json.dumps({
        "channel_id": channel_id,
        "channel_display": chan_disp,
        "requester_display": req_disp
    }, ensure_ascii=False)
    client.views_open(trigger_id=body["trigger_id"], view=modal_view)


@app.view("bf_ai_modal_submit")
def handle_modal_submission(ack, body, client, view):
    ack()
    vals = view["state"]["values"]
    usages = [o["value"] for o in vals.get("blk_usage", {}).get("act_usage", {}).get("selected_options", [])]
    methods = [o["value"] for o in vals.get("blk_method", {}).get("act_method", {}).get("selected_options", [])]
    discs = [o["value"] for o in vals.get("blk_disc", {}).get("act_disc", {}).get("selected_options", [])]
    tasks = [o["value"] for o in vals.get("blk_task", {}).get("act_task", {}).get("selected_options", [])]
    raw_q = vals.get("blk_query", {}).get("act_query", {}).get("value", "").strip()

    tag_parts = []
    if usages:
        tag_parts.append("용도:{0}".format("/".join(usages)))
    if methods:
        tag_parts.append("공법:{0}".format("/".join(methods)))
    if discs:
        tag_parts.append("공종:{0}".format("/".join(discs)))
    if tasks:
        tag_parts.append("업무:{0}".format("/".join(tasks)))

    applied_filter_str = " | ".join(tag_parts) if tag_parts else "전체 분류"
    prefix = "{0} 관련 사내 기준, 수행 사례 및 산출물 파일을 신입사원도 이해하기 쉽게 설명해줘. ".format(applied_filter_str) if tag_parts else ""
    synthesized_query = "{0}{1}".format(prefix, raw_q).strip()

    meta_raw = view.get("private_metadata") or ""
    user_id = body.get("user", {}).get("id", "")
    user_name = body.get("user", {}).get("username") or body.get("user", {}).get("name", "")
    req_disp = resolve_slack_user_display(client, user_id, fallback_name=user_name)
    channel_id = user_id
    chan_disp = "Slack_Modal"

    try:
        meta_dict = json.loads(meta_raw)
        channel_id = meta_dict.get("channel_id") or user_id
        chan_disp = meta_dict.get("channel_display") or resolve_slack_channel_display(client, channel_id, user_display=req_disp)
        req_disp = meta_dict.get("requester_display") or req_disp
    except Exception:
        if meta_raw:
            channel_id = meta_raw
            chan_disp = resolve_slack_channel_display(client, channel_id, user_display=req_disp)

    res = client.chat_postMessage(
        channel=channel_id,
        text="*질문 분석 및 사내 서버 자료 고속 탐색 중입니다... (약 5~8초 소요)*\n> *요청 내용:* {0}".format(raw_q or synthesized_query)
    )
    status_ts = res.get("ts")

    t = threading.Thread(
        target=run_async_qa_pipeline,
        args=(
            client,
            channel_id,
            status_ts,
            synthesized_query,
            None,
            chan_disp,
            req_disp,
            "AI 자동 통합 검색",
            applied_filter_str,
            raw_q or synthesized_query
        ),
        daemon=True
    )
    t.start()


@app.event("app_mention")
def handle_app_mention(event, client):
    channel_id = event.get("channel")
    user_id = event.get("user")
    raw_text = re.sub(r"<@[^>]+>", "", event.get("text", "")).strip()
    if not raw_text:
        raw_text = "비아이엠팩토리 사내 BIM 표준 지침과 주요 프로젝트 산출물 현황을 요약해줘."

    req_disp = resolve_slack_user_display(client, user_id)
    chan_disp = resolve_slack_channel_display(client, channel_id, user_display=req_disp)

    res = client.chat_postMessage(
        channel=channel_id,
        text="*질문 분석 및 사내 서버 자료 고속 탐색 중입니다... (약 5~8초 소요)*\n> *요청 내용:* {0}".format(raw_text)
    )
    status_ts = res.get("ts")
    t = threading.Thread(
        target=run_async_qa_pipeline,
        args=(client, channel_id, status_ts, raw_text, None, chan_disp, req_disp, "AI 자동 통합 검색", "전체 분류", raw_text),
        daemon=True
    )
    t.start()


@app.event("message")
def handle_direct_message(event, client):
    if event.get("bot_id") or event.get("subtype"):
        return
    if event.get("channel_type") != "im":
        return

    channel_id = event.get("channel")
    user_id = event.get("user")
    user_text = (event.get("text") or "").strip()
    if not user_text:
        return

    req_disp = resolve_slack_user_display(client, user_id)
    chan_disp = resolve_slack_channel_display(client, channel_id, user_display=req_disp)

    res = client.chat_postMessage(
        channel=channel_id,
        text="*질문 분석 및 사내 서버 자료 고속 탐색 중입니다... (약 5~8초 소요)*\n> *요청 내용:* {0}".format(user_text)
    )
    status_ts = res.get("ts")
    t = threading.Thread(
        target=run_async_qa_pipeline,
        args=(client, channel_id, status_ts, user_text, None, chan_disp, req_disp, "AI 자동 통합 검색", "전체 분류", user_text),
        daemon=True
    )
    t.start()


if __name__ == "__main__":
    print("==================================================================")
    print("[BF AI Assistant 슬랙 봇 가동 완료 - 8열 로그 스키마 & 행 높이 고정 반영]")
    print("==================================================================")
    handler = SocketModeHandler(app, SLACK_APP_TOKEN)
    handler.start()
