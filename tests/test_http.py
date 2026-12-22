import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import unittest
from unittest.mock import patch

from main import Console, Server, parse_origin


class HttpTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        console = Console(storage=Path(directory.name) / "poses.json")
        self.console = console
        console.key = ""
        self.addCleanup(console.close)
        server = Server(console, 0)
        self.addCleanup(server.server_close)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{server.server_port}"
        self.token = self.call("/api/status")["token"]

    def call(self, path, data=None, token=True):
        headers = {"Content-Type": "application/json"} if data is not None else {}
        if token and data is not None:
            headers["X-Arm-Token"] = self.token
        body = json.dumps({"operator": "review_tab", **data}).encode() if data is not None else None
        with urlopen(Request(self.base + path, data=body, headers=headers), timeout=4) as result:
            return json.load(result)

    def test_review_then_execute(self):
        with self.assertRaises(HTTPError) as blocked:
            self.call("/api/arm", {"confirmed": True}, token=False)
        self.assertEqual(blocked.exception.code, 403)
        selected = self.call("/api/plan", {"text": "夹爪张开一点"})
        action = selected["result"]
        self.assertEqual(action["source"], "本地规则")
        self.assertEqual(selected["state"]["position"], action["start"])
        self.assertEqual(action["automatic"], [5])
        with self.assertRaises(HTTPError):
            self.call("/api/execute", {"plan_id": action["id"]})
        self.call("/api/arm", {"confirmed": True})
        running = self.call("/api/execute", {"plan_id": action["id"]})
        self.assertTrue(running["state"]["moving"])
        stopped = self.call("/api/stop", {})["state"]
        self.assertTrue(stopped["stopped"])
        self.assertEqual(stopped["torque"], [False] * 6)

    def test_cloud_plan_does_not_expose_api_key(self):
        body = self.call("/api/key", {"key": "private-mock-deepseek-token"})
        self.assertTrue(body["state"]["key_set"])
        self.assertNotIn("private-mock-deepseek-token", json.dumps(body))
        with patch("main.cloud_intent", return_value={"moves": [{"axis": "gripper", "op": "open"}]}) as model:
            self.assertEqual(self.call("/api/plan", {"text": "夹爪张开"})["result"]["source"], "DeepSeek")
            self.assertEqual(model.call_args.args[1], "夹爪张开")

    def test_recording_and_retimed_replay_preview(self):
        self.call("/api/record/start", {"name": "两点轨迹"})
        self.assertTrue(self.call("/api/status")["state"]["recording"])
        with self.assertRaises(HTTPError):
            self.call("/api/arm", {"confirmed": True})
        device = self.console.controller.device
        device.position = (*device.position[:-1], device.position[-1] + 50)
        final = self.call("/api/record/save", {})["state"]
        self.assertFalse(final["recording"])
        preview = self.call("/api/record/preview", {"name": "两点轨迹"})["result"]
        self.assertEqual(preview["segments"], 2)
        self.assertEqual(tuple(preview["target"]), device.position)
        returning = self.call("/api/record/preview", {"name": "仿真往返"})["result"]
        self.assertEqual(returning["segments"], 3)


class HostedHttpTests(unittest.TestCase):
    def test_proxy_origin_and_demo_boundaries(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        origin = parse_origin("https://DEMO.EXAMPLE:443/")
        self.assertEqual(origin, "https://demo.example")
        with patch.dict("main.os.environ", {"DEEPSEEK_API_KEY": "local-test-value"}):
            console = Console(storage=Path(directory.name) / "poses.json", hosted=True)
        self.addCleanup(console.close)
        server = Server(console, 0, hosted_origin=origin)
        self.addCleanup(server.server_close)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_port}"

        def call(path, body=None, **headers):
            params = {"Host": "demo.example", **headers}
            if body is not None:
                params["Content-Type"] = "application/json"
                body = json.dumps({"operator": "review_browser_demo", **body}).encode()
            with urlopen(Request(base + path, headers=params, data=body), timeout=4) as response:
                return json.load(response)

        status = call("/api/status")
        self.assertTrue(status["state"]["hosted"])
        self.assertFalse(status["state"]["key_set"])
        with self.assertRaises(HTTPError) as blocked_host:
            call("/api/status", Host="wrong.example")
        self.assertEqual(blocked_host.exception.code, 403)
        headers = {"X-Arm-Token": status["token"], "Origin": origin}
        with self.assertRaises(HTTPError) as blocked_origin:
            call("/api/plan", {"text": "夹爪张开一点"}, **{**headers, "Origin": "https://wrong.example"})
        self.assertEqual(blocked_origin.exception.code, 403)
        with self.assertRaises(HTTPError) as blocked_key:
            call("/api/key", {"key": "another-test-value"}, **headers)
        self.assertEqual(blocked_key.exception.code, 403)
        with self.assertRaises(HTTPError) as blocked_hardware:
            call("/api/connect", {}, **headers)
        self.assertEqual(blocked_hardware.exception.code, 403)
        plan = call("/api/plan", {"text": "夹爪张开一点"}, **headers)["result"]
        self.assertEqual(plan["source"], "本地规则")
        self.assertEqual(plan["automatic"], [5])
        call("/api/arm", {"confirmed": True}, **headers)
        state = call("/api/execute", {"plan_id": plan["id"]}, **headers)["state"]
        self.assertTrue(state["moving"])
        self.assertFalse(call("/api/stop", {}, **headers)["state"]["moving"])
