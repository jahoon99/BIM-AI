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
    generate_revit_setup_script,
    warm_up_embeddings,
    extract_one_line_conclusion,
    log_answer_feedback
)
from backend import answer_log
from backend import file_delivery
from backend.bim_agent import _get_fast_file_path_map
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


_ANSWER_HEADER_RE = re.compile(r"^\*\[BF AI (?:실무 가이드 )?답변[^\]]*\]\*\s*\n(?:> [^\n]*\n)?\s*", re.MULTILINE)
_SKIP_BOT_PREFIXES = ("*사내 자료를 찾고", "*[사내 서버 참조", "*[상세 리포트", "*[안내]", "*[오류 안내]", "이 답변이 도움이",
                      "📎", "*[첨부")
HISTORY_MAX_MESSAGES = 8
DM_MEMORY_SECONDS = 30 * 60
_HISTORY_WARNED = set()


def _history_from_messages(messages, current_ts):
    """슬랙 메시지 목록을 AI가 읽는 대화 기록(role/content)으로 바꾼다."""
    history = []
    for m in messages:
        if m.get("ts") == current_ts:
            continue
        text = (m.get("text") or "").strip()
        if not text or m.get("subtype") in ("channel_join", "bot_add"):
            continue
        if m.get("bot_id"):
            if text.startswith(_SKIP_BOT_PREFIXES) or "답변 작성 중..." in text[:60]:
                continue
            text = _ANSWER_HEADER_RE.sub("", text, count=1)
            history.append({"role": "assistant", "content": text[:1500]})
        else:
            history.append({"role": "user", "content": re.sub(r"<@[^>]+>", "", text).strip()[:500]})
    return history[-HISTORY_MAX_MESSAGES:]


def fetch_conversation_history(client, channel_id, thread_ts=None, current_ts=None):
    """
    이어 묻기용 앞 대화.
    - 스레드 안 질문: 그 스레드의 이전 메시지
    - DM(스레드 밖): 최근 30분 안의 DM 대화
    슬랙 앱 권한(channels:history 등)이 없으면 빈 기록으로 계속한다.
    """
    try:
        if thread_ts:
            res = client.conversations_replies(channel=channel_id, ts=thread_ts, limit=40)
            return _history_from_messages(res.get("messages", []), current_ts)
        if channel_id and channel_id.startswith("D"):
            oldest = "{0:.6f}".format(float(current_ts or 0) - DM_MEMORY_SECONDS) if current_ts else None
            kwargs = {"channel": channel_id, "limit": 12}
            if oldest:
                kwargs["oldest"] = oldest
            res = client.conversations_history(**kwargs)
            msgs = [m for m in reversed(res.get("messages", [])) if not m.get("thread_ts") or m.get("thread_ts") == m.get("ts")]
            return _history_from_messages(msgs, current_ts)
    except Exception as e:
        key = str(e)[:60]
        if key not in _HISTORY_WARNED:
            _HISTORY_WARNED.add(key)
            print("[이전 대화 불러오기 생략] 슬랙 앱에 대화 읽기 권한이 없을 수 있습니다:", str(e)[:200])
    return []


def _feedback_blocks(user_query, ai_answer, answer_id=""):
    # 답변 전문·참조 문서는 logs/answer_log.jsonl에 답변ID로 남기고, 버튼에는 ID와 짧은 요약만 싣는다
    payload = json.dumps({"id": answer_id or "", "q": (user_query or "")[:300],
                          "a": extract_one_line_conclusion(ai_answer)[:300]}, ensure_ascii=False)
    return [
        {"type": "section", "text": {"type": "mrkdwn", "text": "이 답변이 도움이 되었나요? 눌러 주시면 개선에 반영합니다."}},
        {"type": "actions", "block_id": "bf_feedback", "elements": [
            {"type": "button", "action_id": "bf_feedback_good", "text": {"type": "plain_text", "text": "👍 도움 됨"},
             "value": payload[:1990]},
            {"type": "button", "action_id": "bf_feedback_bad", "text": {"type": "plain_text", "text": "👎 부족함"},
             "value": payload[:1990]},
        ]},
    ]


