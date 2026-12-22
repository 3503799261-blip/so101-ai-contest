"""Local SO-101 text-to-motion console."""

import argparse
from hmac import compare_digest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
from threading import Event, Lock, Thread
from urllib.parse import urlsplit
import webbrowser

from feetech import FeetechArm, HardwareProfile
from intent import MAX_TEXT, cloud_intent, local_intent, resolve
from motion import Controller, MotionError, UPDATE_SECONDS, checked_position
from poses import Poses
from recordings import Recordings
from simulator import SIM_LIMITS, SIM_POSES, SIM_REST, Simulator


ROOT = Path(__file__).resolve().parent
ASSETS = {"/": ("index.html", "text/html"), "/console.js": ("console.js", "text/javascript"),
          "/console.css": ("console.css", "text/css")}
CSP = ("default-src 'self'; img-src 'self' data:; media-src 'self' blob:; "
       "frame-ancestors 'none'; form-action 'self'; base-uri 'none'")


class Console:
    def __init__(self, profile=None, storage=None, hosted=False):
        if profile and hosted:
            raise MotionError("服务器演示只能使用仿真设备。")
        self.controller = Controller()
        self.profile = profile
        self.hosted = hosted
        self.poses = Poses(storage or ROOT / "data" / "poses.json")
        self.recordings = Recordings(self.poses.path.with_name("recordings.json"))
        self.key = "" if hosted else os.environ.get("DEEPSEEK_API_KEY", "").strip()
        self.token = secrets.token_urlsafe(32)
        self.planning = Lock()
        self.done = Event()
        self.scope = profile.usb_serial if profile else "simulator"
        if profile is None:
            self.controller.attach(Simulator(), "六轴仿真", SIM_LIMITS)
        self.routes = {
            "/api/key": self.set_key, "/api/connect": self.connect, "/api/disconnect": self.disconnect,
            "/api/plan": self.plan, "/api/manual": self.manual, "/api/teach": self.teach,
            "/api/arm": self.arm, "/api/execute": self.execute, "/api/heartbeat": self.heartbeat,
            "/api/stop": self.stop, "/api/reset": self.reset,
            "/api/record/start": self.start_recording, "/api/record/save": self.save_recording,
            "/api/record/preview": self.preview_recording,
        }
        self.thread = Thread(target=self.run, name="motion-feedback", daemon=True)
        self.thread.start()

    def run(self):
        while not self.done.wait(UPDATE_SECONDS):
            self.controller.tick()
            with self.controller.lock:
                if self.controller.recording and not self.controller.feedback_error and self.controller.reading:
                    self.recordings.sample(self.controller.reading.position)

    def close(self):
        self.done.set()
        self.thread.join()
        self.controller.disconnect()

    def catalog(self):
        original = {} if self.profile else SIM_POSES
        return {**original, **self.poses.list(self.scope)}

    def status(self):
        with self.controller.lock:
            tracks = self.recordings.names(self.scope)
            if not self.profile:
                tracks = ["仿真往返", *tracks]
            return {**self.controller.status(), "hardware": bool(self.profile), "recording": self.controller.recording,
                    "key_set": bool(self.key), "poses": list(self.catalog()), "recordings": tracks,
                    "hosted": self.hosted}

    def set_key(self, operator, data):
        value = data.get("key")
        if not isinstance(value, str) or not re.fullmatch(r"[!-~]{1,256}", value.strip()):
            raise MotionError("请输入有效的 DeepSeek API 密钥。")
        self.key = value.strip()

    def connect(self, operator, data):
        if not self.profile:
            raise MotionError("当前启动的是仿真模式。")
        device = FeetechArm.open(self.profile)
        try:
            self.controller.attach(device, device.port, self.profile.limits)
        except Exception:
            device.close()
            raise

    def disconnect(self, operator, data):
        if not self.profile:
            raise MotionError("仿真设备随控制台一起运行。")
        with self.controller.lock:
            self.recordings.pending = None
            self.controller.recording = False
            self.controller.disconnect()

    def plan(self, operator, data):
        text = data.get("text")
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= MAX_TEXT:
            raise MotionError("请输入一条 1–240 字的动作指令。")
        if not self.planning.acquire(blocking=False):
            raise MotionError("正在生成另一条动作，请稍后再试。")
        try:
            basis = self.controller.basis(operator)
            poses = self.catalog()
            key = self.key
            if key:
                command = cloud_intent(key, text.strip(), basis, poses)
            else:
                command = local_intent(text, poses)
            target, label, automatic = resolve(command, basis, poses)
            result = self.controller.preview(operator, basis, target, label, automatic)
            return {**result, "source": "DeepSeek" if key else "本地规则"}
        finally:
            self.planning.release()

    def manual(self, operator, data):
        basis = self.controller.basis(operator)
        intent = {"moves": [{"axis": data.get("axis"), "op": "step", "value": data.get("degrees")}]}
        target, label, _ = resolve(intent, basis, {})
        return {**self.controller.preview(operator, basis, target, label), "source": "手动"}

    def teach(self, operator, data):
        basis = self.controller.basis(operator)
        return self.poses.save(self.scope, data.get("name"), basis.position)

    def start_recording(self, operator, data):
        with self.controller.lock:
            basis = self.controller.basis(operator)
            if any(self.controller.reading.torque):
                raise MotionError("手动录制前需要确认六轴已卸力。")
            self.recordings.begin(data.get("name"), basis.position)
            self.controller.recording = True

    def save_recording(self, operator, data):
        with self.controller.lock:
            try:
                reading = self.controller._read()
                if any(reading.torque):
                    raise MotionError("录制结束时检测到力矩已开启。")
                position = checked_position(reading.position, self.controller.limits, "记录位置")
                self.recordings.finish(self.scope, position)
            finally:
                self.controller.recording = self.recordings.pending is not None

    def preview_recording(self, operator, data):
        with self.controller.lock:
            basis = self.controller.basis(operator)
            name = data.get("name")
            if not self.profile and name == "仿真往返":
                waypoints = (SIM_REST, SIM_POSES["前探"], SIM_REST)
            else:
                waypoints = self.recordings.waypoints(self.scope, name)
            result = self.controller.preview(operator, basis, waypoints[-1], f"回放「{name}」", waypoints=waypoints)
            return {**result, "source": "动作录放"}

    def arm(self, operator, data):
        if data.get("confirmed") is not True:
            raise MotionError("请先确认工作区和机械臂支撑。")
        self.controller.arm(operator)

    def execute(self, operator, data):
        self.controller.execute(operator, data.get("plan_id"))

    def heartbeat(self, operator, data):
        self.controller.heartbeat(operator)

    def stop(self, operator, data):
        self.controller.stop()
        with self.controller.lock:
            self.controller.recording = False
            self.recordings.pending = None

    def reset(self, operator, data):
        self.controller.reset()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # API request bodies (including keys and operator instructions) are not logged.
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(8)

    def _send(self, code, content_type, content):
        self.send_response(code)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        try:
            self.wfile.write(content)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def json_response(self, code, **data):
        self._send(code, "application/json", json.dumps(data, ensure_ascii=False).encode("utf-8"))

    def check_origin(self):
        port = self.server.server_port
        host = self.headers.get("Host", "").lower()
        allowed = self.server.hosted_origin
        if allowed:
            if host != urlsplit(allowed).netloc:
                raise PermissionError("请使用部署配置中的演示地址。")
        elif host not in {f"127.0.0.1:{port}", f"localhost:{port}"}:
            raise PermissionError("只允许从本机地址访问。")
        if ("Origin" in self.headers and self.headers["Origin"] != (allowed or f"http://{host}")) or self.headers.get(
            "Sec-Fetch-Site"
        ) == "cross-site":
            raise PermissionError("已拒绝跨站操作。")

    def do_GET(self):
        try:
            self.check_origin()
            path = urlsplit(self.path).path
            console = self.server.console
            if path == "/health":
                self.json_response(200, ok=True)
            elif path == "/api/status":
                self.json_response(200, ok=True, token=console.token, state=console.status())
            elif path in ASSETS:
                filename, content_type = ASSETS[path]
                self._send(200, content_type, (ROOT / "static" / filename).read_bytes())
            else:
                self.json_response(404, error="找不到该资源。")
        except PermissionError as exc:
            self.json_response(403, error=str(exc))

    def do_POST(self):
        console = self.server.console
        try:
            self.check_origin()
            token = self.headers.get("X-Arm-Token", "")
            if not token.isascii() or not compare_digest(token, console.token):
                raise PermissionError("控制页已失效，请刷新。")
            if self.headers.get("Transfer-Encoding") or self.headers.get_content_type() != "application/json":
                raise MotionError("请求需要使用 JSON。")
            length = int(self.headers.get("Content-Length", 0))
            if not 2 <= length <= 4096:
                raise MotionError("请求长度无效。")
            data = json.loads(self.rfile.read(length))
            operator = data.get("operator") if isinstance(data, dict) else None
            if not isinstance(operator, str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,80}", operator):
                raise MotionError("缺少有效的本地控制页标识。")
            path = urlsplit(self.path).path
            if console.hosted and path in {"/api/key", "/api/connect", "/api/teach", "/api/record/start", "/api/record/save"}:
                raise PermissionError("此功能在本机控制台使用。")
            action = console.routes.get(path)
            if action is None:
                self.json_response(404, error="找不到该动作。")
                return
            result = action(operator, data)
            self.json_response(200, ok=True, state=console.status(), result=result)
        except PermissionError as exc:
            self.json_response(403, error=str(exc))
        except (MotionError, ValueError, OSError) as exc:
            self.json_response(409, error=str(exc))


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, console, port, hosted_origin=None, bind="127.0.0.1"):
        if bind != "127.0.0.1" and not console.hosted:
            raise MotionError("实机控制台只能监听本机。")
        if hosted_origin is not None and not console.hosted:
            raise MotionError("外部演示地址只能用于仿真。")
        self.console = console
        self.hosted_origin = hosted_origin
        super().__init__((bind, port), Handler)


