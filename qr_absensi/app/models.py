import secrets
import string

from flask_login import UserMixin
from sqlalchemy import UniqueConstraint
from werkzeug.security import check_password_hash, generate_password_hash

from .extensions import db
from .timeutil import now

# ---- Konstanta ---------------------------------------------------------------
ROLE_ADMIN, ROLE_TEACHER, ROLE_STUDENT = "admin", "dosen", "mahasiswa"
ROLES = [ROLE_ADMIN, ROLE_TEACHER, ROLE_STUDENT]
ROLE_LABELS = {ROLE_ADMIN: "Admin", ROLE_TEACHER: "Dosen / Pengajar", ROLE_STUDENT: "Mahasiswa"}

ST_HADIR, ST_TERLAMBAT, ST_IZIN, ST_SAKIT, ST_ALPA = "hadir", "terlambat", "izin", "sakit", "alpa"
STATUSES = [ST_HADIR, ST_TERLAMBAT, ST_IZIN, ST_SAKIT, ST_ALPA]
STATUS_LABELS = {ST_HADIR: "Hadir", ST_TERLAMBAT: "Terlambat", ST_IZIN: "Izin", ST_SAKIT: "Sakit", ST_ALPA: "Alpa"}

METHOD_QR, METHOD_CARD, METHOD_MANUAL = "qr_sesi", "kartu_qr", "manual"
METHOD_LABELS = {METHOD_QR: "Scan QR sesi", METHOD_CARD: "Scan kartu mahasiswa", METHOD_MANUAL: "Input manual"}


def _join_code() -> str:
    alphabet = string.ascii_uppercase + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(6))


# ---- Pengguna ----------------------------------------------------------------
class User(UserMixin, db.Model):
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(50), unique=True, nullable=False, index=True)
    full_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(120))
    identifier = db.Column(db.String(30), unique=True)  # NIM / NIP
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, default=ROLE_STUDENT)
    active = db.Column(db.Boolean, nullable=False, default=True)
    qr_secret = db.Column(db.String(64), nullable=False, default=lambda: secrets.token_hex(16))
    created_at = db.Column(db.DateTime, default=now)
    last_login = db.Column(db.DateTime)

    @property
    def is_active(self):  # dipakai Flask-Login
        return self.active

    def set_password(self, raw: str):
        self.password_hash = generate_password_hash(raw)

    def check_password(self, raw: str) -> bool:
        return check_password_hash(self.password_hash, raw)

    @property
    def is_admin(self):
        return self.role == ROLE_ADMIN

    @property
    def is_teacher(self):
        return self.role == ROLE_TEACHER

    @property
    def is_student(self):
        return self.role == ROLE_STUDENT

    @property
    def role_label(self):
        return ROLE_LABELS.get(self.role, self.role)

    @property
    def initials(self):
        parts = self.full_name.split()
        return "".join(p[0] for p in parts[:2]).upper() or "?"

    def __repr__(self):
        return f"<User {self.username} ({self.role})>"


# ---- Kelas -------------------------------------------------------------------
class Course(db.Model):
    __tablename__ = "courses"
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(20), unique=True, nullable=False)
    name = db.Column(db.String(150), nullable=False)
    description = db.Column(db.Text)
    teacher_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    join_code = db.Column(db.String(10), unique=True, nullable=False, default=_join_code)
    created_at = db.Column(db.DateTime, default=now)

    teacher = db.relationship("User", backref="courses_taught")
    enrollments = db.relationship("Enrollment", backref="course", cascade="all, delete-orphan")
    sessions = db.relationship("AttendanceSession", backref="course", cascade="all, delete-orphan",
                               order_by="AttendanceSession.opened_at")
    tasks = db.relationship("Task", backref="course", cascade="all, delete-orphan", order_by="Task.deadline")

    @property
    def students(self):
        return sorted((e.student for e in self.enrollments), key=lambda u: u.full_name.lower())

    def regenerate_join_code(self):
        self.join_code = _join_code()


class Enrollment(db.Model):
    __tablename__ = "enrollments"
    __table_args__ = (UniqueConstraint("course_id", "student_id", name="uq_enroll"),)
    id = db.Column(db.Integer, primary_key=True)
    course_id = db.Column(db.Integer, db.ForeignKey("courses.id"), nullable=False)
    student_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    joined_at = db.Column(db.DateTime, default=now)
    student = db.relationship("User")


