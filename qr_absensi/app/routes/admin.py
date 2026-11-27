import csv
import io
import secrets
import string

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import func, or_

from ..extensions import db
from ..models import ROLE_LABELS, ROLES, AuditLog, Course, User
from ..utils import audit, roles_required

bp = Blueprint("admin", __name__, url_prefix="/admin")


@bp.route("/users")
@roles_required("admin")
def users():
    q = request.args.get("q", "").strip()
    role = request.args.get("role", "")
    query = User.query
    if q:
        like = f"%{q}%"
        query = query.filter(or_(User.username.ilike(like), User.full_name.ilike(like), User.identifier.ilike(like)))
    if role in ROLES:
        query = query.filter_by(role=role)
    return render_template("admin/users.html", users=query.order_by(User.role, User.full_name).all(), q=q, role=role,
                           roles=ROLES, labels=ROLE_LABELS)


def _check_user_form(f, user=None):
    errors = []
    username = f.get("username", "").strip().lower()
    identifier = f.get("identifier", "").strip() or None
    if len(f.get("full_name", "").strip()) < 3:
        errors.append("Nama lengkap minimal 3 karakter.")
    if len(username) < 4:
        errors.append("Username minimal 4 karakter.")
    if f.get("role") not in ROLES:
        errors.append("Role tidak valid.")
    dup = User.query.filter(func.lower(User.username) == username)
    if user:
        dup = dup.filter(User.id != user.id)
    if dup.first():
        errors.append("Username sudah dipakai.")
    if identifier:
        dup = User.query.filter_by(identifier=identifier)
        if user:
            dup = dup.filter(User.id != user.id)
        if dup.first():
            errors.append("NIM/NIP sudah dipakai.")
    return username, identifier, errors


@bp.route("/users/new", methods=["GET", "POST"])
@roles_required("admin")
def user_new():
    if request.method == "POST":
        f = request.form
        username, identifier, errors = _check_user_form(f)
        if len(f.get("password", "")) < 6:
            errors.append("Password minimal 6 karakter.")
        if errors:
            for e in errors:
                flash(e, "danger")
            return render_template("admin/user_form.html", user=None, form=f, roles=ROLES, labels=ROLE_LABELS), 400
        u = User(username=username, full_name=f["full_name"].strip(), identifier=identifier,
                 email=f.get("email", "").strip() or None, role=f["role"])
        u.set_password(f["password"])
        db.session.add(u)
        audit("user_dibuat", f"{username} ({u.role})")
        db.session.commit()
        flash("Pengguna dibuat.", "success")
        return redirect(url_for("admin.users"))
    return render_template("admin/user_form.html", user=None, form={}, roles=ROLES, labels=ROLE_LABELS)


@bp.route("/users/<int:uid>/edit", methods=["GET", "POST"])
@roles_required("admin")
def user_edit(uid):
    u = db.get_or_404(User, uid)
    if request.method == "POST":
        f = request.form
        username, identifier, errors = _check_user_form(f, u)
        if u.id == current_user.id and f.get("role") != u.role:
            errors.append("Anda tidak dapat mengubah role akun sendiri.")
        if errors:
            for e in errors:
                flash(e, "danger")
            return render_template("admin/user_form.html", user=u, form=f, roles=ROLES, labels=ROLE_LABELS), 400
        u.username, u.identifier = username, identifier
        u.full_name, u.email, u.role = f["full_name"].strip(), f.get("email", "").strip() or None, f["role"]
        if f.get("password"):
            if len(f["password"]) < 6:
                flash("Password minimal 6 karakter.", "danger")
                return render_template("admin/user_form.html", user=u, form=f, roles=ROLES, labels=ROLE_LABELS), 400
            u.set_password(f["password"])
        audit("user_diubah", username)
        db.session.commit()
        flash("Pengguna diperbarui.", "success")
        return redirect(url_for("admin.users"))
    return render_template("admin/user_form.html", user=u, form={}, roles=ROLES, labels=ROLE_LABELS)


