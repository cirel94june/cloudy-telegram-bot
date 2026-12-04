import json
from unittest import TestCase, mock
import home_model_control as c

ROUTES=[("https://one.invalid","key-one","anthropic",["[ais]model-a","m2"],"primary"),
        ("https://two.invalid","key-two","openai",["b"],"backup")]

class TestControl(TestCase):
    def test_default_offline_and_exact_selection(self):
        ctrl=c.HomeModelControl()
        with mock.patch.object(c.home_tools,"enabled",return_value=False),mock.patch.object(ctrl,"_poll",return_value=None):
            self.assertEqual([r[-1] for r in ctrl.plan(ROUTES)],["primary","backup"])
        ctrl.next_poll=0
        with mock.patch.object(ctrl,"_poll",return_value={"route":"backup","model":"b","revision":1}):
            self.assertEqual(ctrl.plan(ROUTES),(("https://two.invalid","key-two","openai",("b",),"backup"),))
        ctrl.next_poll=0
        with mock.patch.object(ctrl,"_poll",return_value=None) as poll:
            self.assertEqual(ctrl.plan(ROUTES)[0][3],("b",))
            self.assertEqual(poll.call_args.args[1],1)
        ctrl.next_poll=0
        with mock.patch.object(ctrl,"_poll",return_value=None):
            self.assertEqual(ctrl.plan(ROUTES[:1]),())

    def test_new_choice_ack_and_stale_or_invalid(self):
        ctrl=c.HomeModelControl()
        for data,expected in [
            ({"route":"primary","model":"[ais]model-a","revision":2},("[ais]model-a",)),
            ({"route":"backup","model":"b","revision":1},("[ais]model-a",)),
            ({"route":"home:r","model":"m","revision":3},("[ais]model-a",)),
            ({"route":"default","model":"","revision":3},("[ais]model-a","m2"))]:
            ctrl.next_poll=0
            with mock.patch.object(ctrl,"_poll",return_value=data):
                self.assertEqual(ctrl.plan(ROUTES)[0][3],expected)

    def test_poll_sends_no_provider_credentials(self):
        ctrl=c.HomeModelControl()
        env={"AIONSHOME_URL":"https://home.invalid","AIONSHOME_OUTING_KEY":"actor-key",
             "CF_ACCESS_CLIENT_ID":"service-id","CF_ACCESS_CLIENT_SECRET":"service-key"}
        with mock.patch.object(c.home_tools,"enabled",return_value=True),mock.patch.object(c.home_tools,"_env",side_effect=lambda k:env[k]),mock.patch.object(c.home_tools,"_post",return_value=(200,b'{"route":"default","model":"","revision":0}')) as post:
            ctrl.plan(ROUTES)
        url,body,headers,_=post.call_args.args
        self.assertEqual(json.loads(body)["inventory"],{"primary":["[ais]model-a","m2"],"backup":["b"]})
        self.assertNotIn("key-one",body.decode())
        self.assertNotIn("https://one.invalid",body.decode())
        self.assertEqual(headers["Authorization"],"Bearer actor-key")

    def test_connected_cold_start_fails_closed_instead_of_fallback(self):
        ctrl=c.HomeModelControl()
        with mock.patch.object(c.home_tools,"enabled",return_value=True):
            with mock.patch.object(ctrl,"_poll",return_value=None):
                self.assertEqual(ctrl.plan(ROUTES),())
            ctrl.next_poll=0
            with mock.patch.object(ctrl,"_poll",return_value={"route":"bad","model":"b","revision":2}):
                self.assertEqual(ctrl.plan(ROUTES),())
            ctrl.next_poll=0
            with mock.patch.object(ctrl,"_poll",return_value={"route":"backup","model":"b","revision":2}):
                self.assertEqual(ctrl.plan(ROUTES),(("https://two.invalid","key-two","openai",("b",),"backup"),))
            ctrl.next_poll=0
            with mock.patch.object(ctrl,"_poll",return_value=None):
                self.assertEqual(ctrl.plan(ROUTES)[0][3],("b",))
            restarted=c.HomeModelControl()
            with mock.patch.object(restarted,"_poll",return_value=None):
                self.assertEqual(restarted.plan(ROUTES),())
            restarted.next_poll=0
            with mock.patch.object(restarted,"_poll",return_value={"route":"default","model":"","revision":3}):
                self.assertEqual([r[-1] for r in restarted.plan(ROUTES)],["primary","backup"])

    def test_concurrent_cold_start_cannot_bypass_first_selection(self):
        ctrl=c.HomeModelControl()
        ctrl.lock.acquire()
        try:
            with mock.patch.object(c.home_tools,"enabled",return_value=True),mock.patch.object(ctrl,"_poll") as poll:
                self.assertEqual(ctrl.plan(ROUTES),())
                poll.assert_not_called()
        finally:
            ctrl.lock.release()

    def test_duplicate_slot_never_causes_multiple_fixed_attempts(self):
        ctrl=c.HomeModelControl()
        with mock.patch.object(ctrl,"_poll",return_value={"route":"backup","model":"b","revision":1}):
            self.assertEqual(ctrl.plan(ROUTES+[(ROUTES[1])]),())
