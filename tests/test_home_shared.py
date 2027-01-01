import json
from unittest import mock
import pytest
import home_shared as h
from test_conversation_continuity import bot

ENV={"AIONSHOME_URL":"https://home.invalid","AIONSHOME_OUTING_KEY":"o"*40,
     "CF_ACCESS_CLIENT_ID":"fixture-id","CF_ACCESS_CLIENT_SECRET":"fixture-secret",
     "AIONSHOME_TG_SHARED_KEY":"s"*40,"AIONSHOME_TG_SHARED_PRIVATE":"1"}

def selection(**changes):
    transport=changes.pop("transport",None)
    if transport is None:
        transport=lambda url,wire,headers,deadline:(200,b'{"ok":true,"private_enabled":true}')
    return h.select_update(**{"owner_id":"1234","chat_id":"1234","sender_id":"1234",
        "chat_kind":"private","message_id":5678,"sender_is_bot":False,
        "transport":transport,**changes})

def test_mode_and_owner_scope(monkeypatch):
    for k,v in ENV.items():monkeypatch.setenv(k,v)
    monkeypatch.delenv("AIONSHOME_TG_SHARED_PRIVATE",raising=False)
    assert selection() is None
    monkeypatch.setenv("AIONSHOME_TG_SHARED_PRIVATE","1")
    assert selection()["message_id"]=="5678"
    assert selection(chat_kind="big_group",chat_id="-1234") is None
    assert selection(chat_id="9999",sender_id="9999") is None
    for changes in ({"sender_id":"9999"},{"message_id":None},{"sender_is_bot":True},{"owner_id":""}):
        with pytest.raises(h.Refused):selection(**changes)


def test_home_private_switch_is_polled_and_controls_legacy_fallback(monkeypatch):
    for k,v in ENV.items():monkeypatch.setenv(k,v)
    calls=[]
    def off(url,wire,headers,deadline):
        calls.append((url,wire,headers))
        return 200,b'{"ok":true,"private_enabled":false}'
    assert h.select_update(owner_id="1234",chat_id="1234",sender_id="1234",
        chat_kind="private",message_id=5678,transport=off) is None
    assert len(calls)==1
    assert calls[0][0]=="https://home.invalid/api/outing/tg-shared-status"
    assert calls[0][1]==b"{}"
    assert calls[0][2]["X-AH-Shared-Key"]==ENV["AIONSHOME_TG_SHARED_KEY"]

    calls.clear()
    def on(url,wire,headers,deadline):
        calls.append(url)
        return 200,b'{"ok":true,"private_enabled":true}'
    assert h.select_update(owner_id="1234",chat_id="1234",sender_id="1234",
        chat_kind="private",message_id=5678,transport=on)["message_id"]=="5678"
    assert calls==["https://home.invalid/api/outing/tg-shared-status"]


@pytest.mark.parametrize("status,raw",[
    (403,b'{"detail":"shared_disabled"}'),
    (200,b'{"ok":false,"private_enabled":true}'),
    (200,b'{"ok":true,"private_enabled":"true"}'),
    (200,b'not-json'),
])
def test_uncertain_home_private_switch_fails_closed(monkeypatch,status,raw):
    for k,v in ENV.items():monkeypatch.setenv(k,v)
    transport=mock.Mock(return_value=(status,raw))
    with pytest.raises(h.Refused,match="开关状态未确认"):
        selection(transport=transport)
    assert transport.call_count==1

def test_client_posts_only_stable_identity_and_context(monkeypatch):
    for k,v in ENV.items():monkeypatch.setenv(k,v)
    calls=[]
    def transport(url,wire,headers,deadline):
        calls.append((url,json.loads(wire),headers))
        return 200,json.dumps({"ok":True,"model_key":"home-model","text":"hello"}).encode()
    assert h.generate(selection(),[{"role":"user","content":"hi"}],transport=transport)=={"text":"hello","cot":""}
    assert len(calls)==1
    url,body,headers=calls[0]
    assert url=="https://home.invalid/api/outing/tg-shared-execute"
    assert body=={"chat_kind":"private","chat_id":"1234","sender_id":"1234","message_id":"5678","messages":[{"role":"user","content":"hi"}]}
    assert headers["X-AH-Shared-Key"]=="s"*40
    assert "model" not in body and "key" not in body

@pytest.mark.parametrize("status,body",[(302,{}),(409,{"detail":"duplicate_request"}),(429,{"detail":"rate_limit"}),(502,{"detail":"payment_required"}),(200,{"ok":False}),(400,{"detail":[{"msg":"invalid"}]})])
def test_failure_never_retries(monkeypatch,status,body):
    for k,v in ENV.items():monkeypatch.setenv(k,v)
    transport=mock.Mock(return_value=(status,json.dumps(body).encode()))
    with pytest.raises(h.Refused):
        h.generate(selection(),[{"role":"user","content":"hi"}],transport=transport)
    assert transport.call_count==1

