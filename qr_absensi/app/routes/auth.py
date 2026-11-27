import time

from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy import func

from ..extensions import db
from ..models import ROLE_STUDENT, User
from ..services import qr_data_uri, user_qr_payload
from ..timeutil import now
from ..utils import audit, client_ip, is_safe_next

bp = Blueprint("auth", __name__)
_failed = {}  # "username|ip" -> [jumlah_gagal, waktu_pertama]


def _locked(key):
    rec = _failed.get(key)
    if not rec:
        return 0
    count, first = rec
    window = current_app.config["LOGIN_LOCK_SECONDS"]
    if time.time() - first > window:
        _failed.pop(key, None)
        return 0
    if count >= current_app.config["MAX_LOGIN_ATTEMPTS"]:
        return int(window - (time.time() - first))
    return 0


def _register_fail(key):
    rec = _failed.setdefault(key, [0, time.time()])
    rec[0] += 1


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("main.dashboard"))
    if request.method == "POST":
        username = request.form.get("username", "").strip().lower()
        password = request.form.get("password", "")
        key = f"{username}|{client_ip()}"
        wait = _locked(key)
        if wait:
            flash(f"Terlalu banyak percobaan gagal. Coba lagi dalam {wait // 60 + 1} menit.", "danger")
            return render_template("auth/login.html"), 429
        user = User.query.filter(func.lower(User.username) == username).first()
        if user and user.check_password(password):
            if not user.active:
                flash("Akun Anda dinonaktifkan. Hubungi admin.", "danger")
                return render_template("auth/login.html"), 403
            _failed.pop(key, None)
            login_user(user, remember=bool(request.form.get("remember")))
            user.last_login = now()
            audit("login", f"{user.username} masuk", user_id=user.id)
            db.session.commit()
            nxt = request.args.get("next")
            return redirect(nxt if is_safe_next(nxt) else url_for("main.dashboard"))
        _register_fail(key)
        audit("login_gagal", f"username={username}", user_id=user.id if user else None)
        db.session.commit()
        flash("Username atau password salah.", "danger")
        return render_template("auth/login.html"), 401
    return render_template("auth/login.html")


@bp.route("/logout", methods=["POST"])
@login_required
def logout():
    audit("logout", current_user.username)
    db.session.commit()
    logout_user()
    flash("Anda sudah keluar.", "info")
    return redirect(url_for("auth.login"))


@bp.route("/register", methods=["GET", "POST"])
def register():
    if not current_app.config["ALLOW_REGISTRATION"]:
        flash("Pendaftaran mandiri dinonaktifkan. Hubungi admin.", "warning")
        return redirect(url_for("auth.login"))
    if current_user.is_authenticated:
        return redirect(url_for("main.dashboard"))
    if request.method == "POST":
        f = request.form
        full_name = f.get("full_name", "").strip()
        username = f.get("username", "").strip().lower()
        identifier = f.get("identifier", "").strip() or None
        email = f.get("email", "").strip() or None
        password, confirm = f.get("password", ""), f.get("confirm", "")
        errors = []
        if len(full_name) < 3:
            errors.append("Nama lengkap minimal 3 karakter.")
        if not username.replace("_", "").replace(".", "").isalnum() or len(username) < 4:
            errors.append("Username minimal 4 karakter (huruf, angka, titik, garis bawah).")
        if len(password) < 6:
            errors.append("Password minimal 6 karakter.")
        if password != confirm:
            errors.append("Konfirmasi password tidak sama.")
        if User.query.filter(func.lower(User.username) == username).first():
            errors.append("Username sudah dipakai.")
        if identifier and User.query.filter_by(identifier=identifier).first():
            errors.append("NIM sudah terdaftar.")
        if errors:
            for e in errors:
                flash(e, "danger")
            return render_template("auth/register.html", form=f), 400
        user = User(full_name=full_name, username=username, identifier=identifier, email=email, role=ROLE_STUDENT)
        user.set_password(password)
        db.session.add(user)
        db.session.flush()
        audit("register", f"{username} mendaftar", user_id=user.id)
        db.session.commit()
        flash("Akun berhasil dibuat. Silakan masuk.", "success")
        return redirect(url_for("auth.login"))
    return render_template("auth/register.html", form={})


@bp.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    if request.method == "POST":
        action = request.form.get("action")
        if action == "info":
            name = request.form.get("full_name", "").strip()
            if len(name) < 3:
                flash("Nama lengkap minimal 3 karakter.", "danger")
            else:
                current_user.full_name = name
                current_user.email = request.form.get("email", "").strip() or None
                audit("profil_diubah", current_user.username)
                db.session.commit()
                flash("Profil diperbarui.", "success")
        elif action == "password":
            old, new, confirm = (request.form.get(k, "") for k in ("old", "new", "confirm"))
            if not current_user.check_password(old):
                flash("Password lama salah.", "danger")
            elif len(new) < 6:
                flash("Password baru minimal 6 karakter.", "danger")
            elif new != confirm:
                flash("Konfirmasi password tidak sama.", "danger")
            else:
                current_user.set_password(new)
                audit("password_diubah", current_user.username)
                db.session.commit()
                flash("Password berhasil diganti.", "success")
        return redirect(url_for("auth.profile"))
    return render_template("auth/profile.html")


@bp.route("/my-qr")
@login_required
def my_qr():
    return render_template("auth/my_qr.html", qr=qr_data_uri(user_qr_payload(current_user), box_size=10))