def convert_md_to_slack_mrkdwn(md_text):
    text = md_text or ""
    text = re.sub(r'^#{1,4}\s*(.+)$', r'*\1*', text, flags=re.MULTILINE)
    text = re.sub(r'\*\*(.+?)\*\*', r'*\1*', text)
    # 슬랙은 마크다운 글머리표를 그대로 보여 주므로 '• '로 바꾼다
    text = re.sub(r'^(\s*)[-*]\s+(?=\S)', lambda m: m.group(1) + "• ", text, flags=re.MULTILINE)
    return text.strip()


def _env_mb(key, default):
    try:
        return float(os.getenv(key, "") or default)
    except ValueError:
        return float(default)


# 슬랙 파일 한 개 한도는 1GB지만, 봇이 개인 PC에서 NAS 파일을 올리므로 기본은 파일당 100MB, 한 답변 300MB까지만 첨부한다.
ATTACH_MAX_FILE_MB = _env_mb("SLACK_ATTACH_MAX_MB", 100)
ATTACH_MAX_TOTAL_MB = _env_mb("SLACK_ATTACH_TOTAL_MB", 300)


def attach_requested_files(client, channel_id, thread_ts, names, query, answer, manual_ctx="", file_ctx=""):
    """AI가 고른 파일을 실제로 슬랙에 올린다. 너무 크면 서버 경로를 안내한다."""
    wants = file_delivery.wants_files(query)
    if not wants:
        return
    file_map = _get_fast_file_path_map()
    ctx_paths = file_delivery.paths_in_context(file_ctx, manual_ctx)
    files = file_delivery.resolve_files(names, ctx_paths, file_map, limit=SLACK_MAX_ATTACH_FILES)
    if not files:
        # AI가 첨부 줄을 빠뜨렸으면 답변 본문에 이름이 나온 파일로 대신한다
        files = find_referenced_server_files(answer, max_files=3)
    if not files:
        client.chat_postMessage(channel=channel_id, thread_ts=thread_ts,
                                text="📎 요청하신 파일을 사내 서버에서 찾지 못해 첨부하지 못했습니다. 파일명이나 프로젝트명을 알려 주시면 다시 찾아볼게요.")
        return

    upload, too_big = file_delivery.plan_uploads(files, ATTACH_MAX_FILE_MB, ATTACH_MAX_TOTAL_MB)
    failed = []
    if upload:
        try:
            client.files_upload_v2(
                channel=channel_id,
                thread_ts=thread_ts,
                file_uploads=[{"file": p, "filename": n, "title": n} for n, p, _ in upload],
                initial_comment="📎 요청하신 파일 {0}개입니다.".format(len(upload)),
            )
        except Exception as e:
            print("[파일 묶음 첨부 실패, 하나씩 다시 시도]:", str(e)[:200])
            for n, p, mb in upload:
                try:
                    client.files_upload_v2(channel=channel_id, thread_ts=thread_ts, file=p, filename=n, title=n)
                except Exception as e2:
                    print("[파일 첨부 실패]:", n, str(e2)[:200])
                    failed.append((n, p, mb))
    rest = too_big + failed
    if rest:
        lines = ["📎 아래 파일은 {0}슬랙에 올리지 못했습니다. 사내 서버에서 열어 주세요.".format(
            "용량이 커서 " if too_big and not failed else "")]
        for n, p, mb in rest:
            lines.append("• {0} ({1:,.0f}MB)\n`{2}`".format(n, mb, p))
        client.chat_postMessage(channel=channel_id, thread_ts=thread_ts, text="\n".join(lines))


SLACK_MAX_ATTACH_FILES = int(_env_mb("SLACK_MAX_ATTACH", 4))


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


