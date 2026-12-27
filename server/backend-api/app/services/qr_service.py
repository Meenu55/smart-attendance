"""Signed attendance sessions. The subject document owns the active session."""

import secrets
import time
import jwt
from bson import ObjectId
from fastapi import HTTPException

from app.db.mongo import db
from app.utils.qr_token import QR_TOKEN_TTL_SECONDS, create_qr_token, decode_qr_token


def owned(course_id, teacher_id):
    if not ObjectId.is_valid(course_id) or not ObjectId.is_valid(teacher_id):
        raise HTTPException(400, "Invalid course or teacher ID")
    return {"_id": ObjectId(course_id), "professor_ids": ObjectId(teacher_id)}


def active(course_id, teacher_id, session_id):
    return {
        **owned(course_id, teacher_id),
        "qr_session.id": session_id,
        "qr_session.teacher": ObjectId(teacher_id),
        "qr_session.until": {"$gt": time.time()},
    }


def deadline():
    # Expire abandoned sessions after missed refreshes. A new start replaces
    # the old session and an old refresh can never reopen a stopped session.
    return time.time() + 3 * QR_TOKEN_TTL_SECONDS


async def start_session(course_id, teacher_id, location):
    session = {
        "id": secrets.token_urlsafe(24),
        "teacher": ObjectId(teacher_id),
        "until": deadline(),
        "location": location.model_dump() if location else None,
    }
    result = await db.subjects.update_one(
        owned(course_id, teacher_id), {"$set": {"qr_session": session}}
    )
    if not result.matched_count:
        raise HTTPException(403, "You do not teach this subject")
    return {"session_id": session["id"]}


async def end_session(course_id, teacher_id, session_id):
    await db.subjects.update_one(
        {
            **owned(course_id, teacher_id),
            "qr_session.id": session_id,
            "qr_session.teacher": ObjectId(teacher_id),
        },
        {"$unset": {"qr_session": ""}},
    )


async def generate_qr_for_course(course_id, teacher_id, session_id):
    result = await db.subjects.update_one(
        active(course_id, teacher_id, session_id),
        {"$max": {"qr_session.until": deadline()}},
    )
    if not result.matched_count:
        raise HTTPException(403, "Session inactive. Start a new session.")
    return create_qr_token(course_id, str(teacher_id), session_id)


def verified_claims(token):
    try:
        claims = decode_qr_token(token)
        age = time.time() - claims["timestamp"] / 1000
        if not 0 <= age < QR_TOKEN_TTL_SECONDS:
            raise jwt.ExpiredSignatureError()
        if not all(
            isinstance(claims[k], str) and claims[k]
            for k in ("nonce", "session_id", "teacher_id", "course_id")
        ):
            raise jwt.InvalidTokenError()
        return claims
    except jwt.ExpiredSignatureError:
        raise HTTPException(400, "QR code expired. Scan the current code.")
    except (jwt.InvalidTokenError, TypeError, ValueError, OverflowError):
        raise HTTPException(400, "Invalid QR token")
