"""Optional owner-private TG shared relay client, with no automatic fallback.

The Home server resolves the selected model and holds the upstream key.
Only the trusted Telegram update handler supplies the message identity.
Other chats and background jobs retain their existing legacy route.
"""
import json
import os
import re
import time
from collections import deque
from contextlib import contextmanager
from threading import Condition
from urllib.parse import urlsplit

import home_tools

ID=re.compile(r"[1-9][0-9]{0,18}",re.ASCII)
TOTAL_SECONDS=125
MAX_BODY=512*1024
MAX_IMAGE_BODY=16*1024*1024

class Refused(ValueError):
    pass

# One process per animal: queue before the HTTP request, so the existing
# 125-second HTTP deadline starts only when dispatch begins. The Home ledger
# remains the authority across processes/deploys; never retry its refusal.
_SHARED_WAIT_SECONDS=45
_SHARED_MAX_OUTSTANDING=4  # one active + at most three waiting
_SHARED_QUEUE=deque()
_SHARED_CV=Condition()


@contextmanager
def _shared_dispatch_slot():
    ticket=object()
    with _SHARED_CV:
        if len(_SHARED_QUEUE)>=_SHARED_MAX_OUTSTANDING:
            raise Refused("共享口粮等待队列已满，本条未发送，也没有换粮")
        _SHARED_QUEUE.append(ticket)
        deadline=time.monotonic()+_SHARED_WAIT_SECONDS
        try:
            while _SHARED_QUEUE[0] is not ticket:
                left=deadline-time.monotonic()
                if left<=0:
                    raise Refused("前一条共享回复用时较长，本条等待超时且未发送，也没有换粮")
                _SHARED_CV.wait(left)
            if time.monotonic()>deadline:
                raise Refused("前一条共享回复用时较长，本条等待超时且未发送，也没有换粮")
        except BaseException:
            _SHARED_QUEUE.remove(ticket)
            _SHARED_CV.notify_all()
            raise
    try:
        yield
    finally:
        with _SHARED_CV:
            _SHARED_QUEUE.remove(ticket)
            _SHARED_CV.notify_all()


def _id(value):
    text=str(value) if type(value) in (str,int) else ""
    return text if ID.fullmatch(text) and int(text)<2**63 else ""

def _request_context():
    key=os.getenv("AIONSHOME_TG_SHARED_KEY","").strip()
    if not home_tools.enabled() or len(key)<32:
        raise Refused("共享口粮尚未完成接入")
    base=os.getenv("AIONSHOME_URL","").strip().rstrip("/")
    try:
        url=urlsplit(base)
        if (url.scheme!="https" or not url.hostname or url.username or url.password or
                url.port not in (None,443) or url.path or url.query or url.fragment):
            raise ValueError()
    except ValueError:
        raise Refused("共享口粮家庭地址不符合要求") from None
    headers={"Authorization":"Bearer "+os.getenv("AIONSHOME_OUTING_KEY","").strip(),
             "CF-Access-Client-Id":os.getenv("CF_ACCESS_CLIENT_ID","").strip(),
             "CF-Access-Client-Secret":os.getenv("CF_ACCESS_CLIENT_SECRET","").strip(),
             "X-AH-Shared-Key":key,"Accept-Encoding":"identity"}
    return base,headers


GROUP_KINDS=("small_group","big_group")
GROUP_ID=re.compile(r"-[1-9][0-9]{0,18}",re.ASCII)


def _group_id(value):
    text=str(value) if type(value) in (str,int) else ""
    return text if GROUP_ID.fullmatch(text) and -2**63<int(text)<0 else ""


def select_update(*,owner_id,chat_id,sender_id,chat_kind,message_id,sender_is_bot=False,
                  group_ids=(),private_group_ids=(),group_text=True,transport=None):
    if os.getenv("AIONSHOME_TG_SHARED_PRIVATE","")!="1":
        return None
    if chat_kind=="private":
        owner=_id(owner_id)
        if not owner:
            raise Refused("共享口粮尚未配置主人身份")
        if _id(chat_id)!=owner:
            return None
        if sender_is_bot or _id(sender_id)!=owner or not _id(message_id):
            raise Refused("共享口粮无法确认本条主人私聊消息")
        cid,sid=owner,owner
        key,wire="private_enabled",b"{}"
    elif chat_kind in GROUP_KINDS:
        cid,sid=_group_id(chat_id),_id(sender_id)
        if not group_text or not cid or cid not in group_ids:
            return None
        if (chat_kind=="small_group")!=(cid in private_group_ids):
            raise Refused("共享口粮无法确认群聊范围")
        if not sid or not _id(message_id):
            return None
        key,wire="group_enabled",json.dumps({"chat_kind":chat_kind}).encode()
    else:
        return None
    base,headers=_request_context()
    try:
        status,raw=(transport or home_tools._post)(base+"/api/outing/tg-shared-status",
                    wire,headers,time.monotonic()+8)
        data=json.loads(raw)
    except Exception:
        raise Refused("共享口粮开关状态未确认，未发送模型请求") from None
    if (status!=200 or not isinstance(data,dict) or set(data)!={"ok",key}
            or data.get("ok") is not True or type(data.get(key)) is not bool):
        raise Refused("共享口粮开关状态未确认，未发送模型请求")
    if not data[key]:
        return None
    return {"chat_kind":chat_kind,"chat_id":cid,"sender_id":sid,"message_id":_id(message_id)}


