"""The launcher landing in front of the server relay. This is the external path."""

from __future__ import annotations

import json
import urllib.request
from urllib.parse import parse_qs, urlparse

from proto.net_pb2 import (
    GetMailsReq,
    PlayerLoginReq,
    PlayerLoginRsp,
    PlayerPingReq,
    StatusCode,
    VerifyLoginTokenReq,
)

from framework.harness import HopProcess, ServerProcess
from framework.report import Report
from framework.wire import GameClient


def run(report: Report, server: ServerProcess, hop: HopProcess) -> None:
    print("external landing", flush=True)
    name_body = json.dumps(
        {"username": f"hop{server.relay_port}", "password": "password1"}
    ).encode()
    req = urllib.request.Request(
        f"http://127.0.0.1:{hop.http_port}/api/login",
        data=name_body,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode())
    except Exception as exc:
        report.check("login through landing", False, str(exc))
        return
    qs = parse_qs(urlparse(data.get("successUrl") or "").query)
    uid = (qs.get("uid") or [None])[0]
    token = (qs.get("userToken") or [None])[0]
    report.expect("login through landing", bool(uid and token))
    if not uid:
        return
    client = GameClient("127.0.0.1", hop.game_port)
    try:
        verify = VerifyLoginTokenReq()
        verify.sdk_uid = uid
        verify.login_token = token
        client.send(1001, verify)
        if client.until(1002) is None:
            report.check("game socket through landing", False, "no verify")
            return
        client.send(1003, PlayerLoginReq())
        pkt = client.until(1004)
        if pkt is None:
            report.check("game socket through landing", False, "no login")
            return
        login = PlayerLoginRsp()
        login.ParseFromString(pkt[3])
        report.expect(
            "game socket through landing",
            login.status == StatusCode.StatusCode_OK and pkt[1] == 0,
            f"status={login.status} seq={pkt[1]} scene={login.scene_id}",
        )
        pings = []
        for i in range(5):
            ping = PlayerPingReq()
            ping.client_time_ms = i
            client.send(1007, ping)
            got = client.until(1008)
            if got is None:
                pings.append(None)
                break
            pings.append(got[1])
        report.expect(
            "landing does not repeat pings",
            pings == [0, 0, 0, 0, 0],
            str(pings),
        )
        before = len([item for item in client.seen if item[0] == 1122])
        client.send(1121, GetMailsReq())
        client.until(1122)
        after = len([item for item in client.seen if item[0] == 1122])
        report.expect(
            "landing does not repeat a response",
            after - before == 1,
            f"got {after - before}",
        )
    finally:
        client.close()
