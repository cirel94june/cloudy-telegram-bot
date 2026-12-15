"""Optional owner-private TG shared relay client, with no automatic fallback.

The Home server resolves the selected model and holds the upstream key.
Only the trusted Telegram update handler supplies the message identity.
Other chats and background jobs retain their existing legacy route.
"""
import json
import os
import re
import time
from urllib.parse import urlsplit

import home_tools

ID=re.compile(r"[1-9][0-9]{0,18}",re.ASCII)
TOTAL_SECONDS=125
MAX_BODY=512*1024

class Refused(ValueError):
    pass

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


def select_update(*,owner_id,chat_id,sender_id,chat_kind,message_id,sender_is_bot=False,transport=None):
    # This process-level flag only opts the Bot into polling Home's owner
    # switch. The actual on/off state lives in Home and is checked for every
    # owner-private turn, so the owner never needs to edit Render variables.
    if os.getenv("AIONSHOME_TG_SHARED_PRIVATE","")!="1":
        return None
    if chat_kind!="private":
        return None
    owner=_id(owner_id)
    if not owner:
        raise Refused("共享口粮尚未配置主人身份")
    if _id(chat_id)!=owner:
        return None
    if sender_is_bot or _id(sender_id)!=owner or not _id(message_id):
        raise Refused("共享口粮无法确认本条主人私聊消息")
    base,headers=_request_context()
    try:
        status,raw=(transport or home_tools._post)(base+"/api/outing/tg-shared-status",
                    b"{}",headers,time.monotonic()+8)
        data=json.loads(raw)
    except Exception:
        raise Refused("共享口粮开关状态未确认，未发送模型请求") from None
    if (status!=200 or not isinstance(data,dict) or set(data)!={"ok","private_enabled"}
            or data.get("ok") is not True or type(data.get("private_enabled")) is not bool):
        raise Refused("共享口粮开关状态未确认，未发送模型请求")
    if not data["private_enabled"]:
        return None
    return {"chat_kind":"private","chat_id":owner,"sender_id":owner,"message_id":_id(message_id)}

def generate(update,messages,*,transport=None):
    if not isinstance(update,dict) or set(update)!={"chat_kind","chat_id","sender_id","message_id"}:
        raise Refused("共享口粮消息身份缺失")
    if (update["chat_kind"]!="private" or not _id(update["chat_id"]) or
            update["chat_id"]!=update["sender_id"] or not _id(update["message_id"])):
        raise Refused("共享口粮仅支持主人私聊")
    if not isinstance(messages,list) or not messages or any(
            not isinstance(m,dict) or set(m)!={"role","content"} or
            m["role"] not in ("system","user","assistant") or
            not isinstance(m["content"],str) for m in messages):
        raise Refused("共享口粮试用暂只支持文字")
    base,headers=_request_context()
    try:
        wire=json.dumps({**update,"messages":messages},ensure_ascii=False,
                        separators=(",",":"),allow_nan=False).encode("utf-8")
    except (ValueError,UnicodeError):
        raise Refused("共享口粮消息格式不正确") from None
    if len(wire)>MAX_BODY:
        raise Refused("这次聊天内容太长，未发送共享请求")
    try:
        status,raw=(transport or home_tools._post)(base+"/api/outing/tg-shared-execute",
                    wire,headers,time.monotonic()+TOTAL_SECONDS)
        data=json.loads(raw)
    except Exception:
        raise Refused("共享口粮请求未确认，未自动重发") from None
    if status!=200:
        detail=data.get("detail") if isinstance(data,dict) else None
        if not isinstance(detail,str):
            detail=None
        reasons={"shared_disabled":"共享口粮尚未启用","private_disabled":"私聊共享已关闭","policy_disabled":"共享口粮尚未选定或已暂停",
            "grant_missing_or_changed":"家庭线路授权已变化，请在家里重新选粮",
            "duplicate_request":"这条消息已申请过口粮，未重复请求",
            "rate_limit":"共享口粮保护限制已达到","actor_busy":"这只动物还有共享请求未结束",
            "global_busy":"家庭共享请求正在忙","request_limit":"这次聊天超过共享保护限制",
            "payment_required":"上游口粮余额不足","rate_limited":"上游暂时限流",
            "timeout":"共享口粮超时，可能已产生上游消耗",
            "model_or_endpoint_missing":"当前模型或接口不可用","authorization_failed":"家庭线路认证失败"}
        raise Refused(reasons.get(detail,"共享口粮暂不可用")+"；没有自动换粮")
    if (not isinstance(data,dict) or data.get("ok") is not True or
            not isinstance(data.get("text"),str) or not data["text"].strip() or
            not isinstance(data.get("model_key"),str)):
        raise Refused("共享口粮返回异常，未自动重发")
    # Keep existing visible-reply and memory processing in the caller, but
    # never initiate a second home-tool round in this one-attempt pilot.
    return {"text":home_tools.strip_tags(data["text"]),"cot":""}
