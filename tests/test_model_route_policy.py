"""Local route mode regression. All model requests are mocked."""
from unittest import mock
import pytest
from test_conversation_continuity import bot
import model_route_policy as policy

@pytest.fixture
def routes(monkeypatch):
    for name,value in {
        "CLAUDE_URL":"https://primary.invalid/v1","CLAUDE_KEY":"fixture-primary",
        "CLAUDE_MODELS":["first-model","second-model"],"API_FORMAT":"openai",
        "BACKUP_BASE_URL":"https://backup.invalid/v1","BACKUP_API_KEY":"fixture-backup",
        "BACKUP_MODELS":["backup-model"],"BACKUP_API_FORMAT":"openai","CECI_SEEN":{},
    }.items():
        monkeypatch.setattr(bot,name,value)
    monkeypatch.setattr(bot,"build_cross_chat_context",lambda *a,**kw:"")
    monkeypatch.setattr(bot,"build_group_identity_hint",lambda *a,**kw:"")
    monkeypatch.setattr(bot,"_hub_process_capabilities",lambda x:x)
    if hasattr(bot,"_decode_model_json"):
        monkeypatch.setattr(bot,"_decode_model_json",lambda r:r.json())
    monkeypatch.delenv("AIONSHOME_TG_SHARED_PRIVATE",raising=False)

def call():
    return bot.call_claude("hi","",[{"role":"user","content":"hi"}],"",chat_id="1234")

def response(text):
    r=mock.Mock(status_code=200)
    r.json.return_value={"choices":[{"message":{"content":text},"finish_reason":"stop"}]}
    return r

@pytest.mark.parametrize("mode",["fixed","bad-setting",""])
def test_fixed_no_secondary_model_or_backup_on_uncertain_failure(routes,monkeypatch,mode):
    monkeypatch.setenv("AIONSHOME_TG_ROUTE_MODE",mode)
    with mock.patch.object(bot.requests,"post",side_effect=bot.requests.exceptions.Timeout()) as post:
        assert call() is None
        assert post.call_count==1
        assert post.call_args.kwargs["json"]["model"]=="first-model"
        assert "primary.invalid" in post.call_args.args[0]
    assert bot.BACKUP_MODELS==["backup-model"]

def test_existing_default_and_explicit_legacy_remain_compatible(routes,monkeypatch):
    for mode in (None,"legacy"):
        if mode is None:monkeypatch.delenv("AIONSHOME_TG_ROUTE_MODE",raising=False)
        else:monkeypatch.setenv("AIONSHOME_TG_ROUTE_MODE",mode)
        with mock.patch.object(bot.requests,"post",side_effect=[
            bot.requests.exceptions.Timeout(),bot.requests.exceptions.Timeout(),response("backup reply")
        ]) as post:
            assert call()["text"]=="backup reply"
            assert [c.kwargs["json"]["model"] for c in post.call_args_list]==["first-model","second-model","backup-model"]

def test_fixed_background_summary_and_bio_use_same_primary(routes,monkeypatch):
    monkeypatch.setenv("AIONSHOME_TG_ROUTE_MODE","fixed")
    with mock.patch.object(bot.requests,"post",side_effect=bot.requests.exceptions.Timeout()) as post:
        assert bot._call_ai_simple("fixture") is None
        assert post.call_count==1 and post.call_args.kwargs["json"]["model"]=="first-model"
    with mock.patch.object(bot.requests,"post",return_value=response("fixture reply")) as post:
        assert bot._call_ai_simple("fixture")=="fixture reply"
        assert bot._call_ai_for_bio("fixture","fixture")=="fixture reply"
        assert [c.kwargs["json"]["model"] for c in post.call_args_list]==["first-model","first-model"]

def test_fixed_does_not_retry_cache_markers(routes,monkeypatch):
    monkeypatch.setenv("AIONSHOME_TG_ROUTE_MODE","fixed")
    monkeypatch.setattr(bot,"API_FORMAT","anthropic")
    r=mock.Mock(status_code=400)
    r.json.return_value={"error":{"message":"synthetic cache error"}}
    with mock.patch.object(bot,"_cache_marker_rejected",return_value=True),mock.patch.object(bot.requests,"post",return_value=r) as post:
        assert call() is None
        assert post.call_count==1

def test_empty_primary_never_uses_backup(routes,monkeypatch):
    monkeypatch.setenv("AIONSHOME_TG_ROUTE_MODE","fixed")
    monkeypatch.setattr(bot,"CLAUDE_MODELS",[])
    with mock.patch.object(bot.requests,"post") as post:
        assert call() is None
        assert bot._call_ai_simple("fixture") is None
        assert bot._call_ai_for_bio("fixture","fixture") is None
        post.assert_not_called()