def parse_origin(value):
    try:
        if re.fullmatch(r"https?://[A-Za-z0-9.\-\[\]:]+/?", value):
            origin = urlsplit(value)
            port = origin.port
            if origin.hostname and port != 0:
                authority = origin.netloc.lower()
                if (origin.scheme, port) in (("https", 443), ("http", 80)):
                    authority = authority.rsplit(":", 1)[0]
                return f"{origin.scheme}://{authority}"
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("需要完整的 http:// 或 https:// 演示地址，可带端口。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--hardware", type=Path, help="显式加载已确认的实机配置")
    parser.add_argument("--open-browser", action="store_true")
    parser.add_argument("--hosted-origin", type=parse_origin, help="部署仿真演示时浏览器使用的地址")
    parser.add_argument("--container", action="store_true", help="从容器网络提供部署仿真演示")
    args = parser.parse_args()
    if args.container and not args.hosted_origin:
        parser.error("容器模式需要提供演示地址。")
    if args.hosted_origin and args.hardware:
        parser.error("服务器演示只能使用仿真设备。")
    try:
        profile = HardwareProfile.read(args.hardware) if args.hardware else None
        console = Console(profile, hosted=bool(args.hosted_origin))
        try:
            bind = "0.0.0.0" if args.container else "127.0.0.1"
            with Server(console, args.port, hosted_origin=args.hosted_origin, bind=bind) as server:
                url = args.hosted_origin or f"http://127.0.0.1:{server.server_port}"
                print(url, flush=True)
                if args.open_browser:
                    webbrowser.open(url)
                server.serve_forever()
        finally:
            console.close()
    except KeyboardInterrupt:
        pass
    except (MotionError, OSError) as exc:
        parser.exit(2, str(exc) + "\n")


if __name__ == "__main__":
    main()
