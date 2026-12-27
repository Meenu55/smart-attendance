import React from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import api from "../../api/axiosClient";
import StartAttendanceModal from "./StartAttendanceModal";
import MarkWithQR from "../../students/pages/MarkWithQR";

vi.mock("../../api/axiosClient", () => ({
  default: { get: vi.fn(), post: vi.fn(), delete: vi.fn() },
}));
vi.mock("../../api/teacher", () => ({ fetchSubjectStudents: async () => [] }));
vi.mock("../../socket", () => ({
  default: { connected: true, emit: vi.fn(), on: vi.fn(), off: vi.fn() },
}));
vi.mock("qrcode.react", () => ({ QRCodeCanvas: ({ value }) => <output>{value}</output> }));
vi.mock("../../students/components/QRScanner", () => ({
  default: ({ onScanSuccess }) => <button onClick={() => onScanSuccess("exact.signed.text")}>Scan</button>,
}));
vi.mock("../../api/webauthn", () => ({ authenticateDevice: async () => ({ id: "proof" }) }));
vi.mock("../DeviceBindingOtpModal", () => ({ default: () => null }));

beforeEach(() => {
  vi.stubGlobal("navigator", {
    geolocation: { getCurrentPosition: (done) => done({ coords: { latitude: 10, longitude: 76 } }) },
  });
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.resetAllMocks();
});

it("uses the server session and drops the old QR when refresh fails", async () => {
  vi.useFakeTimers();
  api.post.mockResolvedValue({ data: { session_id: "issued" } });
  api.get.mockResolvedValueOnce({ data: { qr_token: "signed", expires_in_seconds: 5 } })
    .mockRejectedValueOnce(new Error("offline"));
  render(<StartAttendanceModal subjectId="course" onClose={vi.fn()} />);
  await act(async () => fireEvent.click(screen.getByText("Generate QR")));
  expect(api.post).toHaveBeenCalledWith("/qr/sessions", {
    course_id: "course", location: { lat: 10, lng: 76 },
  });
  expect(api.get).toHaveBeenCalledWith("/qr/generate", expect.objectContaining({
    params: { course_id: "course", session_id: "issued" },
  }));
  expect(screen.getByText("signed")).toBeInTheDocument();
  await act(async () => vi.advanceTimersByTimeAsync(5000));
  expect(screen.queryByText("signed")).toBeNull();
  expect(screen.getByText(/QR unavailable/)).toBeInTheDocument();
  await act(async () => fireEvent.click(screen.getByText("Stop & save")));
  expect(api.delete).toHaveBeenCalledWith("/qr/sessions/issued", { params: { course_id: "course" } });
});

it("submits the unmodified scan with location and device proof, without identity claims", async () => {
  api.post.mockResolvedValue({ data: { success: true } });
  render(<MemoryRouter><MarkWithQR /></MemoryRouter>);
  fireEvent.click(screen.getByText("Allow Location & Scan"));
  fireEvent.click(screen.getByText("Scan"));
  expect(await screen.findByText(/marked successfully/)).toBeInTheDocument();
  expect(api.post).toHaveBeenCalledExactlyOnceWith("/attendance/qr-mark", {
    qr_token: "exact.signed.text", location: { lat: 10, lng: 76 },
    webauthn_credential: { id: "proof" },
  });
});

it("reports a duplicate without showing a second success", async () => {
  api.post.mockRejectedValue({
    response: { status: 409, data: { detail: "Attendance already marked for today" } },
  });
  render(<MemoryRouter><MarkWithQR /></MemoryRouter>);
  fireEvent.click(screen.getByText("Allow Location & Scan"));
  fireEvent.click(screen.getByText("Scan"));
  expect(await screen.findByText("Already Marked!")).toBeInTheDocument();
  expect(screen.queryByText(/marked successfully/)).toBeNull();
});
