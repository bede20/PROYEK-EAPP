import time
from datetime import timedelta

from app.extensions import db
from app.models import (Attendance, AttendanceSession, Course, Enrollment, Submission, Task, User)
from app.services import (CheckinError, haversine_m, parse_session_payload, perform_checkin, resolve_user_qr,
                          session_token, user_qr_payload, verify_session_token)
from app.timeutil import now

from .conftest import login


def _new_session(course, **kw):
    opened = kw.pop("opened_at", now())
    s = AttendanceSession(course_id=course.id, title="Tes", opened_at=opened,
                          closes_at=opened + timedelta(minutes=kw.pop("minutes", 90)), **kw)
    db.session.add(s)
    db.session.commit()
    return s


# ---------------------------------------------------------------- token QR
def test_token_rotation_and_grace(app):
    c = Course.query.first()
    s = _new_session(c, rotate_seconds=30)
    t0 = 1_000_000.0
    tok = session_token(s, t0)
    assert verify_session_token(s, tok, t0)
    assert verify_session_token(s, tok, t0 + 30)       # window berikutnya masih ditoleransi
    assert not verify_session_token(s, tok, t0 + 95)   # sudah kedaluwarsa
    assert not verify_session_token(s, "0000000000000000", t0)


def test_parse_payload():
    assert parse_session_payload("http://192.168.1.5:5000/a/12/abcdef0123456789") == (12, "abcdef0123456789")
    assert parse_session_payload("QRABS:7:ABCDEF0123456789") == (7, "abcdef0123456789")
    assert parse_session_payload("https://contoh.com") is None


def test_user_card_qr_signature(app):
    u = User.query.filter_by(username="mhs1").first()
    payload = user_qr_payload(u)
    assert resolve_user_qr(payload) == u
    assert resolve_user_qr(payload[:-1] + ("0" if payload[-1] != "0" else "1")) is None
    assert resolve_user_qr("QRUSER:9999:abcdef0123456789") is None


def test_haversine():
    assert haversine_m(3.5952, 98.6722, 3.5952, 98.6722) == 0
    assert 100 < haversine_m(3.5952, 98.6722, 3.5962, 98.6722) < 120


# ---------------------------------------------------------------- check-in
def test_checkin_status_and_duplicates(app):
    c = Course.query.filter_by(code="TI-301").first()
    s1 = User.query.filter_by(username="mhs1").first()
    s2 = User.query.filter_by(username="mhs2").first()
    sess = _new_session(c, late_after_minutes=15)
    assert perform_checkin(sess, s1, "qr_sesi").status == "hadir"
    try:
        perform_checkin(sess, s1, "qr_sesi")
        assert False, "harus ditolak"
    except CheckinError:
        pass
    late_sess = _new_session(c, opened_at=now() - timedelta(minutes=30), late_after_minutes=15)
    assert perform_checkin(late_sess, s2, "qr_sesi").status == "terlambat"


def test_checkin_rejects_closed_and_unenrolled(app):
    c = Course.query.filter_by(code="TI-205").first()   # hanya mhs1..mhs8
    outsider = User.query.filter_by(username="mhs12").first()
    sess = _new_session(c)
    try:
        perform_checkin(sess, outsider, "qr_sesi"); assert False
    except CheckinError as e:
        assert "tidak terdaftar" in str(e)
    sess.is_open = False
    db.session.commit()
    try:
        perform_checkin(sess, User.query.filter_by(username="mhs1").first(), "qr_sesi"); assert False
    except CheckinError as e:
        assert "ditutup" in str(e)


def test_geofence(app):
    c = Course.query.filter_by(code="TI-301").first()
    near, far = (User.query.filter_by(username=n).first() for n in ("mhs1", "mhs2"))
    sess = _new_session(c, lat=3.5952, lng=98.6722, radius_m=100)
    try:
        perform_checkin(sess, near, "qr_sesi"); assert False   # tanpa lokasi ditolak
    except CheckinError:
        pass
    assert perform_checkin(sess, near, "qr_sesi", lat=3.5953, lng=98.6722).distance_m < 20
    try:
        perform_checkin(sess, far, "qr_sesi", lat=3.6100, lng=98.6722); assert False
    except CheckinError as e:
        assert "di luar area" in str(e)


# ---------------------------------------------------------------- alur HTTP
def test_full_scan_flow_via_api(app, client):
    c = Course.query.filter_by(code="TI-301").first()
    sess = _new_session(c)
    login(client, "mhs3", "mhs123")
    bad = client.post("/api/attendance/scan", json={"payload": f"http://x/a/{sess.id}/0000000000000000"})
    assert bad.status_code == 409 and not bad.json["ok"]
    good = client.post("/api/attendance/scan", json={"payload": f"http://x/a/{sess.id}/{session_token(sess)}"})
    assert good.status_code == 200 and good.json["status"] == "hadir"
    again = client.post("/api/attendance/scan", json={"payload": f"http://x/a/{sess.id}/{session_token(sess)}"})
    assert again.status_code == 409


