from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, or_

from ..extensions import db
from ..models import (ROLE_STUDENT, ROLE_TEACHER, Attendance, Course, Enrollment, User, ST_ALPA)
from ..services import student_task_status
from ..utils import audit, course_for_user, notify, roles_required

bp = Blueprint("courses", __name__, url_prefix="/courses")


@bp.route("/")
@login_required
def index():
    if current_user.is_admin:
        courses = Course.query.order_by(Course.name).all()
    elif current_user.is_teacher:
        courses = Course.query.filter_by(teacher_id=current_user.id).order_by(Course.name).all()
    else:
        courses = [e.course for e in Enrollment.query.filter_by(student_id=current_user.id)]
        courses.sort(key=lambda c: c.name)
    return render_template("courses/list.html", courses=courses)


def _validate_course_form(form, course=None):
    code = form.get("code", "").strip().upper()
    name = form.get("name", "").strip()
    errors = []
    if not code or not name:
        errors.append("Kode dan nama kelas wajib diisi.")
    dup = Course.query.filter(func.upper(Course.code) == code)
    if course:
        dup = dup.filter(Course.id != course.id)
    if code and dup.first():
        errors.append("Kode kelas sudah dipakai.")
    return code, name, errors


@bp.route("/new", methods=["GET", "POST"])
@roles_required("admin", "dosen")
def new():
    teachers = User.query.filter_by(role=ROLE_TEACHER, active=True).order_by(User.full_name).all() if current_user.is_admin else []
    if request.method == "POST":
        code, name, errors = _validate_course_form(request.form)
        teacher_id = current_user.id
        if current_user.is_admin:
            try:
                teacher_id = int(request.form.get("teacher_id", ""))
                if not db.session.get(User, teacher_id):
                    raise ValueError
            except ValueError:
                errors.append("Pilih dosen pengampu.")
        if errors:
            for e in errors:
                flash(e, "danger")
            return render_template("courses/form.html", course=None, teachers=teachers, form=request.form), 400
        course = Course(code=code, name=name, description=request.form.get("description", "").strip(), teacher_id=teacher_id)
        db.session.add(course)
        db.session.flush()
        audit("kelas_dibuat", f"{code} - {name}")
        db.session.commit()
        flash("Kelas berhasil dibuat.", "success")
        return redirect(url_for("courses.detail", course_id=course.id))
    return render_template("courses/form.html", course=None, teachers=teachers, form={})


@bp.route("/<int:course_id>/edit", methods=["GET", "POST"])
@roles_required("admin", "dosen")
def edit(course_id):
    course = course_for_user(course_id, manage=True)
    teachers = User.query.filter_by(role=ROLE_TEACHER, active=True).order_by(User.full_name).all() if current_user.is_admin else []
    if request.method == "POST":
        code, name, errors = _validate_course_form(request.form, course)
        if errors:
            for e in errors:
                flash(e, "danger")
            return render_template("courses/form.html", course=course, teachers=teachers, form=request.form), 400
        course.code, course.name = code, name
        course.description = request.form.get("description", "").strip()
        if current_user.is_admin and request.form.get("teacher_id"):
            course.teacher_id = int(request.form["teacher_id"])
        audit("kelas_diubah", f"{code}")
        db.session.commit()
        flash("Kelas diperbarui.", "success")
        return redirect(url_for("courses.detail", course_id=course.id))
    return render_template("courses/form.html", course=course, teachers=teachers, form={})


@bp.route("/<int:course_id>/delete", methods=["POST"])
@roles_required("admin", "dosen")
def delete(course_id):
    course = course_for_user(course_id, manage=True)
    from ..utils import remove_upload
    for t in course.tasks:
        for s in t.submissions:
            remove_upload(s.file_name)
    audit("kelas_dihapus", course.code)
    db.session.delete(course)
    db.session.commit()
    flash("Kelas dan seluruh datanya dihapus.", "info")
    return redirect(url_for("courses.index"))


