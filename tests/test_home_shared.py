import json
from unittest import mock
import pytest
import home_shared as h
from test_conversation_continuity import bot

ENV={"AIONSHOME_URL":"https://home.invalid","AIONSHOME_OUTING_KEY":"o"*40,
     "CF_ACCESS_CLIENT_ID":"fixture-id","CF_ACCESS_CLIENT_SECRET":"fixture-secret",
     "AIONSHOME_TG_SHARED_KEY":"s"*40,"AIONSHOME_TG_SHARED_PRIVATE":"1"}

def selection(**changes):
    return h.select_update(**{"owner_id":"1234","chat_id":"1234","sender_id":"1234",
        "chat_kind":"private","message_id":5678,"sender_is_bot":False,**changes})

def test_mode_and_owner_scope(monkeypatch):
    monkeypatch.delenv("AIONSHOME_TG_SHARED_PRIVATE",raising=False)
    assert selection() is None
    monkeypatch.setenv("AIONSHOME_TG_SHARED_PRIVATE","1")
    assert selection()["message_id"]=="5678"
    assert selection(chat_kind="big_group",chat_id="-1234") is None
    assert selection(chat_id="9999",sender_id="9999") is None
    for changes in ({"sender_id":"9999"},{"message_id":None},{"sender_is_bot":True},{"owner_id":""}):
        with pytest.raises(h.Refused):selection(**changes)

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