def test_missing_secret_insecure_address_and_media_refused(monkeypatch):
    for k,v in ENV.items():monkeypatch.setenv(k,v)
    transport=mock.Mock()
    for url in ("http://home.invalid","https://foo@home.invalid","https://home.invalid/path","https://home.invalid:8443"):
        monkeypatch.setenv("AIONSHOME_URL",url)
        with pytest.raises(h.Refused):h.generate(selection(),[{"role":"user","content":"hi"}],transport=transport)
    monkeypatch.setenv("AIONSHOME_URL",ENV["AIONSHOME_URL"])
    monkeypatch.delenv("AIONSHOME_TG_SHARED_KEY")
    with pytest.raises(h.Refused):h.generate(selection(),[{"role":"user","content":"hi"}],transport=transport)
    with pytest.raises(h.Refused):h.generate(selection(),[{"role":"user","content":[{"type":"image"}]}],transport=transport)
    transport.assert_not_called()

def test_actual_chat_generation_uses_shared_and_not_legacy(monkeypatch):
    for k,v in ENV.items():monkeypatch.setenv(k,v)
    monkeypatch.setattr(bot,"CECI_SEEN",{})
    monkeypatch.setattr(bot,"build_cross_chat_context",lambda *a,**kw:"")
    monkeypatch.setattr(bot,"build_group_identity_hint",lambda *a,**kw:"")
    monkeypatch.setattr(bot,"_hub_process_capabilities",lambda x:x)
    history=[{"role":"user","content":"hi"}]
    with mock.patch.object(h,"generate",return_value={"text":"shared reply","cot":""}) as gen, mock.patch.object(bot.requests,"post") as post:
        reply=bot.call_claude("hi","",history,"",chat_id="1234",shared_update=selection())
        assert reply["text"]=="shared reply"
        assert gen.call_count==1
        assert gen.call_args.args[0]["message_id"]=="5678"
        assert gen.call_args.args[1][0]["role"]=="system"
        post.assert_not_called()
    with mock.patch.object(h,"generate",side_effect=h.Refused("no shared")) as gen, mock.patch.object(bot.requests,"post") as post:
        with pytest.raises(h.Refused,match="no shared"):
            bot.call_claude("hi","",history,"",chat_id="1234",shared_update=selection())
        assert gen.call_count==1
        post.assert_not_called()
    with mock.patch.object(h,"generate") as gen, mock.patch.object(bot.requests,"post") as post:
        with pytest.raises(h.Refused):
            bot.call_claude([{"type":"image"}],"",history,"",chat_id="1234",shared_update=selection())
        gen.assert_not_called()
        post.assert_not_called()

@pytest.mark.parametrize("kind,cid,private",[
    ("small_group","-1234",{"-1234"}),
    ("big_group","-5678",{"-1234"}),
])
def test_group_selection_and_generation_preserve_chat_identity(monkeypatch,kind,cid,private):
    for k,v in ENV.items():monkeypatch.setenv(k,v)
    args=dict(owner_id="1234",chat_id=cid,sender_id="2345",chat_kind=kind,message_id=5678,
              sender_is_bot=True,group_ids={"-1234","-5678"},private_group_ids=private)
    off=mock.Mock(return_value=(200,b'{"ok":true,"group_enabled":false}'))
    assert h.select_update(**args,transport=off) is None
    assert json.loads(off.call_args.args[1])=={"chat_kind":kind}
    on=mock.Mock(return_value=(200,b'{"ok":true,"group_enabled":true}'))
    update=h.select_update(**args,transport=on)
    assert update=={"chat_kind":kind,"chat_id":cid,"sender_id":"2345","message_id":"5678"}
    with mock.patch.object(h,"generate",return_value={"text":"shared reply","cot":""}) as gen, mock.patch.object(bot.requests,"post") as post:
        monkeypatch.setattr(bot,"CECI_SEEN",{})
        monkeypatch.setattr(bot,"build_cross_chat_context",lambda *a,**kw:"")
        monkeypatch.setattr(bot,"build_group_identity_hint",lambda *a,**kw:"")
        monkeypatch.setattr(bot,"_hub_process_capabilities",lambda x:x)
        reply=bot.call_claude("hi","", [{"role":"user","content":"hi"}],"",is_group=True,chat_id=cid,shared_update=update)
        assert reply["text"]=="shared reply"
        gen.assert_called_once()
        assert gen.call_args.args[0]==update
        post.assert_not_called()
    executor=mock.Mock(return_value=(200,b'{"ok":true,"model_key":"home-model","text":"hello"}'))
    assert h.generate(update,[{"role":"user","content":"hi"}],transport=executor)["text"]=="hello"
    assert json.loads(executor.call_args.args[1])["chat_id"]==cid
    no_call=mock.Mock()
    assert h.select_update(**{**args,"group_ids":set()},transport=no_call) is None
    assert h.select_update(**args,group_text=False,transport=no_call) is None
    no_call.assert_not_called()
    with pytest.raises(h.Refused):
        h.select_update(**{**args,"private_group_ids":({cid} if kind=="big_group" else set())},transport=no_call)
    with pytest.raises(h.Refused):
        h.select_update(**args,transport=mock.Mock(return_value=(503,b'{}')))


