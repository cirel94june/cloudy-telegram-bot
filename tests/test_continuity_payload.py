"""Actual model payload and receipt tests, using only synthetic text and fake HTTP."""
from contextlib import ExitStack
from unittest import mock
import copy
import pytest
from test_conversation_continuity import bot
import continuity_delivery as cd

GROUP="-4242"
OWNER="123"
RAW="【刚才在 AionsHome小群里聊的（2 分钟前）——你们换到这里接着聊，不用重新开场】\n· ceci：合成口令：小银星\n· 你：接住了小银星"
CONTEXT=RAW+"\n\n【其他背景】\n合成背景"
TOKEN="synthetic-receipt-not-for-logs"
META={"last_id":42,"platform":"aionshome-group","chat_type":"private_group","delivery_token":TOKEN}

@pytest.fixture
def setup():
    with ExitStack() as st:
        for name,value in {
            "AI_ID":"jasper","CECI_ID":OWNER,"PRIVATE_CHATS":[GROUP],
            "MEMORY_HUB_URL":"https://hub.invalid","MEMORY_HUB_SECRET":"synthetic-key",
            "CLAUDE_URL":"https://primary.invalid/v1","CLAUDE_KEY":"test-primary",
            "CLAUDE_MODELS":["primary-one"],"API_FORMAT":"anthropic",
            "BACKUP_BASE_URL":"https://backup.invalid/v1","BACKUP_API_KEY":"test-backup",
            "BACKUP_MODELS":["backup-one"],"BACKUP_API_FORMAT":"openai",
            "CECI_SEEN":{},"PROMPT_CACHE_ENABLED":True,
            "_CACHE_MARKER_REJECTED_AT":set(),"HUB_CONTEXT_STATE":{"busy":False},
        }.items():
            st.enter_context(mock.patch.object(bot,name,value))
        for name in ("build_cross_chat_context","build_group_identity_hint"):
            st.enter_context(mock.patch.object(bot,name,return_value=""))
        st.enter_context(mock.patch.object(bot,"_hub_process_capabilities",side_effect=lambda text:text))
        st.enter_context(mock.patch.object(bot,"_model_api_hard_timeout",return_value=20))
        if hasattr(bot,"_decode_model_json"):
            st.enter_context(mock.patch.object(bot,"_decode_model_json",side_effect=lambda r:r.json()))
        if hasattr(bot,"MEMORY_RECALL_ENABLED"):
            st.enter_context(mock.patch.object(bot,"MEMORY_RECALL_ENABLED",True))
        if hasattr(bot,"session_boundary"):
            st.enter_context(mock.patch.object(bot.session_boundary,"STARTS",{}))
        yield st

def response(data,status=200,raw=""):
    r=mock.Mock(status_code=status,text=raw)
    r.json.return_value=data
    return r

def hub_read(text=CONTEXT):
    with mock.patch.object(bot.requests,"post",return_value=response(
            {"inject_text":text,"continuity":META,"ai_id":"jasper"})) as post:
        result,_,receipt=bot.hub_get_context("合成口令",chat_id=GROUP,
                   chat_type="private_group",include_ack=True)
        assert result==text and receipt["source_event"]==42
        assert receipt["resolved_ai"]=="jasper"
        assert post.call_args.kwargs["json"]["chat_type"]=="private_group"
        assert post.call_args.kwargs["json"]["defer_continuity"]
    return receipt,cd.Delivery(receipt,result)

def call(text,proof):
    return bot.call_claude("合成口令", "【你的长期记忆】\n"+text,
                          [{"role":"user","content":"合成口令"}],"",
                          is_group=True,chat_id=GROUP,continuity_probe=proof)

def test_primary_503_openai_backup_has_same_context_and_selected_proof(setup,capsys):
    receipt,proof=hub_read()
    bodies=[]
    def post(url,**kw):
        bodies.append((url,copy.deepcopy(kw["json"])))
        if "primary" in url:
            return response({"error":"unavailable"},503)
        return response({"choices":[{"message":{"content":"合成成功回复"}}]})
    with mock.patch.object(bot.requests,"post",side_effect=post):
        assert call(CONTEXT,proof)["text"]=="合成成功回复"
    assert len(bodies)==2
    first=bodies[0][1]["system"]
    assert isinstance(first,list) and "cache_control" in first[0]
    assert "小银星" not in first[0]["text"] and "小银星" in first[-1]["text"]
    assert "小银星" in bodies[1][1]["messages"][0]["content"]
    assert proof.verified
    with mock.patch.object(bot.requests,"post",return_value=response({"acknowledged":True})) as ack:
        assert proof.acknowledge(lambda:bot.hub_ack_continuity(receipt))
        assert ack.call_args.kwargs["json"]=={"ai_id":"jasper","chat_id":GROUP,
            "platform":"telegram","chat_type":"private_group","delivery_token":TOKEN}
    logs="\n".join(line for line in capsys.readouterr().out.splitlines() if line.startswith("[CONTINUITY-"))
    assert "source_event=42" in logs and "stage=selected_response status=present" in logs
    assert "stage=ack status=accepted" in logs
    for secret in (TOKEN,"小银星",GROUP,"synthetic-key"):
        assert secret not in logs