def test_confirm_page_via_native_camera_link(app, client):
    c = Course.query.filter_by(code="TI-301").first()
    sess = _new_session(c)
    url = f"/a/{sess.id}/{session_token(sess)}"
    r = client.get(url)                       # belum login -> diarahkan ke login
    assert r.status_code == 302 and "/login" in r.location
    login(client, "mhs4", "mhs123")
    assert b"Konfirmasi kehadiran" in client.get(url).data
    r = client.post(url, follow_redirects=True)
    assert r.status_code == 200
    assert Attendance.query.filter_by(session_id=sess.id, student_id=User.query.filter_by(username="mhs4").first().id).count() == 1


def test_teacher_live_qr_and_card_scan(app, client):
    c = Course.query.filter_by(code="TI-301").first()
    sess = _new_session(c)
    login(client, "dosen1", "dosen123")
    d = client.get(f"/api/sessions/{sess.id}/qr").json
    assert d["active"] and d["image"].startswith("data:image/png;base64,") and f"/a/{sess.id}/" in d["url"]
    student = User.query.filter_by(username="mhs5").first()
    r = client.post(f"/api/sessions/{sess.id}/scan-card", json={"payload": user_qr_payload(student)})
    assert r.status_code == 200 and r.json["ok"]
    live = client.get(f"/api/sessions/{sess.id}/live").json
    assert live["present"] == 1 and live["rows"][0]["name"] == student.full_name
    assert client.post(f"/api/sessions/{sess.id}/scan-card", json={"payload": "QRUSER:1:bad"}).status_code == 400


def test_manual_override(app, client):
    c = Course.query.filter_by(code="TI-301").first()
    sess = _new_session(c)
    st = User.query.filter_by(username="mhs6").first()
    login(client, "dosen1", "dosen123")
    client.post(f"/sessions/{sess.id}/manual", data={"student_id": st.id, "status": "sakit", "note": "surat dokter"})
    rec = Attendance.query.filter_by(session_id=sess.id, student_id=st.id).one()
    assert rec.status == "sakit" and rec.method == "manual"


# ---------------------------------------------------------------- hak akses
def test_role_protection(app, client):
    assert client.get("/").status_code == 302
    login(client, "mhs1", "mhs123")
    assert client.get("/admin/users").status_code == 403
    assert client.get("/courses/new").status_code == 403
    c = Course.query.filter_by(code="TI-205").first()   # mhs1 terdaftar
    assert client.get(f"/courses/{c.id}").status_code == 200
    sess = AttendanceSession.query.filter_by(course_id=c.id).first()
    assert client.get(f"/sessions/{sess.id}").status_code == 403
    assert client.get(f"/courses/{c.id}/report/").status_code == 403


def test_teacher_cannot_touch_other_teachers_course(app, client):
    other = Course.query.filter_by(code="TI-205").first()   # milik dosen2
    login(client, "dosen1", "dosen123")
    assert client.get(f"/courses/{other.id}").status_code == 403
    assert client.post(f"/courses/{other.id}/delete").status_code == 403


def test_login_lockout(app, client):
    for _ in range(3):
        client.post("/login", data={"username": "mhs1", "password": "salah"})
    r = client.post("/login", data={"username": "mhs1", "password": "mhs123"})
    assert r.status_code == 429


def test_inactive_user_cannot_login(app, client):
    u = User.query.filter_by(username="mhs7").first()
    u.active = False
    db.session.commit()
    r = client.post("/login", data={"username": "mhs7", "password": "mhs123"})
    assert r.status_code == 403


# ---------------------------------------------------------------- tugas
def test_task_submission_and_grading(app, client):
    c = Course.query.filter_by(code="TI-301").first()
    login(client, "dosen1", "dosen123")
    deadline = (now() + timedelta(days=2) + timedelta(hours=7)).strftime("%Y-%m-%dT%H:%M")
    r = client.post(f"/courses/{c.id}/tasks/new", data={"title": "Tugas Uji", "description": "x", "deadline": deadline,
                                                         "max_score": "50", "priority": "tinggi", "allow_late": "on"})
    assert r.status_code == 302
    task = Task.query.filter_by(title="Tugas Uji").one()
    client.post("/logout")

    login(client, "mhs9", "mhs123")
    import io
    r = client.post(f"/tasks/{task.id}/submit", data={"content": "jawaban", "file": (io.BytesIO(b"isi file"), "laporan.txt")},
                    content_type="multipart/form-data")
    assert r.status_code == 302
    sub = Submission.query.filter_by(task_id=task.id).one()
    assert not sub.is_late and sub.original_name == "laporan.txt"
    assert client.get(f"/submissions/{sub.id}/download").data == b"isi file"
    bad = client.post(f"/tasks/{task.id}/submit", data={"content": "x", "file": (io.BytesIO(b"MZ"), "virus.exe")},
                      content_type="multipart/form-data", follow_redirects=True)
    assert b"Tipe file tidak diizinkan" in bad.data
    client.post("/logout")

    login(client, "mhs10", "mhs123")
    assert client.get(f"/submissions/{sub.id}/download").status_code == 403   # bukan miliknya
    client.post("/logout")

    login(client, "dosen1", "dosen123")
    assert client.post(f"/submissions/{sub.id}/grade", data={"score": "99", "feedback": "x"}, follow_redirects=True).status_code == 200
    assert db.session.get(Submission, sub.id).score is None   # 99 > max 50 ditolak
    client.post(f"/submissions/{sub.id}/grade", data={"score": "45", "feedback": "bagus"})
    assert db.session.get(Submission, sub.id).score == 45