# ---- Absensi -----------------------------------------------------------------
class AttendanceSession(db.Model):
    __tablename__ = "attendance_sessions"
    id = db.Column(db.Integer, primary_key=True)
    course_id = db.Column(db.Integer, db.ForeignKey("courses.id"), nullable=False)
    title = db.Column(db.String(150), nullable=False)
    opened_at = db.Column(db.DateTime, nullable=False, default=now)
    closes_at = db.Column(db.DateTime, nullable=False)
    is_open = db.Column(db.Boolean, nullable=False, default=True)
    rotate_seconds = db.Column(db.Integer, nullable=False, default=30)
    token_secret = db.Column(db.String(64), nullable=False, default=lambda: secrets.token_hex(16))
    late_after_minutes = db.Column(db.Integer, nullable=False, default=15)
    lat = db.Column(db.Float)
    lng = db.Column(db.Float)
    radius_m = db.Column(db.Integer)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=now)

    attendances = db.relationship("Attendance", backref="session", cascade="all, delete-orphan")

    @property
    def is_active(self) -> bool:
        return bool(self.is_open and now() <= self.closes_at)

    @property
    def has_geofence(self) -> bool:
        return self.lat is not None and self.lng is not None and bool(self.radius_m)


class Attendance(db.Model):
    __tablename__ = "attendances"
    __table_args__ = (UniqueConstraint("session_id", "student_id", name="uq_attend"),)
    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(db.Integer, db.ForeignKey("attendance_sessions.id"), nullable=False)
    student_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    status = db.Column(db.String(15), nullable=False, default=ST_HADIR)
    method = db.Column(db.String(15), nullable=False, default=METHOD_QR)
    scanned_at = db.Column(db.DateTime, default=now)
    ip_address = db.Column(db.String(64))
    lat = db.Column(db.Float)
    lng = db.Column(db.Float)
    distance_m = db.Column(db.Float)
    note = db.Column(db.String(255))

    student = db.relationship("User")

    @property
    def status_label(self):
        return STATUS_LABELS.get(self.status, self.status)

    @property
    def method_label(self):
        return METHOD_LABELS.get(self.method, self.method)


# ---- Tugas -------------------------------------------------------------------
class Task(db.Model):
    __tablename__ = "tasks"
    id = db.Column(db.Integer, primary_key=True)
    course_id = db.Column(db.Integer, db.ForeignKey("courses.id"), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text)
    priority = db.Column(db.String(10), nullable=False, default="sedang")  # rendah/sedang/tinggi
    deadline = db.Column(db.DateTime, nullable=False)
    max_score = db.Column(db.Integer, nullable=False, default=100)
    allow_late = db.Column(db.Boolean, nullable=False, default=True)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=now)

    submissions = db.relationship("Submission", backref="task", cascade="all, delete-orphan")

    @property
    def is_overdue(self) -> bool:
        return now() > self.deadline

    def submission_of(self, student_id):
        return next((s for s in self.submissions if s.student_id == student_id), None)


class Submission(db.Model):
    __tablename__ = "submissions"
    __table_args__ = (UniqueConstraint("task_id", "student_id", name="uq_submission"),)
    id = db.Column(db.Integer, primary_key=True)
    task_id = db.Column(db.Integer, db.ForeignKey("tasks.id"), nullable=False)
    student_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    content = db.Column(db.Text)
    file_name = db.Column(db.String(255))      # nama tersimpan di disk
    original_name = db.Column(db.String(255))  # nama asli dari mahasiswa
    submitted_at = db.Column(db.DateTime, default=now)
    is_late = db.Column(db.Boolean, nullable=False, default=False)
    score = db.Column(db.Float)
    feedback = db.Column(db.Text)
    graded_at = db.Column(db.DateTime)
    graded_by = db.Column(db.Integer, db.ForeignKey("users.id"))

    student = db.relationship("User", foreign_keys=[student_id])

    @property
    def is_graded(self) -> bool:
        return self.score is not None


# ---- Notifikasi & audit -----------------------------------------------------
class Notification(db.Model):
    __tablename__ = "notifications"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    message = db.Column(db.String(300), nullable=False)
    link = db.Column(db.String(300))
    is_read = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, default=now)


class AuditLog(db.Model):
    __tablename__ = "audit_logs"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    action = db.Column(db.String(60), nullable=False)
    detail = db.Column(db.String(400))
    ip_address = db.Column(db.String(64))
    created_at = db.Column(db.DateTime, default=now, index=True)

    user = db.relationship("User")
