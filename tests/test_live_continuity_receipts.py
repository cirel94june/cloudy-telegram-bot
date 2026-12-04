import os
import unittest
from unittest import mock

os.environ.setdefault("TELEGRAM_BOT_TOKEN","123456:test-token")
os.environ["PROACTIVE_ENABLED"]="false"
os.environ["PROACTIVE_BACKGROUND_ENABLED"]="false"
os.environ["GIST_HISTORY_IO_ENABLED"]="false"
os.environ["MEMORY_RECALL_ENABLED"]="false"

import bot


class LiveContinuityReceipts(unittest.TestCase):
    def setUp(self):
        patches = [
            mock.patch.object(bot,"MEMORY_HUB_URL","https://hub.invalid"),
            mock.patch.object(bot,"MEMORY_HUB_SECRET","test"),
            mock.patch.object(bot,"AI_ID","lucien"),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_existing_window_gets_token_without_prompt(self):
        res=mock.Mock(status_code=200)
        res.json.return_value={"inject_text":"synthetic blue hat","continuity":{"delivery_token":"opaque"}}
        ack_res=mock.Mock()
        ack_res.json.return_value={"acknowledged":True}
        with mock.patch.object(bot.requests,"post",side_effect=[res,ack_res]) as post:
            text,_,receipt=bot._hub_get_context_network("red then",chat_id="123",chat_type="private")
            self.assertIn("blue hat",text)
            self.assertTrue(post.call_args.kwargs["json"]["defer_continuity"])
            self.assertEqual(post.call_count,1)
            self.assertEqual(receipt,{"ai_id":"lucien","chat_id":"123","platform":"telegram",
                                     "chat_type":"private","delivery_token":"opaque"})
            self.assertTrue(bot.hub_ack_continuity(receipt))
            self.assertEqual(post.call_args.kwargs["json"],receipt)

    def test_background_or_public_does_not_request_or_ack_receipt(self):
        res=mock.Mock(status_code=200)
        res.json.return_value={"inject_text":"synthetic","continuity":{"delivery_token":"opaque"}}
        for chat_type,background in [("private",True),("big_group",False),("",False)]:
            with self.subTest(chat_type=chat_type,background=background), mock.patch.object(bot.requests,"post",return_value=res) as post:
                _,_,ack=bot._hub_get_context_network("red",chat_id="123",chat_type=chat_type,background=background)
                self.assertIsNone(ack)
                self.assertFalse(post.call_args.kwargs["json"]["defer_continuity"])
                self.assertEqual(post.call_args.kwargs["json"]["background"],background)

    def test_old_gateway_without_receipt_still_returns_memory(self):
        res=mock.Mock(status_code=200)
        res.json.return_value={"inject_text":"legacy text","continuity":{"last_id":321}}
        with mock.patch.object(bot.requests,"post",return_value=res):
            text,_,ack=bot._hub_get_context_network("red",chat_id="123",chat_type="private")
            self.assertEqual(text,"legacy text")
            self.assertIsNone(ack)

    def test_invalid_receipt_is_not_sent(self):
        with mock.patch.object(bot.requests,"post") as post:
            for change in [{"ai_id":"other"},{"chat_type":"big_group"},{"delivery_token":""},{"delivery_token":"x"*129}]:
                data={"ai_id":"lucien","chat_id":"123","platform":"telegram",
                      "chat_type":"private","delivery_token":"opaque"}
                data.update(change)
                self.assertFalse(bot.hub_ack_continuity(data))
            post.assert_not_called()

    def test_group_scope_uses_configured_private_membership(self):
        res=mock.Mock(status_code=200)
        res.json.return_value={"inject_text":"synthetic","continuity":{"delivery_token":"opaque"}}
        with mock.patch.object(bot,"PRIVATE_CHATS",["-42"]), mock.patch.object(bot.requests,"post",return_value=res) as post:
            _,_,ack=bot._hub_get_context_network("red",chat_id="-42",chat_type="small_group")
            self.assertEqual(ack["chat_type"],"private_group")
            self.assertEqual(post.call_args.kwargs["json"]["chat_type"],"private_group")
            for cid,kind in [("-43","small_group"),("-42","big_group"),("-43","private")]:
                _,_,ack=bot._hub_get_context_network("red",chat_id=cid,chat_type=kind)
                self.assertIsNone(ack)
                self.assertEqual(post.call_args.kwargs["json"]["chat_type"],"public_group")
