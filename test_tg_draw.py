import tg_draw
from unittest.mock import patch

def test_draw_tag_is_single_final_standalone_and_not_hidden():
    assert tg_draw.extract("我来画。\n[DRAW:cat]")==("我来画。",("draw","cat"))
    for text in ("[DRAW:cat]\n[DRAW:dog]","[DRAW:cat]\n还没画","引用 [DRAW:cat]", " ```\n[DRAW:cat]", "<think>\n[DRAW:cat]"):
        assert tg_draw.extract(text)[1] is None
        assert "[DRAW:" not in tg_draw.extract(text)[0]

def test_only_current_owner_can_draw_in_public_group_and_never_forwarded():
    kw=dict(owner_id="1234",chat_id="-7",sender_id="1234",message_id="5678",chat_kind="big_group",
            sender_is_bot=False,group_ids={"-7","-8"},private_group_ids={"-8"},
            direct_owner_text="狐狸，画一张小猫")
    with patch.object(tg_draw.home_tools,"enabled",return_value=True),patch.dict("os.environ",{"AIONSHOME_TG_SHARED_KEY":"x"*32}):
        assert tg_draw.scope(**kw)["owner_text"]==kw["direct_owner_text"]
        for change in (dict(sender_id="9999"),dict(direct_owner_text="昨天画一张猫很好看"),
                       dict(direct_owner_text="不要画图"),dict(sender_is_bot=True),dict(directed_at_other=True),
                       dict(chat_id="-99"),dict(direct_owner_text=None)):
            assert tg_draw.scope(**{**kw,**change}) is None
        assert tg_draw.scope(**{**kw,"chat_id":"-8","chat_kind":"small_group","direct_owner_text":"聊天"})["owner_text"]==""
    assert tg_draw.direct_text({"text":"画一张图","forward_origin":{"type":"user"}}) is None
    assert tg_draw.direct_text({"text":"画一张图"})=="画一张图"

def test_draw_submit_once_and_read_results_without_regeneration():
    class Response:
        def __init__(self,code,body,ctype="application/json"):self.status_code=code;self.body=body;self.headers={"Content-Type":ctype}
        def __enter__(self):return self
        def __exit__(self,*a):pass
        def iter_content(self,size):yield self.body
    calls=[]
    class Session:
        def __enter__(self):return self
        def __exit__(self,*a):pass
        def post(self,url,**kw):
            calls.append((url,kw))
            assert kw["allow_redirects"] is False
            if len(calls)<3:return Response(202,b'{"ok":true,"state":"running"}')
            return Response(200,b"\xff\xd8synthetic\xff\xd9","image/jpeg")
    context={"chat_kind":"private","chat_id":"1234","sender_id":"1234","message_id":"1","owner_text":""}
    with patch.object(tg_draw.home_shared,"_request_context",return_value=("https://home.invalid",{})):
        image=tg_draw.generate(context,("draw","cat"),session_factory=Session,sleep=lambda _:None)
    assert image.startswith(b"\xff\xd8")
    assert sum(url.endswith("draw-start") for url,_ in calls)==1
    assert sum(url.endswith("draw-result") for url,_ in calls)==2
