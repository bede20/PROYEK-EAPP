"""Logika bisnis inti: token QR dinamis, check-in, geofence, rekap absensi & nilai."""
import base64
import hashlib
import hmac
import io
import math
import re
import time
from datetime import timedelta

import qrcode
from flask import current_app
from sqlalchemy.exc import IntegrityError

from .extensions import db
from .models import (METHOD_CARD, METHOD_MANUAL, METHOD_QR, ST_ALPA, ST_HADIR, ST_IZIN, ST_SAKIT,
                     ST_TERLAMBAT, Attendance, AttendanceSession, Course, Enrollment, Submission, Task, User)
from .timeutil import now


# =============================================================================
# QR sesi (dinamis, berganti tiap N detik)
# =============================================================================
def _sig(secret: str, message: str, length: int = 16) -> str:
    return hmac.new(secret.encode(), message.encode(), hashlib.sha256).hexdigest()[:length]


def session_token(sess: AttendanceSession, ts: float = None) -> str:
    ts = time.time() if ts is None else ts
    window = int(ts // sess.rotate_seconds)
    return _sig(sess.token_secret, f"{sess.id}:{window}")


def verify_session_token(sess: AttendanceSession, token: str, ts: float = None) -> bool:
    """Token valid untuk window sekarang & window sebelumnya (toleransi jaringan/scan lambat)."""
    ts = time.time() if ts is None else ts
    window = int(ts // sess.rotate_seconds)
    token = (token or "").strip().lower()
    return any(hmac.compare_digest(_sig(sess.token_secret, f"{sess.id}:{w}"), token)
               for w in (window, window - 1))


def seconds_until_rotation(sess: AttendanceSession, ts: float = None) -> int:
    ts = time.time() if ts is None else ts
    return max(1, int(sess.rotate_seconds - (ts % sess.rotate_seconds)))


_URL_RE = re.compile(r"/a/(\d+)/([0-9a-fA-F]{16})\b")
_RAW_RE = re.compile(r"^QRABS:(\d+):([0-9a-fA-F]{16})$")


def parse_session_payload(payload: str):
    """Ambil (session_id, token) dari URL QR atau format mentah 'QRABS:id:token'."""
    payload = (payload or "").strip()
    m = _URL_RE.search(payload) or _RAW_RE.match(payload)
    if not m:
        return None
    return int(m.group(1)), m.group(2).lower()


# =============================================================================
# QR kartu mahasiswa (statis, ditandatangani)
# =============================================================================
def user_qr_payload(user: User) -> str:
    sig = _sig(current_app.config["SECRET_KEY"] + user.qr_secret, f"user:{user.id}")
    return f"QRUSER:{user.id}:{sig}"


def resolve_user_qr(payload: str):
    m = re.match(r"^QRUSER:(\d+):([0-9a-f]{16})$", (payload or "").strip())
    if not m:
        return None
    user = db.session.get(User, int(m.group(1)))
    if not user:
        return None
    expected = _sig(current_app.config["SECRET_KEY"] + user.qr_secret, f"user:{user.id}")
    return user if hmac.compare_digest(expected, m.group(2)) else None


def qr_data_uri(text: str, box_size: int = 9) -> str:
    img = qrcode.make(text, box_size=box_size, border=2)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


# =============================================================================
# Check-in
# =============================================================================
class CheckinError(Exception):
    """Pesan error ditampilkan langsung ke pengguna."""


def haversine_m(lat1, lon1, lat2, lon2) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def perform_checkin(sess: AttendanceSession, student: User, method: str, ip=None, lat=None, lng=None) -> Attendance:
    if not student.is_student:
        raise CheckinError("Hanya akun mahasiswa yang dapat melakukan absensi.")
    if not student.active:
        raise CheckinError("Akun tidak aktif.")
    if not sess.is_active:
        raise CheckinError("Sesi absensi sudah ditutup.")
    if not Enrollment.query.filter_by(course_id=sess.course_id, student_id=student.id).first():
        raise CheckinError("Anda tidak terdaftar di kelas ini.")

    existing = Attendance.query.filter_by(session_id=sess.id, student_id=student.id).first()
    if existing:
        raise CheckinError(f"Anda sudah tercatat pada sesi ini dengan status {existing.status_label}.")

    distance = None
    if sess.has_geofence and method == METHOD_QR:
        if lat is None or lng is None:
            raise CheckinError("Sesi ini mewajibkan lokasi. Izinkan akses lokasi di browser lalu coba lagi.")
        distance = haversine_m(sess.lat, sess.lng, float(lat), float(lng))
        if distance > sess.radius_m:
            raise CheckinError(f"Anda berada di luar area absensi ({int(distance)} m dari titik, batas {sess.radius_m} m).")

    late = now() > sess.opened_at + timedelta(minutes=sess.late_after_minutes)
    record = Attendance(session_id=sess.id, student_id=student.id, method=method, ip_address=ip,
                        status=ST_TERLAMBAT if late else ST_HADIR,
                        lat=float(lat) if lat is not None else None,
                        lng=float(lng) if lng is not None else None, distance_m=distance)
    db.session.add(record)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        raise CheckinError("Anda sudah tercatat pada sesi ini.")
    return record


# =============================================================================
# Rekap
# =============================================================================
def attendance_matrix(course: Course):
    """Matriks mahasiswa x sesi. Sesi yang sudah berakhir tanpa catatan dihitung Alpa."""
    sessions = sorted(course.sessions, key=lambda s: s.opened_at)
    students = course.students
    ids = [s.id for s in sessions]
    records = {}
    if ids:
        for a in Attendance.query.filter(Attendance.session_id.in_(ids)):
            records[(a.session_id, a.student_id)] = a
    closed_ids = {s.id for s in sessions if not s.is_active}

    rows, totals = [], {ST_HADIR: 0, ST_TERLAMBAT: 0, ST_IZIN: 0, ST_SAKIT: 0, ST_ALPA: 0}
    for st in students:
        cells, counts = [], {k: 0 for k in totals}
        for s in sessions:
            rec = records.get((s.id, st.id))
            if rec:
                status = rec.status
            elif s.id in closed_ids:
                status = ST_ALPA
            else:
                status = None
            if status:
                counts[status] += 1
            cells.append(status)
        total_closed = len(closed_ids) or 0
        present = counts[ST_HADIR] + counts[ST_TERLAMBAT]
        pct = round(present / total_closed * 100) if total_closed else 0
        rows.append({"student": st, "cells": cells, "counts": counts, "pct": pct})
        for k, v in counts.items():
            totals[k] += v
    per_session = []
    for idx, s in enumerate(sessions):
        present = sum(1 for r in rows if r["cells"][idx] in (ST_HADIR, ST_TERLAMBAT))
        per_session.append({"session": s, "present": present, "total": len(students)})
    return {"sessions": sessions, "rows": rows, "totals": totals, "per_session": per_session}


def student_attendance_summary(student: User):
    """Ringkasan kehadiran mahasiswa per kelas."""
    out = []
    for e in Enrollment.query.filter_by(student_id=student.id):
        course = e.course
        closed = [s for s in course.sessions if not s.is_active]
        recs = {a.session_id: a for a in Attendance.query.filter_by(student_id=student.id)
                .filter(Attendance.session_id.in_([s.id for s in course.sessions] or [0]))}
        counts = {k: 0 for k in (ST_HADIR, ST_TERLAMBAT, ST_IZIN, ST_SAKIT, ST_ALPA)}
        for s in closed:
            counts[recs[s.id].status if s.id in recs else ST_ALPA] += 1
        present = counts[ST_HADIR] + counts[ST_TERLAMBAT]
        out.append({"course": course, "total": len(closed), "counts": counts, "present": present,
                    "pct": round(present / len(closed) * 100) if closed else 0})
    return out


def task_grade_matrix(course: Course):
    tasks = list(course.tasks)
    students = course.students
    subs = {}
    if tasks:
        for s in Submission.query.filter(Submission.task_id.in_([t.id for t in tasks])):
            subs[(s.task_id, s.student_id)] = s
    rows = []
    for st in students:
        cells, scored = [], []
        for t in tasks:
            sub = subs.get((t.id, st.id))
            cells.append(sub)
            if sub and sub.is_graded:
                scored.append(sub.score / t.max_score * 100)
        rows.append({"student": st, "cells": cells,
                     "avg": round(sum(scored) / len(scored), 1) if scored else None,
                     "submitted": sum(1 for c in cells if c)})
    return {"tasks": tasks, "rows": rows}


def student_task_status(task: Task, sub):
    """Label status tugas dari sudut pandang mahasiswa."""
    if sub and sub.is_graded:
        return "dinilai"
    if sub:
        return "terlambat" if sub.is_late else "dikumpulkan"
    return "lewat tenggat" if task.is_overdue else "belum"
