import os
import socket
import uuid
from functools import wraps
from urllib.parse import urlparse

from flask import abort, current_app, request
from flask_login import current_user, login_required
from werkzeug.utils import secure_filename

from .extensions import db
from .models import AuditLog, Course, Enrollment, Notification


def roles_required(*roles):
    """Wajib login + salah satu role yang diizinkan."""
    def deco(fn):
        @wraps(fn)
        @login_required
        def wrapper(*args, **kwargs):
            if current_user.role not in roles:
                abort(403)
            return fn(*args, **kwargs)
        return wrapper
    return deco


def client_ip() -> str:
    return request.remote_addr or "-"


def audit(action: str, detail: str = "", user_id=None):
    """Catat aktivitas. Caller yang melakukan commit."""
    uid = user_id if user_id is not None else (current_user.id if current_user.is_authenticated else None)
    db.session.add(AuditLog(user_id=uid, action=action, detail=detail[:400], ip_address=client_ip()))


def notify(user_id: int, message: str, link: str = None):
    db.session.add(Notification(user_id=user_id, message=message[:300], link=link))


# ---- Akses kelas ---------------------------------------------------------------
def course_for_user(course_id: int, manage: bool = False) -> Course:
    """Ambil kelas dan pastikan user berhak. manage=True -> hanya admin / dosen pemilik."""
    course = db.get_or_404(Course, course_id)
    if current_user.is_admin:
        return course
    if current_user.is_teacher and course.teacher_id == current_user.id:
        return course
    if not manage and current_user.is_student:
        if Enrollment.query.filter_by(course_id=course.id, student_id=current_user.id).first():
            return course
    abort(403)


def user_course_ids(user) -> list:
    if user.is_admin:
        return [c.id for c in Course.query.all()]
    if user.is_teacher:
        return [c.id for c in Course.query.filter_by(teacher_id=user.id)]
    return [e.course_id for e in Enrollment.query.filter_by(student_id=user.id)]


# ---- Upload file -----------------------------------------------------------------
def allowed_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in current_app.config["ALLOWED_EXTENSIONS"]


def save_upload(file_storage):
    """Simpan file dengan nama acak. Return (stored_name, original_name)."""
    original = secure_filename(file_storage.filename) or "file"
    if not allowed_file(original):
        raise ValueError("Tipe file tidak diizinkan. Gunakan: " +
                         ", ".join(sorted(current_app.config["ALLOWED_EXTENSIONS"])))
    stored = f"{uuid.uuid4().hex}_{original}"
    file_storage.save(os.path.join(current_app.config["UPLOAD_FOLDER"], stored))
    return stored, original


def remove_upload(stored_name):
    if not stored_name:
        return
    path = os.path.join(current_app.config["UPLOAD_FOLDER"], stored_name)
    if os.path.isfile(path):
        os.remove(path)


# ---- URL ---------------------------------------------------------------------------
def lan_ip() -> str:
    """IP LAN laptop (untuk QR yang discan dari HP di Wi-Fi yang sama)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def base_url() -> str:
    """URL dasar untuk isi QR. Jika diakses lewat localhost, otomatis diganti IP LAN."""
    configured = current_app.config.get("PUBLIC_BASE_URL")
    if configured:
        return configured
    host = request.host
    hostname = host.split(":")[0]
    if hostname in ("localhost", "127.0.0.1", "::1"):
        port = host.split(":")[1] if ":" in host else ("443" if request.scheme == "https" else "80")
        return f"{request.scheme}://{lan_ip()}:{port}"
    return f"{request.scheme}://{host}"


def is_safe_next(target) -> bool:
    if not target:
        return False
    parsed = urlparse(target)
    return not parsed.netloc and not parsed.scheme and target.startswith("/") and not target.startswith("//")
