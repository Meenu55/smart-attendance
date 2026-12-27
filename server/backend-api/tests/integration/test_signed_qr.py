"""Signed QR workflow with real authentication and MongoDB writes."""

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
import pytest_asyncio
from bson import ObjectId

from app.utils.qr_token import decode_qr_token

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def classroom(client, db, login_teacher, student_token_header):
    teacher, course, alice, bob = (ObjectId() for _ in range(4))
    headers = await login_teacher(teacher)
    for student in (alice, bob):
        await db.users.insert_one({"_id": student, "role": "student"})
    await db.subjects.insert_one(
        {
            "_id": course,
            "professor_ids": [teacher],
            "students": [{"student_id": s} for s in (alice, bob)],
        }
    )
    location = {"lat": 10, "lng": 76}
    start = {"course_id": str(course), "location": location}
    response = await client.post("/qr/sessions", headers=headers, json=start)
    assert response.status_code == 200, response.text
    params = {"course_id": str(course), **response.json()}

    async def generate():
        res = await client.get("/qr/generate", headers=headers, params=params)
        assert res.status_code == 200, res.text
        assert res.headers["cache-control"] == "no-store"
        assert res.json()["expires_in_seconds"] > 0
        return res.json()["qr_token"]

    token = await generate()

    async def scan(student=alice, **fields):
        return await client.post(
            "/attendance/qr-mark",
            headers=student_token_header(str(student)),
            json={"qr_token": token, "location": location, **fields},
        )

    return SimpleNamespace(
        client=client,
        headers=headers,
        student_token_header=student_token_header,
        course=course,
        alice=alice,
        bob=bob,
        params=params,
        token=token,
        scan=scan,
        generate=generate,
        start=start,
    )


async def test_shared_code_replay_and_concurrent_refresh(classroom, db):
    c = classroom
    assert decode_qr_token(c.token)["session_id"] == c.params["session_id"]
    other = await c.generate()
    results = await asyncio.gather(c.scan(), c.scan(qr_token=other))
    assert sorted(r.status_code for r in results) == [200, 409]
    assert (await c.scan()).status_code == 409
    assert (await c.scan(c.bob)).status_code == 200
    subject = await db.subjects.find_one({"_id": c.course})
    for student in subject["students"]:
        assert student["attendance"]["present"] == student["attendance"]["total"] == 1
        assert len(student["attendanceRecords"]) == 1
    log = await db.attendance_logs.find_one({"subjectId": c.course})
    assert len(log["students"]) == 2


async def test_reject_invalid_scans(classroom, db, monkeypatch):
    c = classroom
    outsider = ObjectId()
    await db.users.insert_one({"_id": outsider, "role": "student"})
    assert (await c.scan(outsider)).status_code == 403
    assert (await c.scan(student_id=str(c.bob))).status_code == 403
    assert (await c.scan(session_id="fake")).status_code == 422
    assert (await c.scan(qr_token=c.token + "x")).status_code == 400
    with monkeypatch.context() as m:
        m.setattr("app.utils.qr_token.QR_TOKEN_TTL_SECONDS", -1)
        expired = await c.generate()
    assert (await c.scan(qr_token=expired)).status_code == 400
    legacy = await c.client.post(
        "/attendance/mark-qr",
        headers=c.student_token_header(str(c.alice)),
        json={
            "token": "unsigned",
            "subjectId": str(c.course),
            "sessionId": c.params["session_id"],
            "date": datetime.now(timezone.utc).isoformat(),
            "latitude": 10,
            "longitude": 76,
        },
    )
    assert legacy.status_code == 400
    assert (
        await db.subjects.count_documents(
            {"students.attendanceRecords": {"$exists": True}}
        )
        == 0
    )


async def test_session_ownership_and_stop(classroom, login_teacher, db):
    c = classroom
    other = await login_teacher(ObjectId())
    assert (
        await c.client.post("/qr/sessions", headers=other, json=c.start)
    ).status_code == 403
    assert (
        await c.client.get("/qr/generate", headers=other, params=c.params)
    ).status_code == 403
    assert (
        await c.client.get(
            "/qr/generate",
            headers=c.headers,
            params={**c.params, "session_id": "wrong"},
        )
    ).status_code == 403
    stop = await c.client.delete(
        "/qr/sessions/" + c.params["session_id"],
        headers=c.headers,
        params={"course_id": str(c.course)},
    )
    assert stop.status_code == 204
    assert (await c.scan()).status_code == 403
    assert (
        await c.client.get("/qr/generate", headers=c.headers, params=c.params)
    ).status_code == 403
    assert (
        await c.client.post("/qr/sessions", headers=c.headers, json=c.start)
    ).status_code == 200
    assert (await c.scan()).status_code == 403


async def test_student_biometrics_and_distance(classroom, db):
    c = classroom
    await db.users.update_one(
        {"_id": c.alice}, {"$set": {"webauthn_credentials": [{}]}}
    )
    assert (await c.scan()).status_code == 400
    far = await c.scan(c.bob, location={"lat": 20, "lng": 70})
    assert far.json()["proxy_suspected"] is True


async def test_teacher_room_excludes_students(classroom, monkeypatch):
    from unittest.mock import AsyncMock
    from app.services import attendance_socket_service as sockets

    c = classroom
    room = AsyncMock()
    monkeypatch.setattr(sockets.sio, "enter_room", room)
    monkeypatch.setattr(sockets.sio, "emit", AsyncMock())
    data = {"subjectId": str(c.course), "sessionId": c.params["session_id"]}
    student = c.student_token_header(str(c.alice))["Authorization"].split()[1]
    await sockets.handle_join_session("student", {**data, "token": student})
    room.assert_not_awaited()
    teacher = c.headers["Authorization"].split()[1]
    await sockets.handle_join_session("teacher", {**data, "token": teacher})
    room.assert_awaited_once_with("teacher", data["sessionId"])


async def test_abandoned_session_cannot_refresh(classroom, db):
    c = classroom
    await db.subjects.update_one({"_id": c.course}, {"$set": {"qr_session.until": 0}})
    assert (await c.scan()).status_code == 403
    res = await c.client.get("/qr/generate", headers=c.headers, params=c.params)
    assert res.status_code == 403
