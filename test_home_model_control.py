import ast
from pathlib import Path
from unittest.mock import patch

import home_model_control as hm


DEFAULTS = (
    ("primary","https://primary.invalid/v1","primary-secret","anthropic",["old-a","old-b"]),
    ("backup","https://backup.invalid/v1","backup-secret","openai",["fallback"]),
)


def test_selection_and_restore():
    c=hm.HomeModelControl()
    with patch.object(c,"_poll",return_value={"route":"backup","model":"new-model","revision":1}) as poll:
        selected=c.plan(DEFAULTS)
        assert selected == (("backup","https://backup.invalid/v1","backup-secret","openai",("new-model",)),)
        assert poll.call_args.args == ({"primary":["old-a","old-b"],"backup":["fallback"]},-1)
        assert c.plan(DEFAULTS)==selected
        assert poll.call_count==1
    c._next_poll=0
    with patch.object(c,"_poll",side_effect=TimeoutError):
        assert c.plan(DEFAULTS)==selected
    c._next_poll=0
    with patch.object(c,"_poll",return_value={"route":"default","model":"","revision":2}) as poll:
        assert [r[0] for r in c.plan(DEFAULTS)] == ["primary","backup"]
        assert poll.call_args.args[1]==1


def test_invalid_response_does_not_override_existing_config():
    c=hm.HomeModelControl()
    for data in ({"route":"unknown","model":"x","revision":1},
                 {"route":"primary","model":"x\ny","revision":1},
                 {"route":"primary","model":"x","revision":True},
                 None):
        c._next_poll=0
        with patch.object(c,"_poll",return_value=data):
            assert [r[0] for r in c.plan(DEFAULTS)]==["primary","backup"]


def test_poll_uses_existing_bridge_and_no_provider_secrets():
    c=hm.HomeModelControl()
    env={"AIONSHOME_URL":"https://home.invalid","AIONSHOME_OUTING_KEY":"seat-key",
         "CF_ACCESS_CLIENT_ID":"service-id","CF_ACCESS_CLIENT_SECRET":"service-key"}
    with patch.object(hm.home_tools,"enabled",return_value=True), patch.object(hm.home_tools,"_env",side_effect=env.get), patch.object(hm.home_tools,"_post",return_value=(200,b'{"route":"default","model":"","revision":0}')) as post:
        c.plan(DEFAULTS)
        url,payload,headers,deadline=post.call_args.args
        assert url=="https://home.invalid/api/outing/tg-group/model-control"
        assert b"primary-secret" not in payload and b"backup-secret" not in payload
        assert b"https://primary.invalid" not in payload
        assert headers["Authorization"]=="Bearer seat-key"


def test_all_cloudy_chat_model_calls_use_route_snapshot():
    tree=ast.parse(Path(__file__).with_name("bot.py").read_text())
    for name in ("call_claude","_call_ai_simple","_call_ai_for_bio"):
        function=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name==name)
        assert any(isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id=="_home_model_routes" for n in ast.walk(function))
        assert not any(isinstance(n,ast.Name) and n.id in {"CLAUDE_MODELS","BACKUP_MODELS"} for n in ast.walk(function))


def test_home_selection_uses_only_bridge_and_revision():
    import json
    c=hm.HomeModelControl()
    with patch.object(c,"_poll",return_value={"route":"home:shared","model":"new","revision":3}):
        routes=c.plan(DEFAULTS)
    assert routes==( ("home:shared",hm.HOME_BASE,"3","openai",("new",)), )
    env={"AIONSHOME_URL":"https://home.invalid","AIONSHOME_OUTING_KEY":"seat-key",
         "CF_ACCESS_CLIENT_ID":"service-id","CF_ACCESS_CLIENT_SECRET":"service-key"}
    with patch.object(hm.home_tools,"enabled",return_value=True), patch.object(hm.home_tools,"_env",side_effect=env.get), patch.object(hm.home_tools,"_post",return_value=(200,b'{"choices":[{"message":{"content":"ok"}}]}')) as post:
        response=hm.post(hm.HOME_BASE+"/chat/completions",headers={"Authorization":"Bearer 3"},
                         json={"model":"new","messages":[{"role":"user","content":"hi"}],"max_tokens":10},timeout=30)
        assert response.json()["choices"][0]["message"]["content"]=="ok"
        url,payload,headers,_=post.call_args.args
        assert url=="https://home.invalid/api/outing/tg-group/model-completion"
        assert json.loads(payload)["revision"]==3
        assert b"primary-secret" not in payload
        assert headers["Authorization"]=="Bearer seat-key"
