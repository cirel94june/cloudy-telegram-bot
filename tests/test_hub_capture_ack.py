"""Telegram capture business acknowledgements and idempotent retry tests."""
import os
import unittest
from unittest import mock

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "123456:test-token")
for flag in ("PROACTIVE_ENABLED", "PROACTIVE_BACKGROUND_ENABLED", "GIST_HISTORY_IO_ENABLED", "MEMORY_RECALL_ENABLED"):
    os.environ[flag] = "false"

import requests
import bot


def _response(payload=None, *, json_error=None, status_error=None):
    response = mock.Mock()
    if json_error is not None:
        response.json.side_effect = json_error
    else:
        response.json.return_value = payload
    if status_error is not None:
        response.raise_for_status.side_effect = status_error
    return response


class HubCaptureAckTest(unittest.TestCase):
    def _run_capture(self, post_side_effect, *, message_id="12345"):
        with mock.patch.object(bot, "MEMORY_HUB_URL", "https://hub.invalid"), \
                mock.patch.object(bot, "MEMORY_HUB_SECRET", "synthetic-secret"), \
                mock.patch.object(bot, "AI_ID", "lucien"), \
                mock.patch.object(bot.requests, "post", side_effect=post_side_effect) as post, \
                mock.patch.object(bot.time, "sleep") as sleep:
            bot.hub_capture_log(
                "synthetic user turn", "synthetic assistant reply",
                chat_id="synthetic-private-chat", message_timestamp=1799999999,
                message_id=message_id, sender_id="synthetic-sender",
            )
        return post, sleep

    def test_raw_vault_failure_retries_same_event_id_and_accepts_duplicate(self):
        post, sleep = self._run_capture([
            _response({"status": "error", "error": "raw_vault_write_failed"}),
            _response({"status": "duplicate", "raw_event_id": 321}),
        ])
        self.assertEqual(post.call_count, 2)
        first = post.call_args_list[0].kwargs["json"]
        second = post.call_args_list[1].kwargs["json"]
        self.assertEqual(first, second)
        self.assertEqual(first["message_id"], "12345")
        self.assertEqual(first["ai_id"], "lucien")
        self.assertEqual(first["platform"], "telegram")
        self.assertEqual(sleep.call_args_list, [mock.call(0.25)])

    def test_transport_timeout_retries_with_same_event_id(self):
        post, sleep = self._run_capture([
            requests.exceptions.Timeout("synthetic timeout"),
            _response({"status": "buffered", "buffer_size": 1}),
        ])
        self.assertEqual(post.call_count, 2)
        self.assertEqual(
            post.call_args_list[0].kwargs["json"]["message_id"],
            post.call_args_list[1].kwargs["json"]["message_id"],
        )
        self.assertEqual(sleep.call_args_list, [mock.call(0.25)])

    def test_malformed_ack_retries_once_when_event_id_is_available(self):
        post, _ = self._run_capture([
            _response(json_error=ValueError("not JSON")),
            _response({"status": "extracted"}),
        ])
        self.assertEqual(post.call_count, 2)

    def test_deferred_retry_after_two_failures_preserves_payload(self):
        post, sleep = self._run_capture([
            requests.exceptions.Timeout("first"),
            _response({"status":"error","error":"raw_vault_write_failed"}),
            _response({"status":"duplicate","raw_event_id":321}),
        ])
        self.assertEqual(post.call_count, 3)
        self.assertEqual(sleep.call_args_list, [mock.call(0.25), mock.call(15)])
        first = post.call_args_list[0].kwargs["json"]
        self.assertTrue(all(c.kwargs["json"] == first for c in post.call_args_list))

    def test_deferred_retry_stops_on_permanent_rejection(self):
        post, sleep = self._run_capture([
            requests.exceptions.Timeout("first"),
            requests.exceptions.Timeout("second"),
            _response({"status":"error","error":"invalid_message"}),
        ])
        self.assertEqual(post.call_count, 3)
        self.assertEqual(sleep.call_args_list, [mock.call(0.25), mock.call(15)])

    def test_deferred_retry_is_bounded(self):
        post, sleep = self._run_capture([requests.exceptions.Timeout("offline")] * 5)
        self.assertEqual(post.call_count, 5)
        self.assertEqual(sleep.call_args_list,
                         [mock.call(0.25),mock.call(15),mock.call(60),mock.call(180)])

    def test_deferred_capacity_does_not_block_or_claim_success(self):
        with mock.patch.object(bot, "_HUB_CAPTURE_DEFERRED_SLOTS") as slots:
            slots.acquire.return_value = False
            post, sleep = self._run_capture([requests.exceptions.Timeout("offline")] * 2)
        self.assertEqual(post.call_count, 2)
        self.assertEqual(sleep.call_args_list, [mock.call(0.25)])
        slots.release.assert_not_called()

    def test_permanent_hub_rejection_is_not_retried(self):
        post, sleep = self._run_capture([
            _response({"status": "error", "error": "invalid_message"}),
        ])
        self.assertEqual(post.call_count, 1)
        sleep.assert_not_called()

    def test_unrecognized_ack_without_event_id_is_not_retried(self):
        post, sleep = self._run_capture([
            _response({"status": "unexpected"}),
        ], message_id="")
        self.assertEqual(post.call_count, 1)
        self.assertEqual(post.call_args.kwargs["json"]["message_id"], "")
        sleep.assert_not_called()

    def test_confirmed_capture_is_not_retried(self):
        post, sleep = self._run_capture([
            _response({"status": "buffered", "buffer_size": 1}),
        ])
        self.assertEqual(post.call_count, 1)
        sleep.assert_not_called()


if __name__ == "__main__":
    unittest.main()
