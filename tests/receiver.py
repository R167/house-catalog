"""A receiver for tests. It checks every message against protocol/ingest.proto.

Run it by itself to try the integration in a real Home Assistant:

    python tests/receiver.py 8099

Then POST /test/code, /test/set with {"paused": true, "down": true, "revoked":
true}, and GET /test/state.
"""

import base64
import hashlib
import importlib
import json
from pathlib import Path
import secrets
import sys
import tempfile
import time

from aiohttp import WSMsgType, web
from google.protobuf import json_format
import grpc_tools
from grpc_tools import protoc

ROOT = Path(__file__).parent.parent
SERVICE = "/house.ingest.v1.IngestService/"
DOMAINS = set(
    [
        "binary_sensor",
        "climate",
        "cover",
        "fan",
        "humidifier",
        "light",
        "lock",
        "media_player",
        "sensor",
        "switch",
        "valve",
    ]
)
UNITS = {
    "KIND_TEMPERATURE": {"UNIT_CELSIUS", "UNIT_FAHRENHEIT"},
    "KIND_HUMIDITY": {"UNIT_PERCENT"},
    "KIND_POWER": {"UNIT_WATT"},
}


def _compile():
    """Return the messages of the .proto, so there is no second copy of them."""
    with tempfile.TemporaryDirectory() as out:
        include = Path(grpc_tools.__file__).parent / "_proto"
        args = ["", f"-I{ROOT / 'protocol'}", f"-I{include}", f"--python_out={out}"]
        if protoc.main([*args, "ingest.proto"]):
            raise RuntimeError("protocol/ingest.proto does not compile")
        sys.path.insert(0, out)
        try:
            return importlib.import_module("ingest_pb2")
        finally:
            sys.path.remove(out)


pb = _compile()


class Refusal(Exception):
    """An error of the protocol."""

    STATUS = {
        "invalid_argument": 400,
        "failed_precondition": 400,
        "unauthenticated": 401,
        "not_found": 404,
        "aborted": 409,
        "resource_exhausted": 429,
        "unavailable": 503,
        "unimplemented": 501,
    }


