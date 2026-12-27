"""
Pydantic schemas for the Dynamic QR Code attendance system.

Separate schemas keep validation rules co-located and let FastAPI
auto-generate OpenAPI docs for the new endpoints.
"""

from pydantic import BaseModel, Field


# ── Request Bodies ──────────────────────────────────────────────


class LocationPayload(BaseModel):
    """Optional geo-location sent by the student's device."""

    lat: float = Field(..., ge=-90, le=90)
    lng: float = Field(..., ge=-180, le=180)


class QRSessionRequest(BaseModel):
    course_id: str
    location: LocationPayload | None = None


class QRMarkAttendanceRequest(BaseModel):
    model_config = {"extra": "forbid"}
    qr_token: str = Field(min_length=1, max_length=4096)
    student_id: str | None = None
    location: LocationPayload
    webauthn_credential: dict | None = None


# ── Response Bodies ─────────────────────────────────────────────


class QRGenerateResponse(BaseModel):
    """Returned to the teacher after QR generation."""

    qr_token: str = Field(
        ...,
        description="Signed JWT to be encoded into a QR image",
    )
    expires_in_seconds: int = Field(
        default=10,
        description="Client-side hint: how long the QR is valid",
    )


class QRMarkAttendanceResponse(BaseModel):
    """Returned on successful attendance marking."""

    success: bool = True
    proxy_suspected: bool = False
    distance: float
    message: str = "Attendance marked successfully"
    attendance_id: str = Field(
        ...,
        description="Database ID of the new attendance record",
    )
    course_id: str
    student_id: str


class QRErrorResponse(BaseModel):
    """Generic error envelope (used in OpenAPI examples only)."""

    detail: str