def post_answer_to_main_channel(client, channel_id, status_ts, user_query, ai_answer, manual_ctx="", thread_ts=None,
                                answer_id="", file_ctx="", attach_names=None):
    slack_formatted = convert_md_to_slack_mrkdwn(ai_answer)
    chunks = split_text_for_slack(slack_formatted, max_len=2600)
    total_c = len(chunks)

    first_header = "*[BF AI 답변{0}]*\n> {1}\n\n".format(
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
            client.chat_postMessage(channel=channel_id, thread_ts=thread_ts, text=first_body)
    else:
        client.chat_postMessage(channel=channel_id, thread_ts=thread_ts, text=first_body)

    for idx in range(1, total_c):
        part_text = "*[BF AI 답변 ({0}/{1})]*\n\n{2}".format(idx + 1, total_c, chunks[idx])
        try:
            client.chat_postMessage(channel=channel_id, thread_ts=thread_ts, text=part_text)
        except Exception:
            pass

    # 예전처럼 요청한 원본 파일은 실제로 첨부한다(파일을 달라는 질문일 때만, AI가 고른 것만).
    try:
        attach_requested_files(client, channel_id, thread_ts, attach_names or [], user_query, ai_answer,
                               manual_ctx=manual_ctx, file_ctx=file_ctx)
    except Exception as e:
        print("[파일 첨부 단계 실패]:", str(e)[:200])

    try:
        client.chat_postMessage(channel=channel_id, thread_ts=thread_ts, text="이 답변이 도움이 되었나요?",
                                blocks=_feedback_blocks(user_query, ai_answer, answer_id))
    except Exception as e:
        print("[피드백 버튼 표시 실패]:", str(e)[:200])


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
    raw_user_query=None,
    thread_ts=None,
    chat_history=None
):
    shown_query = (raw_user_query or synthesized_query)[:180]

    def show_partial(partial_text):
        # 답변이 만들어지는 대로 상태 메시지를 갱신해 바로 읽을 수 있게 한다.
        if not status_ts or not partial_text:
            return
        body = convert_md_to_slack_mrkdwn(file_delivery.split_attachment_line(partial_text)[0])
        if len(body) > 2600:
            body = body[-2600:]
        client.chat_update(
            channel=channel_id,
            ts=status_ts,
            text="*[BF AI 답변 작성 중...]*\n> {0}\n\n{1}".format(shown_query, body)
        )

    try:
        raw_ans, m_ctx, f_ctx = get_ai_response(
            synthesized_query,
            return_context=True,
            target_manuals=target_manuals,
            channel=channel_display,
            requester=requester_display,
            task_type=task_type,
            applied_filter=applied_filter,
            raw_user_query=raw_user_query if raw_user_query else synthesized_query,
            on_partial=show_partial,
            chat_history=chat_history,
            answer_style="slack"
        )
        ans, attach_names = file_delivery.split_attachment_line(raw_ans)
        answer_id = answer_log.record_answer(raw_user_query or synthesized_query, ans,
                                             answer_log.context_sources(m_ctx),
                                             channel=channel_display, requester=requester_display)
        post_answer_to_main_channel(client, channel_id, status_ts, raw_user_query or synthesized_query, ans,
                                    manual_ctx=m_ctx, thread_ts=thread_ts, answer_id=answer_id,
                                    file_ctx=f_ctx, attach_names=attach_names)
    except Exception as e:
        if re.search(r"503|UNAVAILABLE|429|RESOURCE_EXHAUSTED|timed out|read operation", str(e), re.IGNORECASE):
            err_txt = "*[안내]* 지금 AI 모델 사용량이 많아 답변을 만들지 못했습니다. 1~2분 뒤 다시 질문해 주세요."
        else:
            err_txt = "*[오류 안내]* 질문 처리 중 예외가 발생했습니다: `{0}`".format(str(e)[:300])
        if status_ts:
            try:
                client.chat_update(channel=channel_id, ts=status_ts, text=err_txt)
                return
            except Exception:
                pass
        client.chat_postMessage(channel=channel_id, thread_ts=thread_ts, text=err_txt)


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
            text="*사내 자료를 찾고 있습니다. 답변이 작성되는 대로 이 메시지에 바로 표시됩니다.*\n> *요청 내용:* {0}".format(text_arg)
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
        text="*사내 자료를 찾고 있습니다. 답변이 작성되는 대로 이 메시지에 바로 표시됩니다.*\n> *요청 내용:* {0}".format(raw_q or synthesized_query)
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

    # 답변은 질문한 메시지의 스레드에 단다. 이미 스레드 안에서 물었다면 그 스레드의 앞 대화를 기억한다.
    thread_ts = event.get("thread_ts") or event.get("ts")
    history = fetch_conversation_history(client, channel_id, event.get("thread_ts"), event.get("ts")) if event.get("thread_ts") else []

    res = client.chat_postMessage(
        channel=channel_id,
        thread_ts=thread_ts,
        text="*사내 자료를 찾고 있습니다. 답변이 작성되는 대로 이 메시지에 바로 표시됩니다.*\n> *요청 내용:* {0}".format(raw_text)
    )
    status_ts = res.get("ts")
    t = threading.Thread(
        target=run_async_qa_pipeline,
        args=(client, channel_id, status_ts, raw_text, None, chan_disp, req_disp, "AI 자동 통합 검색", "전체 분류", raw_text),
        kwargs={"thread_ts": thread_ts, "chat_history": history},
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

    # DM은 스레드 안에서 물으면 그 스레드에, 아니면 대화창에 바로 답하고 최근 30분 대화를 기억한다.
    thread_ts = event.get("thread_ts")
    history = fetch_conversation_history(client, channel_id, thread_ts, event.get("ts"))

    res = client.chat_postMessage(
        channel=channel_id,
        thread_ts=thread_ts,
        text="*사내 자료를 찾고 있습니다. 답변이 작성되는 대로 이 메시지에 바로 표시됩니다.*\n> *요청 내용:* {0}".format(user_text)
    )
    status_ts = res.get("ts")
    t = threading.Thread(
        target=run_async_qa_pipeline,
        args=(client, channel_id, status_ts, user_text, None, chan_disp, req_disp, "AI 자동 통합 검색", "전체 분류", user_text),
        kwargs={"thread_ts": thread_ts, "chat_history": history},
        daemon=True
    )
    t.start()


def _save_feedback(rating, payload, req_disp, chan_disp):
    """👍/👎를 시트·CSV(요약)와 logs/feedback_cases.jsonl(답변 전문·참조 문서)에 남긴다."""
    answer_id = payload.get("id", "")
    rec = answer_log.find_answer(answer_id) or {}
    question = rec.get("question") or payload.get("q", "")
    sources = rec.get("sources") or []
    answer_log.record_feedback(rating, answer_id, question, rec.get("answer") or payload.get("a", ""), sources,
                               requester=req_disp, channel=chan_disp)
    log_answer_feedback(rating, question, payload.get("a", ""), req_disp, chan_disp,
                        sources=sources, answer_id=answer_id)


def _handle_feedback(ack, body, client, rating):
    ack()
    action = (body.get("actions") or [{}])[0]
    try:
        payload = json.loads(action.get("value") or "{}")
    except Exception:
        payload = {}
    user = body.get("user", {})
    channel_id = (body.get("channel") or {}).get("id", "")
    req_disp = resolve_slack_user_display(client, user.get("id"), fallback_name=user.get("username") or user.get("name", ""))
    chan_disp = resolve_slack_channel_display(client, channel_id, user_display=req_disp)
    threading.Thread(
        target=_save_feedback,
        args=(rating, payload, req_disp, chan_disp),
        daemon=True
    ).start()
    msg = body.get("message") or {}
    done = "{0} {1}님 의견 감사합니다.{2}".format(
        "👍" if rating == "good" else "👎", req_disp.split(" (")[0],
        "" if rating == "good" else " 부족한 점을 이 스레드에 저를 멘션해서 남겨 주시면 다시 찾아볼게요.")
    try:
        client.chat_update(channel=channel_id, ts=msg.get("ts"), text=done,
                           blocks=[{"type": "section", "text": {"type": "mrkdwn", "text": done}}])
    except Exception as e:
        print("[피드백 메시지 갱신 실패]:", str(e)[:200])


@app.action("bf_feedback_good")
def handle_feedback_good(ack, body, client):
    _handle_feedback(ack, body, client, "good")


@app.action("bf_feedback_bad")
def handle_feedback_bad(ack, body, client):
    _handle_feedback(ack, body, client, "bad")


if __name__ == "__main__":
    print("==================================================================")
    print("[BF AI Assistant 슬랙 봇 가동 완료 - 8열 로그 스키마 & 행 높이 고정 반영]")
    print("==================================================================")
    warm_up_embeddings()
    handler = SocketModeHandler(app, SLACK_APP_TOKEN)
    handler.start()
