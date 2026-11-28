"""Login, sequence rules, and the systems a new account requests."""

from __future__ import annotations

import json
import time
import urllib.request
from urllib.parse import parse_qs, urlparse

from proto.net_pb2 import (
    FriendReq,
    GachaListReq,
    GetAchieveOneGroupReq,
    GetArchiveInfoReq,
    GetLifeInfoReq,
    GetMailsReq,
    PlayerAbilityListReq,
    PlayerLoginReq,
    PlayerLoginRsp,
    PlayerMainDataReq,
    PlayerMainDataRsp,
    PlayerPingReq,
    PlayerPingRsp,
    SceneProcessListReq,
    StatusCode,
    TutorialReq,
    TutorialRsp,
    VerifyLoginTokenReq,
    VerifyLoginTokenRsp,
    WorldLevelAchieveListReq,
)

from framework.harness import ServerProcess
from framework.report import Report
from framework.wire import NOSEQ, GameClient

# Request id, response id, builder. These are the bursts a new account sends.
SYSTEMS = (
    ("mail", 1121, 1122, GetMailsReq),
    ("archive", 1213, 1214, GetArchiveInfoReq),
    ("life", 1369, 1370, GetLifeInfoReq),
    ("gacha", 1443, 1444, GachaListReq),
    ("world achieve", 1523, 1524, WorldLevelAchieveListReq),
    ("ability", 1611, 1612, PlayerAbilityListReq),
    ("tutorial", 1589, 1590, TutorialReq),
    ("friends", 1739, 1740, FriendReq),
    ("scene progress", 1871, 1872, SceneProcessListReq),
)


def run(report: Report, server: ServerProcess) -> None:
    print("packets", flush=True)
    account = _account(report, server)
    if account is None:
        return
    uid, token = account
    client = GameClient("127.0.0.1", server.game_port)
    try:
        _login(report, client, uid, token)
        _systems(report, client)
        _sequence(report, client)
        _no_repeat(report, client)
    finally:
        client.close()
    _reconnect_rejected(report, server, uid, token)


def _account(report: Report, server: ServerProcess):
    name = f"fw{int(time.time()) % 100000}"
    body = json.dumps({"username": name, "password": "password1"}).encode()
    req = urllib.request.Request(
        f"http://127.0.0.1:{server.http_port}/api/login",
        data=body,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode())
    except Exception as exc:
        report.check("create account", False, str(exc))
        return None
    qs = parse_qs(urlparse(data.get("successUrl") or "").query)
    uid = (qs.get("uid") or [None])[0]
    token = (qs.get("userToken") or [None])[0]
    report.expect("create account", bool(data.get("success") and uid and token), str(data)[:200])
    if not uid:
        return None
    return uid, token


def _login(report: Report, client: GameClient, uid: str, token: str) -> None:
    verify = VerifyLoginTokenReq()
    verify.sdk_uid = uid
    verify.login_token = token
    client.send(1001, verify)
    pkt = client.until(1002)
    if pkt is None:
        report.check("verify token", False, "no response")
        return
    rsp = VerifyLoginTokenRsp()
    rsp.ParseFromString(pkt[3])
    report.expect(
        "verify token",
        rsp.status == StatusCode.StatusCode_OK and pkt[1] == 0,
        f"status={rsp.status} seq={pkt[1]}",
    )
    client.send(1003, PlayerLoginReq())
    pkt = client.until(1004)
    if pkt is None:
        report.check("new account login scene", False, "no response")
        return
    login = PlayerLoginRsp()
    login.ParseFromString(pkt[3])
    report.expect(
        "new account login scene",
        login.status == StatusCode.StatusCode_OK and login.scene_id == 100 and pkt[1] == 0,
        f"status={login.status} scene={login.scene_id} seq={pkt[1]}",
    )
    client.send(1005, PlayerMainDataReq())
    pkt = client.until(1006, timeout=12)
    if pkt is None:
        report.check("player main data", False, "no response")
        return
    main = PlayerMainDataRsp()
    main.ParseFromString(pkt[3])
    report.expect(
        "player main data",
        main.status == StatusCode.StatusCode_OK and main.scene_id == 100 and pkt[1] == 0,
        f"status={main.status} scene={main.scene_id} seq={pkt[1]}",
    )


def _systems(report: Report, client: GameClient) -> None:
    for name, req_id, rsp_id, cls in SYSTEMS:
        message = cls()
        if name == "life":
            message.life_type = 1
        if name == "achieve group":
            message.group_id = 60010000
        client.send(req_id, message)
        pkt = client.until(rsp_id)
        if pkt is None:
            report.check(name, False, "no response")
            continue
        report.expect(name, _status_ok(pkt[3]), f"msg={pkt[0]} seq={pkt[1]}")
    group = GetAchieveOneGroupReq()
    group.group_id = 60020000
    before = len(client.seen)
    client.send(1761, group)
    pkt = client.until(1762)
    extra = [item for item in client.seen[before:] if item[0] == 1762]
    report.expect(
        "one achieve group response",
        pkt is not None and len(extra) == 1,
        f"responses={len(extra)}",
    )


def _sequence(report: Report, client: GameClient) -> None:
    for _ in range(3):
        ping = PlayerPingReq()
        ping.client_time_ms = int(time.time() * 1000)
        client.send(1007, ping)
        pkt = client.until(1008)
        if pkt is None:
            report.check("ping sequence", False, "no response")
            return
        rsp = PlayerPingRsp()
        rsp.ParseFromString(pkt[3])
        if rsp.status != StatusCode.StatusCode_OK or pkt[1] != 0:
            report.check("ping sequence", False, f"status={rsp.status} seq={pkt[1]}")
            return
    ordered = [seq for msg, seq, _pkt in client.seen if msg not in NOSEQ]
    gaps = [
        (ordered[i], ordered[i + 1])
        for i in range(len(ordered) - 1)
        if ordered[i + 1] != ordered[i] + 1
    ]
    report.expect("data sequence has no gaps", not gaps, str(gaps[:6]))
    report.check("ping sequence", True)


def _no_repeat(report: Report, client: GameClient) -> None:
    before = len([item for item in client.seen if item[0] == 1740])
    client.send(1739, FriendReq())
    end = time.time() + 2
    while time.time() < end:
        pkt = client.recv(0.3)
        if pkt is None:
            break
    after = len([item for item in client.seen if item[0] == 1740])
    report.expect("one friend response per request", after - before == 1, f"got {after - before}")


def _reconnect_rejected(report: Report, server: ServerProcess, uid: str, token: str) -> None:
    client = GameClient("127.0.0.1", server.game_port)
    try:
        verify = VerifyLoginTokenReq()
        verify.sdk_uid = uid
        verify.login_token = token
        login = PlayerLoginReq()
        login.is_reconnect = True
        login.server_seq_id = 40
        client.send(1001, verify)
        if client.until(1002) is None:
            report.check("reconnect is rejected", False, "no verify")
            return
        client.send(1003, login)
        pkt = client.until(1004)
        if pkt is None:
            report.check("reconnect is rejected", False, "no login response")
            return
        rsp = PlayerLoginRsp()
        rsp.ParseFromString(pkt[3])
        report.expect(
            "reconnect is rejected",
            rsp.status == StatusCode.StatusCode_FAIL and pkt[1] == 0,
            f"status={rsp.status} seq={pkt[1]}",
        )
    finally:
        client.close()


def _status_ok(body: bytes) -> bool:
    # Field 1 of these replies is StatusCode. OK is 1.
    return body.startswith(b"\x08\x01") or b"\x08\x01" in body[:8]