def test_late_submission_and_block_when_not_allowed(app, client):
    c = Course.query.filter_by(code="TI-301").first()
    t = Task(course_id=c.id, title="Lewat", deadline=now() - timedelta(hours=1), allow_late=False)
    t2 = Task(course_id=c.id, title="Lewat boleh", deadline=now() - timedelta(hours=1), allow_late=True)
    db.session.add_all([t, t2]); db.session.commit()
    login(client, "mhs11", "mhs123")
    client.post(f"/tasks/{t.id}/submit", data={"content": "x"})
    assert Submission.query.filter_by(task_id=t.id).count() == 0
    client.post(f"/tasks/{t2.id}/submit", data={"content": "x"})
    assert Submission.query.filter_by(task_id=t2.id).one().is_late


# ---------------------------------------------------------------- rekap & ekspor
def test_reports_and_exports(app, client):
    c = Course.query.filter_by(code="TI-301").first()
    login(client, "dosen1", "dosen123")
    assert client.get(f"/courses/{c.id}/report/").status_code == 200
    x = client.get(f"/courses/{c.id}/report/export.xlsx")
    assert x.status_code == 200 and x.data[:2] == b"PK"
    assert b"Nama" in client.get(f"/courses/{c.id}/report/export.csv").data
    sess = c.sessions[0]
    assert client.get(f"/sessions/{sess.id}/export.csv").status_code == 200


# ---------------------------------------------------------------- smoke test semua halaman
def test_all_pages_render_for_each_role(app, client):
    c = Course.query.filter_by(code="TI-301").first()
    sess = c.sessions[0]
    task = c.tasks[0]
    pages = {
        "admin": ["/", "/courses/", f"/courses/{c.id}", "/tasks", "/notifications", "/profile", "/admin/users",
                  "/admin/users/new", "/admin/users/import", "/admin/audit", f"/sessions/{sess.id}",
                  f"/tasks/{task.id}", f"/courses/{c.id}/report/", f"/courses/{c.id}/edit", "/courses/new"],
        "dosen1": ["/", "/courses/", f"/courses/{c.id}", f"/courses/{c.id}/sessions/new", f"/sessions/{sess.id}",
                   f"/courses/{c.id}/tasks/new", f"/tasks/{task.id}", f"/tasks/{task.id}/edit", "/tasks",
                   "/tasks?filter=perlu-dinilai", f"/courses/{c.id}/report/", "/my-qr"],
        "mhs1": ["/", "/courses/", f"/courses/{c.id}", f"/tasks/{task.id}", "/tasks", "/tasks?filter=belum", "/scan",
                 "/my-attendance", "/my-qr", "/notifications", "/profile"],
    }
    passwords = {"admin": "admin123", "dosen1": "dosen123", "mhs1": "mhs123"}
    for user, urls in pages.items():
        login(client, user, passwords[user])
        for u in urls:
            r = client.get(u)
            assert r.status_code == 200, f"{user} {u} -> {r.status_code}"
        client.post("/logout")
    assert client.get("/login").status_code == 200
    assert client.get("/register").status_code == 200


def test_register_and_join_course(app, client):
    r = client.post("/register", data={"full_name": "Mahasiswa Baru", "username": "baru01", "identifier": "999001",
                                       "password": "rahasia1", "confirm": "rahasia1"})
    assert r.status_code == 302
    login(client, "baru01", "rahasia1")
    code = Course.query.filter_by(code="TI-301").first().join_code
    client.post("/courses/join", data={"join_code": code.lower()})
    assert Enrollment.query.filter_by(student_id=User.query.filter_by(username="baru01").first().id).count() == 1


def test_admin_user_management(app, client):
    login(client, "admin", "admin123")
    csv_data = b"username,full_name,identifier,email,role,password\nimp01,Impor Satu,880001,a@b.c,mahasiswa,\nmhs1,Dupe,880002,,mahasiswa,abcdef\n"
    import io
    client.post("/admin/users/import", data={"file": (io.BytesIO(csv_data), "u.csv")}, content_type="multipart/form-data")
    assert User.query.filter_by(username="imp01").count() == 1
    imp = User.query.filter_by(username="imp01").one()
    assert imp.check_password("880001")
    client.post(f"/admin/users/{imp.id}/toggle")
    assert db.session.get(User, imp.id).active is False
    client.post(f"/admin/users/{imp.id}/delete")
    assert User.query.filter_by(username="imp01").count() == 0
