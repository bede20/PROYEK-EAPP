import csv
import io
from datetime import timedelta

from flask import (Blueprint, Response, abort, current_app, flash, jsonify, redirect, render_template, request,
                   url_for)
from flask_login import current_user, login_required

from ..extensions import db
from ..models import (METHOD_CARD, METHOD_MANUAL, METHOD_QR, ST_ALPA, STATUS_LABELS, STATUSES, Attendance,
                      AttendanceSession, Enrollment, User)
from ..services import (CheckinError, parse_session_payload, perform_checkin, qr_data_uri, resolve_user_qr,
                        seconds_until_rotation, session_token, student_attendance_summary, verify_session_token)
from ..timeutil import now
from ..utils import audit, base_url, client_ip, course_for_user, notify, roles_required

bp = Blueprint("attendance", __name__)


def _session_for_manage(session_id) -> AttendanceSession:
    sess = db.get_or_404(AttendanceSession, session_id)
    course_for_user(sess.course_id, manage=True)
    return sess


def _float_or_none(v):
    try:
        return float(v) if v not in (None, "") else None
    except ValueError:
        return None


# ---------------------------------------------------------------- sisi dosen
@bp.route("/courses/<int:course_id>/sessions/new", methods=["GET", "POST"])
@roles_required("admin", "dosen")
def new_session(course_id):
    course = course_for_user(course_id, manage=True)
    cfg = current_app.config
    if request.method == "POST":
        f = request.form
        title = f.get("title", "").strip() or f"Pertemuan {len(course.sessions) + 1}"
        try:
            duration = int(f.get("duration", 90))
            rotate = int(f.get("rotate", cfg["QR_DEFAULT_ROTATE_SECONDS"]))
            late = int(f.get("late_after", cfg["QR_DEFAULT_LATE_MINUTES"]))
            radius = int(f["radius"]) if f.get("radius") else None
        except ValueError:
            flash("Durasi, rotasi QR, batas terlambat, dan radius harus berupa angka.", "danger")
            return render_template("attendance/new_session.html", course=course, form=f), 400
        lat, lng = _float_or_none(f.get("lat")), _float_or_none(f.get("lng"))
        errors = []
        if not 5 <= duration <= 600:
            errors.append("Durasi sesi 5-600 menit.")
        if not 10 <= rotate <= 300:
            errors.append("Pergantian QR 10-300 detik.")
        if not 0 <= late <= duration:
            errors.append("Batas terlambat harus antara 0 dan durasi sesi.")
        if radius is not None and (lat is None or lng is None or radius < 10):
            errors.append("Geofence butuh latitude, longitude, dan radius minimal 10 m.")
        if errors:
            for e in errors:
                flash(e, "danger")
            return render_template("attendance/new_session.html", course=course, form=f), 400
        opened = now()
        sess = AttendanceSession(course_id=course.id, title=title, opened_at=opened,
                                 closes_at=opened + timedelta(minutes=duration), rotate_seconds=rotate,
                                 late_after_minutes=late, lat=lat if radius else None, lng=lng if radius else None,
                                 radius_m=radius, created_by=current_user.id)
        db.session.add(sess)
        db.session.flush()
        for st in course.students:
            notify(st.id, f"Sesi absensi dibuka: {course.name} - {title}", url_for("attendance.scan_page"))
        audit("sesi_dibuka", f"{course.code}: {title}")
        db.session.commit()
        return redirect(url_for("attendance.session_view", session_id=sess.id))
    return render_template("attendance/new_session.html", course=course, form={})


@bp.route("/sessions/<int:session_id>")
@roles_required("admin", "dosen")
def session_view(session_id):
    sess = _session_for_manage(session_id)
    return render_template("attendance/session.html", sess=sess, course=sess.course, statuses=STATUSES,
                           labels=STATUS_LABELS, students=sess.course.students)


@bp.route("/sessions/<int:session_id>/close", methods=["POST"])
@roles_required("admin", "dosen")
def close_session(session_id):
    sess = _session_for_manage(session_id)
    sess.is_open = False
    audit("sesi_ditutup", f"{sess.course.code}: {sess.title}")
    db.session.commit()
    flash("Sesi absensi ditutup.", "success")
    return redirect(url_for("attendance.session_view", session_id=sess.id))