def generate(update,messages,*,transport=None,allow_tools=False,followup=None):
    if not isinstance(update,dict) or set(update)!={"chat_kind","chat_id","sender_id","message_id"}:
        raise Refused("共享口粮消息身份缺失")
    private=(update["chat_kind"]=="private" and _id(update["chat_id"])
             and update["chat_id"]==update["sender_id"])
    group=(update["chat_kind"] in GROUP_KINDS and _group_id(update["chat_id"]) and _id(update["sender_id"]))
    if not (private or group) or not _id(update["message_id"]):
        raise Refused("共享口粮消息范围无效")
    if not isinstance(messages,list) or not messages:
        raise Refused("共享口粮消息格式不正确")
    images=False
    for i,m in enumerate(messages):
        if not isinstance(m,dict) or set(m)!={"role","content"} or m["role"] not in ("system","user","assistant"):
            raise Refused("共享口粮消息格式不正确")
        if isinstance(m["content"],str):continue
        if i!=len(messages)-1 or m["role"]!="user" or not isinstance(m["content"],list):
            raise Refused("共享口粮只接收本轮图片")
        images=True
        blocks=m["content"]
        if not 2<=len(blocks)<=11 or sum(isinstance(b,dict) and b.get("type")=="text" for b in blocks)!=1:
            raise Refused("共享口粮图片组格式不符合 Telegram 原生相册")
        for b in blocks:
            if not isinstance(b,dict) or not ((set(b)=={"type","text"} and b["type"]=="text" and isinstance(b["text"],str)) or
              (set(b)=={"type","media_type","data"} and b["type"]=="_bot_image" and b["media_type"] in ("image/jpeg","image/png","image/webp") and isinstance(b["data"],str))):
                raise Refused("共享口粮图片格式不支持")
    body={**update,"messages":messages}
    if followup is not None:
        if (not isinstance(followup,dict) or set(followup)!={"model_key","followup_receipt"} or
                not all(isinstance(v,str) and v for v in followup.values())):
            raise Refused("共享工具后续请求凭据缺失")
        body.update(phase="tool_followup",expected_model_key=followup["model_key"],
                    followup_receipt=followup["followup_receipt"])
    base,headers=_request_context()
    try:
        wire=json.dumps(body,ensure_ascii=False,
                        separators=(",",":"),allow_nan=False).encode("utf-8")
    except (ValueError,UnicodeError):
        raise Refused("共享口粮消息格式不正确") from None
    if len(wire)>(MAX_IMAGE_BODY if images else MAX_BODY):
        raise Refused("这次图片或聊天内容太大，未发送共享请求")
    with _shared_dispatch_slot():
        try:
            status,raw=(transport or home_tools._post)(base+"/api/outing/tg-shared-execute",
                        wire,headers,time.monotonic()+TOTAL_SECONDS)
        except home_tools._TooSlow:
            raise Refused("共享口粮通信超时，未自动重发") from None
        except home_tools._TooLarge:
            raise Refused("共享口粮回执超出传输保护，未自动重发") from None
        except Exception:
            raise Refused("共享口粮请求未确认，未自动重发") from None
        try:
            data=json.loads(raw)
        except (ValueError,UnicodeError):
            if status in (502,503,504):
                raise Refused("共享口粮服务或上游网关异常，未自动重发") from None
            raise Refused("共享口粮回执格式异常，未自动重发") from None
    if status!=200:
        detail=data.get("detail") if isinstance(data,dict) else None
        if not isinstance(detail,str):
            detail=None
        reasons={"shared_disabled":"共享口粮尚未启用","group_disabled":"群聊共享已关闭","private_disabled":"私聊共享已关闭","policy_disabled":"共享口粮尚未选定或已暂停",
            "grant_missing_or_changed":"家庭线路授权已变化，请在家里重新选粮",
            "duplicate_request":"这条消息已申请过口粮，未重复请求",
            "rate_limit":"共享口粮保护限制已达到","actor_busy":"这只动物还有共享请求未结束",
            "global_busy":"家庭共享请求正在忙","request_limit":"这次聊天超过共享保护限制",
            "payment_required":"上游口粮余额不足","rate_limited":"上游暂时限流",
            "upstream_error":"上游口粮线路报错","invalid_response":"上游返回了无法解析的回复","unsupported_response":"上游返回格式不兼容","empty_response":"上游未返回正文","unsupported_encoding":"上游回复编码不兼容","response_too_large":"上游回复超过传输保护","transport_error":"Home 到上游口粮线路通信失败","address_refused":"上游地址未通过安全检查","redirect_refused":"上游要求跳转，已停止请求",
            "timeout":"共享口粮超时，可能已产生上游消耗",
            "model_or_endpoint_missing":"当前模型或接口不可用","authorization_failed":"家庭线路认证失败","image_route_unsupported":"当前共享线路不支持图片","owner_image_required":"共享图片仅限主人当轮发送","image_count_or_size":"图片数量或体积超限","image_budget":"图文超过现有共享口粮单次保护限制","invalid_image_input":"图片格式不支持"}
        raise Refused(reasons.get(detail,"共享口粮暂不可用")+"；没有自动换粮")
    if (not isinstance(data,dict) or data.get("ok") is not True or
            not isinstance(data.get("text"),str) or not data["text"].strip() or
            not isinstance(data.get("model_key"),str)):
        raise Refused("共享口粮返回异常，未自动重发")
    if followup is not None and data["model_key"]!=followup["model_key"]:
        raise Refused("工具后续线路不一致，未自动重发")
    # Hidden tool tags are never returned as visible text. A server receipt is
    # required to authorize the single followup on the same selected route.
    reply={"text":home_tools.strip_tags(data["text"]),"cot":""}
    receipt=data.get("followup_receipt")
    if (allow_tools and followup is None and isinstance(receipt,str) and receipt):
        requests=home_tools.find_requests(data["text"])
        if requests:
            reply.update(_home_requests=requests,_home_followup={
                "model_key":data["model_key"],"followup_receipt":receipt})
    return reply