@bp.route("/<int:course_id>")
@login_required
def detail(course_id):
    course = course_for_user(course_id)
    sessions = sorted(course.sessions, key=lambda s: s.opened_at, reverse=True)
    tasks = sorted(course.tasks, key=lambda t: t.deadline)
    ctx = {"course": course, "sessions": sessions, "tasks": tasks}
    if current_user.is_student:
        recs = {a.session_id: a for a in Attendance.query.filter_by(student_id=current_user.id)}
        ctx["my_records"] = recs
        ctx["task_status"] = {t.id: student_task_status(t, t.submission_of(current_user.id)) for t in tasks}
    else:
        ctx["students"] = course.students
    return render_template("courses/detail.html", **ctx)


@bp.route("/join", methods=["POST"])
@roles_required("mahasiswa")
def join():
    code = request.form.get("join_code", "").strip().upper()
    course = Course.query.filter_by(join_code=code).first()
    if not course:
        flash("Kode kelas tidak ditemukan.", "danger")
        return redirect(url_for("courses.index"))
    if Enrollment.query.filter_by(course_id=course.id, student_id=current_user.id).first():
        flash("Anda sudah terdaftar di kelas ini.", "info")
        return redirect(url_for("courses.detail", course_id=course.id))
    db.session.add(Enrollment(course_id=course.id, student_id=current_user.id))
    notify(course.teacher_id, f"{current_user.full_name} bergabung ke kelas {course.name}.",
           url_for("courses.detail", course_id=course.id))
    audit("gabung_kelas", f"{current_user.username} -> {course.code}")
    db.session.commit()
    flash(f"Berhasil bergabung ke {course.name}.", "success")
    return redirect(url_for("courses.detail", course_id=course.id))


@bp.route("/<int:course_id>/enroll", methods=["POST"])
@roles_required("admin", "dosen")
def enroll(course_id):
    course = course_for_user(course_id, manage=True)
    raw = request.form.get("students", "")
    keys = [k.strip() for k in raw.replace(",", "\n").splitlines() if k.strip()]
    added, missing, dup = 0, [], 0
    for key in keys:
        user = User.query.filter(or_(func.lower(User.username) == key.lower(), User.identifier == key),
                                 User.role == ROLE_STUDENT).first()
        if not user:
            missing.append(key)
        elif Enrollment.query.filter_by(course_id=course.id, student_id=user.id).first():
            dup += 1
        else:
            db.session.add(Enrollment(course_id=course.id, student_id=user.id))
            notify(user.id, f"Anda ditambahkan ke kelas {course.name}.", url_for("courses.detail", course_id=course.id))
            added += 1
    audit("enroll_mahasiswa", f"{course.code}: +{added}")
    db.session.commit()
    if added:
        flash(f"{added} mahasiswa ditambahkan.", "success")
    if dup:
        flash(f"{dup} mahasiswa sudah terdaftar sebelumnya.", "info")
    if missing:
        flash("Tidak ditemukan (cek NIM/username): " + ", ".join(missing), "warning")
    return redirect(url_for("courses.detail", course_id=course.id) + "#mahasiswa")


@bp.route("/<int:course_id>/unenroll/<int:student_id>", methods=["POST"])
@roles_required("admin", "dosen")
def unenroll(course_id, student_id):
    course = course_for_user(course_id, manage=True)
    e = Enrollment.query.filter_by(course_id=course.id, student_id=student_id).first_or_404()
    audit("keluarkan_mahasiswa", f"{course.code}: user {student_id}")
    db.session.delete(e)
    db.session.commit()
    flash("Mahasiswa dikeluarkan dari kelas.", "info")
    return redirect(url_for("courses.detail", course_id=course.id) + "#mahasiswa")


@bp.route("/<int:course_id>/regen-code", methods=["POST"])
@roles_required("admin", "dosen")
def regen_code(course_id):
    course = course_for_user(course_id, manage=True)
    course.regenerate_join_code()
    audit("kode_kelas_baru", course.code)
    db.session.commit()
    flash("Kode bergabung diganti.", "success")
    return redirect(url_for("courses.detail", course_id=course.id))