@bp.route("/sessions/<int:session_id>/reopen", methods=["POST"])
@roles_required("admin", "dosen")
def reopen_session(session_id):
    sess = _session_for_manage(session_id)
    try:
        extra = max(5, min(240, int(request.form.get("minutes", 15))))
    except ValueError:
        extra = 15
    sess.is_open = True
    sess.closes_at = now() + timedelta(minutes=extra)
    audit("sesi_dibuka_ulang", f"{sess.course.code}: {sess.title} (+{extra} mnt)")
    db.session.commit()
    flash(f"Sesi dibuka kembali selama {extra} menit.", "success")
    return redirect(url_for("attendance.session_view", session_id=sess.id))


@bp.route("/sessions/<int:session_id>/delete", methods=["POST"])
@roles_required("admin", "dosen")
def delete_session(session_id):
    sess = _session_for_manage(session_id)
    cid = sess.course_id
    audit("sesi_dihapus", f"{sess.course.code}: {sess.title}")
    db.session.delete(sess)
    db.session.commit()
    flash("Sesi dihapus.", "info")
    return redirect(url_for("courses.detail", course_id=cid))


@bp.route("/sessions/<int:session_id>/manual", methods=["POST"])
@roles_required("admin", "dosen")
def manual(session_id):
    sess = _session_for_manage(session_id)
    try:
        student_id = int(request.form.get("student_id", ""))
    except ValueError:
        abort(400)
    status = request.form.get("status")
    if status not in STATUSES:
        abort(400)
    if not Enrollment.query.filter_by(course_id=sess.course_id, student_id=student_id).first():
        abort(400)
    rec = Attendance.query.filter_by(session_id=sess.id, student_id=student_id).first()
    note = request.form.get("note", "").strip()[:255] or None
    if rec:
        rec.status, rec.method, rec.note = status, METHOD_MANUAL, note
    else:
        db.session.add(Attendance(session_id=sess.id, student_id=student_id, status=status,
                                  method=METHOD_MANUAL, note=note, ip_address=client_ip()))
    student = db.session.get(User, student_id)
    audit("absen_manual", f"{sess.course.code}/{sess.title}: {student.username} -> {status}")
    db.session.commit()
    flash(f"{student.full_name} dicatat {STATUS_LABELS[status]}.", "success")
    return redirect(url_for("attendance.session_view", session_id=sess.id) + "#rekap")