@bp.route("/users/<int:uid>/toggle", methods=["POST"])
@roles_required("admin")
def user_toggle(uid):
    u = db.get_or_404(User, uid)
    if u.id == current_user.id:
        flash("Anda tidak dapat menonaktifkan akun sendiri.", "danger")
    else:
        u.active = not u.active
        audit("user_aktif" if u.active else "user_nonaktif", u.username)
        db.session.commit()
        flash(f"{u.username} {'diaktifkan' if u.active else 'dinonaktifkan'}.", "success")
    return redirect(request.referrer or url_for("admin.users"))


@bp.route("/users/<int:uid>/reset", methods=["POST"])
@roles_required("admin")
def user_reset(uid):
    u = db.get_or_404(User, uid)
    temp = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(10))
    u.set_password(temp)
    audit("reset_password", u.username)
    db.session.commit()
    flash(f"Password sementara untuk {u.username}: {temp}  (catat sekarang, tidak ditampilkan lagi)", "warning")
    return redirect(url_for("admin.users"))


@bp.route("/users/<int:uid>/delete", methods=["POST"])
@roles_required("admin")
def user_delete(uid):
    u = db.get_or_404(User, uid)
    if u.id == current_user.id:
        flash("Anda tidak dapat menghapus akun sendiri.", "danger")
    elif Course.query.filter_by(teacher_id=u.id).first():
        flash("Dosen ini masih mengampu kelas. Pindahkan kelasnya dulu atau nonaktifkan akun.", "danger")
    else:
        from ..models import Attendance, Enrollment, Notification, Submission
        from ..utils import remove_upload
        for s in Submission.query.filter_by(student_id=u.id):
            remove_upload(s.file_name)
            db.session.delete(s)
        Attendance.query.filter_by(student_id=u.id).delete()
        Enrollment.query.filter_by(student_id=u.id).delete()
        Notification.query.filter_by(user_id=u.id).delete()
        AuditLog.query.filter_by(user_id=u.id).update({"user_id": None})
        audit("user_dihapus", u.username)
        db.session.delete(u)
        db.session.commit()
        flash("Pengguna dihapus.", "info")
    return redirect(url_for("admin.users"))


@bp.route("/users/import", methods=["GET", "POST"])
@roles_required("admin")
def user_import():
    """Impor massal CSV: username,full_name,identifier,email,role,password"""
    if request.method == "POST":
        file = request.files.get("file")
        if not file or not file.filename.lower().endswith(".csv"):
            flash("Unggah file .csv.", "danger")
            return redirect(url_for("admin.user_import"))
        text = file.read().decode("utf-8-sig", errors="replace")
        reader = csv.DictReader(io.StringIO(text))
        created, skipped = 0, []
        for i, row in enumerate(reader, start=2):
            username = (row.get("username") or "").strip().lower()
            name = (row.get("full_name") or "").strip()
            role = (row.get("role") or "mahasiswa").strip().lower()
            password = (row.get("password") or "").strip() or (row.get("identifier") or "").strip()
            identifier = (row.get("identifier") or "").strip() or None
            if (len(username) < 4 or len(name) < 3 or role not in ROLES or len(password) < 6
                    or User.query.filter(func.lower(User.username) == username).first()
                    or (identifier and User.query.filter_by(identifier=identifier).first())):
                skipped.append(f"baris {i} ({username or '?'})")
                continue
            u = User(username=username, full_name=name, identifier=identifier,
                     email=(row.get("email") or "").strip() or None, role=role)
            u.set_password(password)
            db.session.add(u)
            db.session.flush()
            created += 1
        audit("import_user", f"berhasil {created}, dilewati {len(skipped)}")
        db.session.commit()
        flash(f"{created} pengguna diimpor.", "success")
        if skipped:
            flash("Dilewati (data tidak valid / duplikat): " + ", ".join(skipped[:15]) +
                  (" ..." if len(skipped) > 15 else ""), "warning")
        return redirect(url_for("admin.users"))
    return render_template("admin/import.html")


@bp.route("/audit")
@roles_required("admin")
def audit_log():
    action = request.args.get("action", "").strip()
    q = AuditLog.query
    if action:
        q = q.filter(AuditLog.action.ilike(f"%{action}%"))
    return render_template("admin/audit.html", logs=q.order_by(AuditLog.created_at.desc()).limit(300).all(), action=action)
