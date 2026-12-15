import ast
import os
from pathlib import Path
from unittest import mock
import pytest
from test_conversation_continuity import bot

@pytest.mark.parametrize("value,expected", [("on",True),(" TRUE ",True),("1",True),("yes",True),("off",False),("false",False),("0",False),("",False)])
def test_env_parser(value,expected):
    node=next(n for n in ast.parse(Path(bot.__file__).read_text()).body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=="MEMORY_RECALL_ENABLED" for t in n.targets))
    with mock.patch.dict(os.environ,{"MEMORY_RECALL_ENABLED":value}):
        ns={"os":os}
        exec(compile(ast.Module(body=[node],type_ignores=[]),"<switch>","exec"),ns)
        assert ns["MEMORY_RECALL_ENABLED"] is expected

@pytest.mark.parametrize("include_ack",[True,False])
def test_disabled_skips_network(include_ack):
    with mock.patch.object(bot,"MEMORY_RECALL_ENABLED",False), mock.patch.object(bot,"_hub_get_context_network") as net, mock.patch.object(bot.requests,"post") as post:
        assert bot.hub_get_context("synthetic",chat_id="123",chat_type="private",include_ack=include_ack)==((None,"",None) if include_ack else (None,""))
        net.assert_not_called()
        post.assert_not_called()

def test_enabled_keeps_context():
    with mock.patch.object(bot,"MEMORY_RECALL_ENABLED",True), mock.patch.object(bot,"MEMORY_HUB_URL","https://hub.invalid"), mock.patch.object(bot,"MEMORY_HUB_SECRET","test"), mock.patch.object(bot,"AI_ID","lucien"), mock.patch.object(bot,"HUB_CONTEXT_STATE",{"busy":False}), mock.patch.object(bot,"_hub_get_context_network",return_value=("synthetic context","",None)) as net:
        assert bot.hub_get_context("synthetic",chat_id="123",chat_type="private",include_ack=True)==("synthetic context","",None)
        net.assert_called_once()