@bp.route("/sessions/<int:session_id>/export.csv")
@roles_required("admin", "dosen")
def export_session(session_id):
    sess = _session_for_manage(session_id)
    recs = {a.student_id: a for a in sess.attendances}
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["NIM", "Nama", "Status", "Metode", "Waktu scan (UTC)", "Jarak (m)", "Catatan"])
    for st in sess.course.students:
        a = recs.get(st.id)
        if a:
            w.writerow([st.identifier or "", st.full_name, a.status_label, a.method_label,
                        a.scanned_at.strftime("%Y-%m-%d %H:%M:%S") if a.scanned_at else "",
                        round(a.distance_m) if a.distance_m is not None else "", a.note or ""])
        else:
            w.writerow([st.identifier or "", st.full_name, "Alpa" if not sess.is_active else "Belum", "", "", "", ""])
    return Response("\ufeff" + buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=absensi_{sess.id}.csv"})


# ---------------------------------------------------------------- API dosen (live)
@bp.route("/api/sessions/<int:session_id>/qr")
@roles_required("admin", "dosen")
def api_qr(session_id):
    sess = _session_for_manage(session_id)
    if not sess.is_active:
        return jsonify(active=False)
    token = session_token(sess)
    url = f"{base_url()}/a/{sess.id}/{token}"
    return jsonify(active=True, url=url, token=token, image=qr_data_uri(url),
                   expires_in=seconds_until_rotation(sess), rotate=sess.rotate_seconds,
                   closes_in=int((sess.closes_at - now()).total_seconds()))


@bp.route("/api/sessions/<int:session_id>/live")
@roles_required("admin", "dosen")
def api_live(session_id):
    sess = _session_for_manage(session_id)
    recs = {a.student_id: a for a in sess.attendances}
    students = sess.course.students
    rows = []
    for a in sorted(sess.attendances, key=lambda x: x.scanned_at or now(), reverse=True):
        rows.append({"student_id": a.student_id, "name": a.student.full_name, "nim": a.student.identifier or "-",
                     "status": a.status, "status_label": a.status_label, "method": a.method_label,
                     "time": (a.scanned_at + timedelta(hours=current_app.config["TZ_OFFSET_HOURS"])).strftime("%H:%M:%S")
                     if a.scanned_at else "-"})
    present = sum(1 for a in recs.values() if a.status in ("hadir", "terlambat"))
    return jsonify(active=sess.is_active, rows=rows, present=present, total=len(students),
                   closes_in=max(0, int((sess.closes_at - now()).total_seconds())))


@bp.route("/api/sessions/<int:session_id>/scan-card", methods=["POST"])
@roles_required("admin", "dosen")
def api_scan_card(session_id):
    """Dosen memindai kartu QR mahasiswa."""
    sess = _session_for_manage(session_id)
    data = request.get_json(silent=True) or {}
    student = resolve_user_qr(data.get("payload", ""))
    if not student:
        return jsonify(ok=False, message="QR bukan kartu mahasiswa yang valid."), 400
    try:
        rec = perform_checkin(sess, student, METHOD_CARD, ip=client_ip())
    except CheckinError as e:
        return jsonify(ok=False, message=str(e), name=student.full_name), 409
    audit("absen_kartu", f"{sess.course.code}/{sess.title}: {student.username}")
    db.session.commit()
    return jsonify(ok=True, message=f"{student.full_name} - {rec.status_label}", name=student.full_name,
                   status=rec.status)


# ---------------------------------------------------------------- sisi mahasiswa
@bp.route("/scan")
@roles_required("mahasiswa")
def scan_page():
    ids = [e.course_id for e in Enrollment.query.filter_by(student_id=current_user.id)]
    active = [s for s in AttendanceSession.query.filter(AttendanceSession.course_id.in_(ids or [0]),
                                                         AttendanceSession.is_open.is_(True)) if s.is_active]
    done = {a.session_id for a in Attendance.query.filter_by(student_id=current_user.id)}
    return render_template("attendance/scan.html", active=active, done=done)


def _do_scan(sess, token, lat, lng):
    if not verify_session_token(sess, token):
        raise CheckinError("QR sudah kedaluwarsa atau tidak valid. Pindai ulang QR terbaru dari layar dosen.")
    rec = perform_checkin(sess, current_user, METHOD_QR, ip=client_ip(), lat=lat, lng=lng)
    audit("absen_qr", f"{sess.course.code}/{sess.title}: {rec.status}")
    db.session.commit()
    return rec


@bp.route("/api/attendance/scan", methods=["POST"])
@roles_required("mahasiswa")
def api_scan():
    data = request.get_json(silent=True) or {}
    parsed = parse_session_payload(data.get("payload", ""))
    if not parsed:
        return jsonify(ok=False, message="QR tidak dikenali. Pastikan memindai QR absensi dari layar dosen."), 400
    sess = db.session.get(AttendanceSession, parsed[0])
    if not sess:
        return jsonify(ok=False, message="Sesi tidak ditemukan."), 404
    try:
        rec = _do_scan(sess, parsed[1], _float_or_none(data.get("lat")), _float_or_none(data.get("lng")))
    except CheckinError as e:
        return jsonify(ok=False, message=str(e)), 409
    return jsonify(ok=True, status=rec.status, status_label=rec.status_label,
                   message=f"Absensi {sess.course.name} tercatat: {rec.status_label}.",
                   redirect=url_for("courses.detail", course_id=sess.course_id))


@bp.route("/a/<int:session_id>/<token>", methods=["GET", "POST"])
@login_required
def confirm(session_id, token):
    """Tujuan URL di dalam QR (dibuka via kamera bawaan HP). GET = konfirmasi, POST = absen."""
    sess = db.get_or_404(AttendanceSession, session_id)
    if not current_user.is_student:
        return render_template("attendance/confirm.html", sess=sess, token=token, error="Hanya mahasiswa yang dapat absen.")
    if request.method == "POST":
        try:
            rec = _do_scan(sess, token, _float_or_none(request.form.get("lat")), _float_or_none(request.form.get("lng")))
            flash(f"Absensi tercatat: {rec.status_label}.", "success")
            return redirect(url_for("courses.detail", course_id=sess.course_id))
        except CheckinError as e:
            return render_template("attendance/confirm.html", sess=sess, token=token, error=str(e)), 409
    error = None if verify_session_token(sess, token) else "QR sudah kedaluwarsa. Pindai ulang QR terbaru."
    return render_template("attendance/confirm.html", sess=sess, token=token, error=error)


@bp.route("/my-attendance")
@roles_required("mahasiswa")
def history():
    recs = Attendance.query.filter_by(student_id=current_user.id).order_by(Attendance.scanned_at.desc()).limit(200).all()
    return render_template("attendance/history.html", records=recs, summary=student_attendance_summary(current_user))