def test_shared_tool_continuation_receipt_and_no_hidden_tag(monkeypatch):
    for k,v in ENV.items():monkeypatch.setenv(k,v)
    u=selection()
    messages=[{"role":"user","content":"查天气"}]
    calls=[]
    def transport(url,wire,headers,deadline):
        body=json.loads(wire)
        calls.append(body)
        data={"ok":True,"model_key":"route-a","text":"结果 [回家:搜索:天气]"}
        if "phase" not in body:
            data["followup_receipt"]="signed-fixture"
        return 200,json.dumps(data).encode()
    first=h.generate(u,messages,allow_tools=True,transport=transport)
    assert first["text"]=="结果"
    assert first["_home_requests"]==[("search","天气")]
    second=h.generate(u,messages,followup=first["_home_followup"],allow_tools=True,transport=transport)
    assert second=={"text":"结果","cot":""}
    assert calls[1]=={**u,"messages":messages,"phase":"tool_followup",
        "expected_model_key":"route-a","followup_receipt":"signed-fixture"}
    assert "_home_requests" not in h.generate(u,messages,transport=transport)
    with pytest.raises(h.Refused):
        h.generate(u,messages,followup=first["_home_followup"],transport=lambda *a:(
            200,b'{"ok":true,"model_key":"changed","text":"result"}'))


def test_call_claude_shared_tool_plan_not_executed_as_actions(monkeypatch):
    for k,v in ENV.items():monkeypatch.setenv(k,v)
    monkeypatch.setattr(bot,"CECI_SEEN",{})
    monkeypatch.setattr(bot,"build_cross_chat_context",lambda *a,**kw:"")
    monkeypatch.setattr(bot,"build_group_identity_hint",lambda *a,**kw:"")
    caps=mock.Mock(side_effect=AssertionError("intermediate actions"))
    monkeypatch.setattr(bot,"_hub_process_capabilities",caps)
    u=selection()
    fixture={"model_key":"route-a","followup_receipt":"signed-fixture"}
    with mock.patch.object(h,"generate",return_value={"text":"[记住:不要执行]","cot":"",
            "_home_requests":[("search","天气")],"_home_followup":fixture}) as gen, mock.patch.object(bot.requests,"post") as post:
        reply=bot.call_claude("hi","",[{"role":"user","content":"hi"}],"",chat_id=u["chat_id"],shared_update=u)
        assert reply["text"]=="" and reply["_home_followup"]==fixture
        assert gen.call_args.kwargs["allow_tools"] is True
        caps.assert_not_called()
        post.assert_not_called()


def test_configured_public_group_guest_image_can_decline_without_actions(monkeypatch):
    for k,v in ENV.items():monkeypatch.setenv(k,v)
    monkeypatch.setattr(bot,"CECI_SEEN",{})
    monkeypatch.setattr(bot,"build_cross_chat_context",lambda *a,**kw:"")
    monkeypatch.setattr(bot,"build_group_identity_hint",lambda *a,**kw:"")
    u={"chat_kind":"big_group","chat_id":"-5678","sender_id":"2345","message_id":"5678"}
    img=[{"type":"_bot_image","media_type":"image/jpeg","data":"YQ=="},{"type":"text","text":"图"}]
    with mock.patch.object(h,"generate",return_value={"text":'{"interested":false,"basis":"none","reply":""}',"cot":""}) as gen, mock.patch.object(bot.requests,"post") as post:
        reply=bot.call_claude(img,"",[{"role":"user","content":"图"}],"",is_group=True,
                              chat_id=u["chat_id"],shared_update=u,image_reply_optional=True)
        assert reply["text"]=="[SKIP]"
        assert gen.call_args.kwargs["allow_tools"] is False
        assert gen.call_args.args[1][-1]["content"][0]["type"]=="_bot_image"
        post.assert_not_called()
