"""Authenticated QR session lifecycle and student scans."""

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from app.api.deps import get_current_teacher
from app.api.routes.attendance import mark_signed_scan
from app.core.config import RATE_LIMIT_ATTENDANCE_MARK
from app.core.limiter import limiter
from app.core.security import get_current_user
from app.schemas.qr import (
    QRGenerateResponse,
    QRMarkAttendanceRequest,
    QRMarkAttendanceResponse,
    QRSessionRequest,
)
from app.services.qr_service import start_session, end_session, generate_qr_for_course
from app.utils.qr_token import QR_TOKEN_TTL_SECONDS

qr_router = APIRouter(prefix="/qr", tags=["QR Code"])
qr_attendance_router = APIRouter(prefix="/attendance", tags=["QR Attendance"])


@qr_router.post("/sessions")
async def start(body: QRSessionRequest, teacher=Depends(get_current_teacher)):
    return await start_session(body.course_id, teacher["id"], body.location)


@qr_router.delete("/sessions/{session_id}", status_code=204)
async def stop(session_id: str, course_id: str, teacher=Depends(get_current_teacher)):
    await end_session(course_id, teacher["id"], session_id)


@qr_router.get("/generate", response_model=QRGenerateResponse)
async def generate_qr(
    course_id: str,
    session_id: str,
    response: Response,
    teacher=Depends(get_current_teacher),
):
    response.headers["Cache-Control"] = "no-store"
    token = await generate_qr_for_course(course_id, teacher["id"], session_id)
    return QRGenerateResponse(qr_token=token, expires_in_seconds=QR_TOKEN_TTL_SECONDS)


@qr_attendance_router.post("/qr-mark", response_model=QRMarkAttendanceResponse)
@limiter.limit(RATE_LIMIT_ATTENDANCE_MARK)
async def qr_mark_attendance(
    body: QRMarkAttendanceRequest,
    request: Request,
    response: Response,
    current_user=Depends(get_current_user),
):
    if body.student_id is not None and body.student_id != str(current_user["id"]):
        raise HTTPException(403, "You can only mark attendance for yourself")
    return await mark_signed_scan(body, request, current_user)