class Receiver:
    """One source of one house."""

    CLOSE = {
        "restart": 1012,
        "invalid_argument": 4400,
        "unauthenticated": 4401,
        "paused": 4403,
        "aborted": 4409,
        "resource_exhausted": 4429,
        "unavailable": 1011,
    }

    def __init__(self) -> None:
        """Begin with nothing connected."""
        self.old = False  # it knows no connections, only calls
        self.socket: web.WebSocketResponse | None = None
        self.opened: list[float] = []
        self.meanwhile = None  # called once, before the next answer
        self.codes: dict[str, str] = {}  # code: PKCE challenge, or "" for a typed one
        self.key: str | None = None
        self.source = "main-house-ha"
        self.paused = False
        self.down = False
        self.fail: str | None = None
        self.answer: dict = {}  # put into the next answer
        # Which devices have a record: None is all.
        self.records: set[str] | None = None
        self.exchanges: list[dict] = []
        self.reports: list[dict] = []
        self.times: list[float] = []
        self.results: list[dict] = []
        self.order: list[str] = []  # "report" or "result", as they came
        self.wrong: list[str] = []  # what broke the protocol
        self.disconnected = False
        self.devices: list[dict] = []
        self.values: dict[tuple[str, str], dict] = {}
        self.run = ("", 0)
        self.connected: list[str] = []
        self.revision = 0

    def new_code(self) -> str:
        """Return a code for a person to type."""
        code = "".join(
            secrets.choice("0123456789ABCDEFGHJKMNPQRSTVWXYZ") for _ in range(12)
        )
        self.codes[code] = ""
        return code

    def app(self) -> web.Application:
        """Return the server."""
        app = web.Application(client_max_size=4 << 20)
        app.router.add_post(SERVICE + "{method}", self.handle)
        app.router.add_get(SERVICE + "Connect", self.connect)
        app.router.add_get("/approve", self.approve)
        app.router.add_post("/test/code", self.test_code)
        app.router.add_post("/test/set", self.test_set)
        app.router.add_get("/test/state", self.test_state)
        return app

    async def approve(self, request: web.Request) -> web.Response:
        """Approve at once, as an admin would."""
        query = request.query
        assert query["client_id"] == "home-assistant"
        assert query["code_challenge_method"] == "S256"
        code = secrets.token_urlsafe(32)
        self.codes[code] = query["code_challenge"]
        raise web.HTTPFound(
            f"{query['redirect_uri']}?code={code}&state={query['state']}"
        )

    async def handle(self, request: web.Request) -> web.Response:
        """Answer a call as PROTOCOL.md says."""
        if self.down:
            return web.Response(status=502, text="<html>Bad gateway</html>")
        method = request.match_info["method"]
        try:
            if self.fail:
                raise Refusal(self.fail)
            body = await request.read()  # aiohttp has unpacked it
            assert request.headers["Content-Encoding"] == "gzip"
            assert len(body) <= 2 << 20
            message = json.loads(body)
            if method != "Exchange" and (
                not self.key
                or request.headers.get("Authorization") != f"Bearer {self.key}"
            ):
                raise Refusal("unauthenticated")
            return web.json_response(getattr(self, method.lower())(message))
        except Refusal as err:
            code = str(err)
            return web.json_response(
                {"code": code, "message": "As the test wants it"},
                status=Refusal.STATUS[code],
            )

    async def connect(self, request: web.Request) -> web.StreamResponse:
        """Hold a connection, as PROTOCOL.md says."""
        if self.old:
            raise web.HTTPNotFound
        if self.down:
            return web.Response(status=502, text="<html>Bad gateway</html>")
        if not self.key or request.headers["Authorization"] != f"Bearer {self.key}":
            return web.json_response({"code": "unauthenticated"}, status=401)
        socket = web.WebSocketResponse(
            protocols=("house.ingest.v1",), max_msg_size=2 << 20, timeout=1
        )
        await socket.prepare(request)
        if self.socket:
            await self.close("aborted")
        self.socket = socket
        self.opened.append(time.monotonic())
        runs = {report["run"] for report in self.reports}
        async for message in socket:
            if message.type is not WSMsgType.TEXT:
                self.wrong.append("not a text frame")
                break
            if self.down:
                request.transport.abort()
                break
            said = json.loads(message.data)
            self.check(said, pb.FromHouse)
            self.order.append(next(iter(said)))
            if result := said.get("result"):
                self.results.append(result)
                continue
            report = said["report"]
            if report["run"] in runs:
                self.wrong.append("a connection does not begin a new run")
            if report["number"] > 1 and not {"devices", "values"} & report.keys():
                self.wrong.append("a report on a connection says nothing")
            code = self.fail or ("" if self.key else "unauthenticated")
            if code:
                await self.close(code)
                break
            await socket.send_json(self.checked({"report": self.report(report)}))
        if self.socket is socket:
            self.socket = None
        return socket

    async def close(self, code: str) -> None:
        """End the connection."""
        socket, self.socket = self.socket, None
        await socket.close(code=self.CLOSE[code], message=code.encode())

    async def changed(self) -> None:
        """Say what is connected now, as after somebody changed it."""
        answer = {"paused": True} if self.paused else self._answer("")
        await self.socket.send_json(self.checked({"changed": answer}))

    async def command(self, signed: dict) -> None:
        """Pass on a command."""
        await self.socket.send_json(self.checked({"command": signed}))

    def check(self, message: dict, kind: type) -> None:
        """Note what is not in the .proto."""
        try:
            json_format.ParseDict(message, kind())
        except json_format.ParseError as err:
            self.wrong.append(str(err))

    def exchange(self, message: dict) -> dict:
        """Give a key for a code."""
        self.check(message, pb.ExchangeRequest)
        self.exchanges.append(message)
        verifier = message.get("codeVerifier", "")
        code = message["code"] if verifier else message["code"].upper().replace("-", "")
        challenge = self.codes.get(code)
        made = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        if challenge is None or challenge != (verifier and made.decode().rstrip("=")):
            raise Refusal("not_found")
        if message.get("sourceId") not in (None, self.source):
            raise Refusal("failed_precondition")
        del self.codes[code]
        self.key = "hcsk_" + secrets.token_hex(22)[:43]
        self.run = ("", 0)
        return self.checked(
            {
                "key": self.key,
                "sourceId": self.source,
                "sourceName": "Main house",
                "houseName": "Larkspur Lane",
            },
            pb.ExchangeResponse,
        )

    def disconnect(self, message: dict) -> dict:
        """Drop the key."""
        self.check(message, pb.DisconnectRequest)
        self.key, self.disconnected = None, True
        return {}

    def report(self, message: dict) -> dict:
        """Keep a report, and check what a schema cannot."""
        self.check(message, pb.ReportRequest)
        self.reports.append(message)
        self.times.append(time.monotonic())
        run, number = message["run"], message["number"]
        if run != self.run[0]:
            if number != 1 or ("devices" not in message and not self.paused):
                self.wrong.append("a run does not begin with 1 and all devices")
        elif number != self.run[1] + 1:
            self.wrong.append(f"number {number} after {self.run[1]}")
        self.run = (run, number)
        if self.meanwhile:
            meanwhile, self.meanwhile = self.meanwhile, None
            meanwhile()
        if self.paused:
            return self.checked({"paused": True} | self._more(), pb.ReportResponse)
        if devices := message.get("devices"):
            self._devices(devices)
        if values := message.get("values"):
            self._find()
            self._values(values, message["connectedRevision"])
        return self._answer(message["connectedRevision"])

    def _find(self) -> list[str]:
        """Return what has a record."""
        ids = [
            d["id"]
            for d in self.devices
            if self.records is None or d["id"] in self.records
        ]
        if ids != self.connected or not self.revision:
            self.connected, self.revision = ids, self.revision + 1
        return ids

    def _answer(self, revision: str) -> dict:
        out: dict = {}
        ids = self._find()
        if revision != str(self.revision):
            out["connected"] = {"revision": str(self.revision), "ids": ids}
        return self.checked(out | self._more(), pb.ReportResponse)

    def _more(self) -> dict:
        more, self.answer = self.answer, {}
        return more

    def checked(self, answer: dict, kind: type = pb.ToHouse) -> dict:
        """Return the answer, which has to follow the protocol too."""
        json_format.ParseDict(answer, kind())
        return answer

    def _devices(self, message: dict) -> None:
        self.devices = message["devices"]
        places = [place["id"] for place in message["places"]]
        ids = places + [d["id"] for d in self.devices] + [p["id"] for p in self.parts()]
        if len(ids) != len(set(ids)):
            self.wrong.append("an ID is there twice")
        for thing in [*self.devices, *self.parts()]:
            if "place" in thing and thing["place"] not in places:
                self.wrong.append(f"{thing['id']} is in a place that is not listed")
            kind, _, rest = thing["id"].partition(":")
            if kind == "entity_id" and rest.split(".")[0] not in DOMAINS:
                self.wrong.append(f"{thing['id']} is not to be sent")
        shared = {thing["id"] for thing in [*self.devices, *self.parts()]}
        self.values = {k: v for k, v in self.values.items() if k[0] in shared}

    def parts(self) -> list[dict]:
        """Return every part of every device."""
        return [part for device in self.devices for part in device.get("parts", [])]

    def _values(self, message: dict, revision: str) -> None:
        wanted = {
            i
            for d in self.devices
            if d["id"] in self.connected
            for i in [d["id"], *(p["id"] for p in d.get("parts", []))]
        }
        if message["full"]:
            self.values = {}
        for value in message["values"]:
            said = {"yes", "number", "word", "missing"} & value.keys()
            if len(said) != 1 or "at" not in value:
                self.wrong.append(f"{value} does not say one thing and its time")
            if value["id"] not in wanted and revision == str(self.revision):
                self.wrong.append(f"nobody asked for {value['id']}")
            if "number" in value and value.get("unit") not in UNITS[value["kind"]]:
                self.wrong.append(f"{value} has the wrong unit")
            self.values[value["id"], value["kind"]] = value

    def value(self, entity_id: str) -> dict | None:
        """Return what an entity last said."""
        return next(
            (v for (i, _), v in self.values.items() if i == f"entity_id:{entity_id}"),
            None,
        )

    async def test_code(self, request: web.Request) -> web.Response:
        """Make a code."""
        return web.Response(text=self.new_code())

    async def test_set(self, request: web.Request) -> web.Response:
        """Change how it behaves."""
        for name, setting in (await request.json()).items():
            if name == "revoked":
                self.key = None
            elif name in ("paused", "down", "fail"):
                setattr(self, name, setting)
        return web.Response()

    async def test_state(self, request: web.Request) -> web.Response:
        """Show what arrived, without the key."""
        now = time.monotonic()
        return web.json_response(
            {
                "wrong": self.wrong,
                "reports": len(self.reports),
                "runs": len({report["run"] for report in self.reports}),
                "ago": [round(now - at, 2) for at in self.times[-5:]],
                "last": self.reports[-1:],
                "devices": self.devices,
                "values": list(self.values.values()),
                "has_key": bool(self.key),
                "disconnected": self.disconnected,
            }
        )


if __name__ == "__main__":
    web.run_app(Receiver().app(), host="127.0.0.1", port=int(sys.argv[1]))
