"""Data demo: python seed.py  (atau: flask --app run seed)"""
import random
from datetime import timedelta

from .extensions import db
from .models import (Attendance, AttendanceSession, Course, Enrollment, Notification, Submission, Task, User,
                     ROLE_ADMIN, ROLE_STUDENT, ROLE_TEACHER, METHOD_QR, ST_ALPA, ST_HADIR, ST_IZIN, ST_SAKIT,
                     ST_TERLAMBAT)
from .timeutil import now

NAMES = ["Andi Pratama", "Budi Santoso", "Citra Lestari", "Dewi Anggraini", "Eko Saputra", "Fitri Handayani",
         "Gilang Ramadhan", "Hana Pertiwi", "Indra Wijaya", "Joko Susilo", "Kartika Sari", "Lukman Hakim"]


def _user(username, name, role, password, identifier=None):
    u = User(username=username, full_name=name, role=role, identifier=identifier,
             email=f"{username}@contoh.ac.id")
    u.set_password(password)
    db.session.add(u)
    return u


def seed():
    if User.query.filter_by(username="admin").first():
        print("Data demo sudah ada (user 'admin' ditemukan). Hapus instance/absenqr.db untuk memulai ulang.")
        return
    random.seed(7)
    _user("admin", "Administrator", ROLE_ADMIN, "admin123")
    d1 = _user("dosen1", "Dr. Rina Marlina, M.Kom", ROLE_TEACHER, "dosen123", "198501012010")
    d2 = _user("dosen2", "Ir. Bambang Hartono, M.T", ROLE_TEACHER, "dosen123", "197703152005")
    students = [_user(f"mhs{i + 1}", n, ROLE_STUDENT, "mhs123", f"2305{i + 1:05d}") for i, n in enumerate(NAMES)]
    db.session.flush()

    c1 = Course(code="TI-301", name="Pemrograman Web", description="Flask, REST API, dan basis data.", teacher_id=d1.id)
    c2 = Course(code="TI-205", name="Basis Data Lanjut", description="Normalisasi, indeks, dan optimasi query.", teacher_id=d2.id)
    db.session.add_all([c1, c2])
    db.session.flush()
    for i, s in enumerate(students):
        db.session.add(Enrollment(course_id=c1.id, student_id=s.id))
        if i < 8:
            db.session.add(Enrollment(course_id=c2.id, student_id=s.id))
    db.session.flush()

    # ---- riwayat absensi 6 pertemuan (sudah selesai) ----
    for course, teacher, enrolled in ((c1, d1, students), (c2, d2, students[:8])):
        for n in range(1, 7):
            opened = now() - timedelta(days=7 * (7 - n), hours=2)
            sess = AttendanceSession(course_id=course.id, title=f"Pertemuan {n}", opened_at=opened,
                                     closes_at=opened + timedelta(minutes=90), is_open=False,
                                     created_by=teacher.id, late_after_minutes=15)
            db.session.add(sess)
            db.session.flush()
            for st in enrolled:
                r = random.random()
                if r < 0.72:
                    status, at = ST_HADIR, opened + timedelta(minutes=random.randint(1, 12))
                elif r < 0.84:
                    status, at = ST_TERLAMBAT, opened + timedelta(minutes=random.randint(16, 40))
                elif r < 0.90:
                    status, at = ST_IZIN, opened
                elif r < 0.94:
                    status, at = ST_SAKIT, opened
                else:
                    continue  # alpa (tanpa catatan)
                db.session.add(Attendance(session_id=sess.id, student_id=st.id, status=status, scanned_at=at,
                                          method="manual" if status in (ST_IZIN, ST_SAKIT) else METHOD_QR))

    # ---- tugas ----
    t1 = Task(course_id=c1.id, title="Membuat REST API Sederhana", priority="tinggi", max_score=100,
              description="Buat REST API CRUD dengan Flask dan SQLite. Kumpulkan source code (zip) dan README.",
              deadline=now() - timedelta(days=3), created_by=d1.id)
    t2 = Task(course_id=c1.id, title="Laporan Analisis Kebutuhan", priority="sedang", max_score=100,
              description="Susun dokumen analisis kebutuhan untuk aplikasi pilihan Anda.",
              deadline=now() + timedelta(days=4), created_by=d1.id)
    t3 = Task(course_id=c2.id, title="Normalisasi Studi Kasus Toko Online", priority="sedang", max_score=50,
              description="Normalisasikan tabel transaksi hingga 3NF dan gambarkan ERD.",
              deadline=now() + timedelta(days=2), created_by=d2.id)
    db.session.add_all([t1, t2, t3])
    db.session.flush()
    for i, st in enumerate(students):
        if i < 9:
            late = i in (3, 7)
            sub = Submission(task_id=t1.id, student_id=st.id, content="Terlampir tautan repositori & penjelasan singkat.",
                             submitted_at=t1.deadline + (timedelta(hours=5) if late else -timedelta(hours=random.randint(2, 60))),
                             is_late=late)
            if i < 6:
                sub.score, sub.graded_at, sub.graded_by = random.randint(65, 98), now() - timedelta(days=1), d1.id
                sub.feedback = "Struktur sudah baik. Tambahkan validasi input."
            db.session.add(sub)
    for st in students[:3]:
        db.session.add(Submission(task_id=t2.id, student_id=st.id, content="Draf awal dokumen analisis.",
                                  submitted_at=now() - timedelta(hours=random.randint(1, 20))))

    db.session.add(Notification(user_id=students[0].id, message="Tugas baru di Pemrograman Web: Laporan Analisis Kebutuhan"))
    db.session.commit()
    print("Akun demo:\n  admin / admin123\n  dosen1 / dosen123  (dosen2 juga)\n  mhs1 .. mhs12 / mhs123")
