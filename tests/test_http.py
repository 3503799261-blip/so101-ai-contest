import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import unittest
from unittest.mock import patch

from main import Console, Server


class HttpTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        console = Console(storage=Path(directory.name) / "poses.json")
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
