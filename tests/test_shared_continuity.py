"""Synthetic Home share handoff. Exercise the merged request path, never a real API."""
from unittest.mock import Mock
import pytest
from test_conversation_continuity import bot
import continuity_delivery as cd
import home_shared

BLOCK="【刚才在 AionsHome 聊的】\n· synthetic marker"
@pytest.mark.parametrize("included",[True,False])
def test_private_share_checks_chosen_system_payload(monkeypatch,included):
    for n in ("build_cross_chat_context","build_group_identity_hint"):
        monkeypatch.setattr(bot,n,lambda *a,**k:"")
    monkeypatch.setattr(bot,"CECI_SEEN",{})
    monkeypatch.setattr(bot,"_hub_process_capabilities",lambda x:x)
    send=Mock(return_value=True)
    relay=Mock(return_value={"text":"visible synthetic reply","cot":""})
    monkeypatch.setattr(home_shared,"generate",relay)
    proof=cd.Delivery({"ai_id":bot.AI_ID,"chat_type":"private","source_event":17},BLOCK)
    body=[{"role":"user","content":"synthetic question"}]
    update=dict(chat_kind="private",chat_id="1234",sender_id="1234",message_id="10")
    bot.call_claude("synthetic",BLOCK if included else "",body,"",chat_id="1234",
                    shared_update=update,continuity_probe=proof)
    sent=relay.call_args.args[1]
    assert (BLOCK in sent[0]["content"]) == included and sent[0]["role"]=="system"
    assert proof.acknowledge(send) == included and send.call_count == int(included)
    with pytest.raises(home_shared.Refused):
        bot.call_claude("synthetic",BLOCK,body,"",chat_id="-7",is_group=True,
                        shared_update=update,continuity_probe=proof)
    assert relay.call_count==1
    assert not proof.acknowledge(send)


@pytest.mark.parametrize("cid,scene",[("1234","private"),("-7","private_group"),("-9","public_group")])
def test_capture_retry_preserves_scope_and_original(monkeypatch,cid,scene):
    monkeypatch.setattr(bot,"MEMORY_HUB_URL","https://offline.invalid")
    monkeypatch.setattr(bot,"MEMORY_HUB_SECRET","synthetic")
    monkeypatch.setattr(bot,"PRIVATE_CHATS",["-7"])
    def receipt(mid):
        r=Mock(status_code=200)
        r.json.return_value={"status":"buffered","raw_event_id":77,"capture_receipt":{
            "version":1,"raw_event_id":77,"event_id":mid,"complete":True}}
        return r
    post=Mock(side_effect=[receipt("other"),receipt("73")])
    monkeypatch.setattr(bot.requests,"post",post)
    text="synthetic "*245
    bot.hub_capture_log(text,"response",cid,message_id="73",sender_id="1234",sender_type="user")
    assert post.call_count==2
    for attempt in post.call_args_list:
        j=attempt.kwargs["json"]
        assert j["message_id"]=="73" and j["chat_type"]==scene and j["chat_id"]==cid
        assert j["ai_id"]==bot.AI_ID and j["user_message"]==text