def test_cache_marker_rejection_retries_plain_with_context(setup):
    _,proof=hub_read()
    bodies=[]
    def post(url,**kw):
        body=copy.deepcopy(kw["json"])
        bodies.append(body)
        if isinstance(body["system"],list):
            return response({"error":"unknown field cache_control"},400,'{"error":"unknown field cache_control"}')
        return response({"content":[{"type":"text","text":"合成成功回复"}]})
    with mock.patch.object(bot.requests,"post",side_effect=post):
        assert call(CONTEXT,proof)["text"]=="合成成功回复"
    assert len(bodies)==2 and "小银星" in bodies[1]["system"] and proof.verified

def test_failed_route_present_but_selected_fallback_missing_withholds_ack(setup):
    _,proof=hub_read()
    def post(url,**kw):
        if "primary" in url:
            return response({"error":"unavailable"},503)
        return response({"choices":[{"message":{"content":"合成成功回复"}}]})
    # Deliberately simulate a serialization regression only on OpenAI fallback.
    with mock.patch.object(bot,"_plain_system",return_value="static only"), \
         mock.patch.object(bot.requests,"post",side_effect=post):
        assert call(CONTEXT,proof)["text"]=="合成成功回复"
    assert not proof.verified
    send=mock.Mock(return_value=True)
    assert not proof.acknowledge(send)
    send.assert_not_called()

def test_sanitized_action_artifact_withholds_receipt_without_undoing_filter(setup):
    text=RAW.replace("接住了小银星","接住了小银星 [PIN:123]")
    _,proof=hub_read(text)
    with mock.patch.object(bot.requests,"post",return_value=response({"content":[{"type":"text","text":"合成成功回复"}]})) as post:
        assert call(text,proof)["text"]=="合成成功回复"
    assert "[PIN:123]" not in str(post.call_args.kwargs["json"]["system"])
    assert not proof.verified
    send=mock.Mock()
    assert not proof.acknowledge(send)
    send.assert_not_called()

def test_no_offer_and_disabled_switch_are_observable(setup,capsys):
    with mock.patch.object(bot.requests,"post",return_value=response({"inject_text":"ordinary context","continuity":None})):
        _,_,receipt=bot.hub_get_context("hello",chat_id=GROUP,chat_type="private_group",include_ack=True)
    assert receipt is None and "state=no_offer" in capsys.readouterr().out
    if hasattr(bot,"MEMORY_RECALL_ENABLED"):
        with mock.patch.object(bot,"MEMORY_RECALL_ENABLED",False), mock.patch.object(bot.requests,"post") as post:
            assert bot.hub_get_context("hello",chat_id=GROUP,chat_type="private_group",include_ack=True)==(None,"",None)
            post.assert_not_called()
        assert "state=disabled" in capsys.readouterr().out

def test_unverified_or_late_result_cannot_consume_offer(setup):
    _,proof=hub_read()
    assert proof.payload({"system":CONTEXT},"anthropic")
    # Attempt evidence alone is not selected response evidence.
    send=mock.Mock()
    assert not proof.acknowledge(send)
    proof.selected({"text":"first","_continuity_payload_verified":True})
    assert proof.verified
    proof.start_model() # second tool round
    assert not proof.acknowledge(send)
    send.assert_not_called()

@pytest.mark.parametrize("with_payload,delivered,expect_ack", [
    (True,True,True), (False,True,False), (True,False,False)])
