"""Only synthetic chat IDs; no real messages, network or model calls."""
import unittest
from unittest import mock

from test_conversation_continuity import bot


class RelayGuardTest(unittest.TestCase):
    def setUp(self):
        bot.ACTION_DEDUP.clear()
        self.addCleanup(bot.ACTION_DEDUP.clear)
        self.stack = __import__("contextlib").ExitStack()
        self.addCleanup(self.stack.close)
        for k, v in {
            "CECI_ID": "123456",
            "PRIVATE_CHATS": ["-100001"],
            "PROACTIVE_CHAT_IDS": ["-100002"],
            "ALLOWED_IDS": ["123456", "-100001", "-100002"],
        }.items():
            self.stack.enter_context(mock.patch.object(bot, k, v))
        self.send = self.stack.enter_context(mock.patch.object(bot, "send_telegram_split", return_value=[{"message_id": 1, "text": "synthetic"}]))
        self.record = self.stack.enter_context(mock.patch.object(bot, "_record_delivered_agent_messages"))
        self.stack.enter_context(mock.patch.object(bot, "Thread"))
        self.stack.enter_context(mock.patch.object(bot, "hub_capture_log"))

    def relay(self, body, sender="123456", target="大群"):
        return bot.parse_and_execute_actions(
            f"[SEND_TO:{target}:{body}]", "-100001", {"sender_id": sender})

    def test_missing_owner_configuration_cannot_authorize_relay(self):
        with mock.patch.object(bot, "CECI_ID", ""):
            result = self.relay("synthetic blocked", sender="654321")
        self.send.assert_not_called()
        self.record.assert_not_called()
        self.assertIn("只接受", result)

    def test_distinct_messages_with_same_80_character_prefix_are_not_duplicates(self):
        prefix = "a" * 85
        self.relay(prefix + " first")
        self.relay(prefix + " second")
        self.relay(prefix + " second")
        self.assertEqual(self.send.call_args_list, [
            mock.call("-100002", prefix + " first"),
            mock.call("-100002", prefix + " second")])
        self.assertEqual(self.record.call_count, 2)

    def test_nonowner_and_unknown_destination_are_blocked(self):
        self.relay("synthetic nonowner", sender="654321")
        self.relay("synthetic unknown", target="-999999")
        self.relay("synthetic self", target="-100001")
        self.send.assert_not_called()
        self.record.assert_not_called()

    def test_confirmed_send_records_once_and_failed_send_can_retry(self):
        self.send.side_effect = [[], [{"message_id": 7, "text": "synthetic retry"}]]
        self.relay("synthetic retry")
        self.relay("synthetic retry")
        self.relay("synthetic retry")
        self.assertEqual(self.send.call_count, 2)
        self.record.assert_called_once_with("-100002", [{"message_id":7,"text":"synthetic retry"}], fallback_text="synthetic retry")