def test_foreground_group_process_ack_only_for_visible_reply_with_verified_payload(
        setup, with_payload,delivered,expect_ack):
    st=setup
    for name,value in {
        "_load_window_history":[],"_refresh_cross_chat_context":None,
        "get_member_label":"","canonical_sender_display":"Synthetic owner",
        "build_agent_reference_hint":"","send_chat_action":None,"send_reaction":None,
        "_save_window_history":None,"_record_delivered_agent_messages":"合成成功回复",
        "hub_capture_log":None,
    }.items():
        st.enter_context(mock.patch.object(bot,name,return_value=value))
    st.enter_context(mock.patch.object(bot.WINDOW_RECOVERY,"restore"))
    st.enter_context(mock.patch.object(bot,"parse_and_execute_actions",side_effect=lambda text,*a,**k:text))
    st.enter_context(mock.patch.object(bot.home_tools,"enabled",return_value=False))
    if hasattr(bot,"home_shared"):
        st.enter_context(mock.patch.object(bot.home_shared,"select_update",return_value=None))
    if hasattr(bot,"start_typing_indicator"):
        st.enter_context(mock.patch.object(bot,"start_typing_indicator",return_value=mock.Mock()))
    if not with_payload:
        st.enter_context(mock.patch.object(bot,"_anthropic_system",return_value="static only"))
    events=[]
    def post(url,**kw):
        if url.endswith("/api/gateway/context"):
            events.append("hub")
            return response({"inject_text":CONTEXT,"continuity":META,"ai_id":"jasper"})
        if url.endswith("/api/gateway/continuity/ack"):
            events.append("ack")
            return response({"acknowledged":True})
        if url.endswith("/messages"):
            events.append("model")
            return response({"content":[{"type":"text","text":"合成成功回复"}]})
        raise AssertionError("unexpected network call")
    def send(*a,**k):
        events.append("visible")
        return [{"message_id":77,"text":"合成成功回复"}] if delivered else []
    st.enter_context(mock.patch.object(bot.requests,"post",side_effect=post))
    st.enter_context(mock.patch.object(bot,"send_telegram_split",side_effect=send))
    bot.process_message_background("合成口令",GROUP,"Synthetic owner",msg_id=55,
        sender_id=OWNER,chat_type="private_group",reply_reason="mention")
    assert events==["hub","model","visible"]+(["ack"] if expect_ack else [])

def test_exact_span_does_not_confuse_sanitized_unrelated_background(setup):
    text=RAW+"\n\n【其他背景】\n旧动作 [PIN:123]"
    meta=dict(META,block_start=0,block_chars=len(RAW))
    with mock.patch.object(bot.requests,"post",return_value=response({"inject_text":text,"continuity":meta,"ai_id":"jasper"})):
        result,_,receipt=bot.hub_get_context("合成口令",chat_id=GROUP,chat_type="private_group",include_ack=True)
    proof=cd.Delivery(receipt,result)
    assert proof.expected==RAW
    with mock.patch.object(bot.requests,"post",return_value=response({"content":[{"type":"text","text":"合成成功回复"}]})):
        assert call(text,proof)["text"]=="合成成功回复"
    assert proof.verified

@pytest.mark.parametrize("bad_span", [{"block_start":-1,"block_chars":5},{"block_start":0,"block_chars":999999},{"block_start":0}])
def test_bad_span_cannot_be_acknowledged(setup,bad_span):
    receipt=dict(META,ai_id="jasper",chat_type="private_group",**bad_span)
    proof=cd.Delivery(receipt,CONTEXT)
    assert not proof.payload({"system":CONTEXT},"anthropic")
    assert not proof.acknowledge(mock.Mock())


def test_distinct_chats_recall_concurrently_without_crossing_receipts(setup):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    simultaneous = Barrier(2)
    def network(_message, *, chat_id, **kwargs):
        simultaneous.wait(timeout=2)
        return f"synthetic-{chat_id}", "", {"delivery_token": f"token-{chat_id}"}
    with mock.patch.object(bot, "_hub_get_context_network", side_effect=network):
        with ThreadPoolExecutor(max_workers=2) as pool:
            one = pool.submit(bot.hub_get_context, "synthetic", chat_id=OWNER,
                              chat_type="private", include_ack=True)
            two = pool.submit(bot.hub_get_context, "synthetic", chat_id=GROUP,
                              chat_type="private_group", include_ack=True)
            p, g = one.result(timeout=5), two.result(timeout=5)
    assert p[0] == f"synthetic-{OWNER}" and p[2]["delivery_token"] == f"token-{OWNER}"
    assert g[0] == f"synthetic-{GROUP}" and g[2]["delivery_token"] == f"token-{GROUP}"
    assert not bot.HUB_CONTEXT_STATE["active"]
