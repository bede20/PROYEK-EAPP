import os
from urllib.parse import quote

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, send_from_directory, url_for
from flask_login import current_user, login_required

from ..extensions import db
from ..models import Course, Enrollment, Submission, Task
from ..services import student_task_status
from ..timeutil import now, parse_local_input
from ..utils import audit, course_for_user, notify, remove_upload, roles_required, save_upload, user_course_ids

bp = Blueprint("tasks", __name__)

PRIORITIES = ["rendah", "sedang", "tinggi"]


def _task_or_403(task_id, manage=False) -> Task:
    task = db.get_or_404(Task, task_id)
    course_for_user(task.course_id, manage=manage)
    return task


@bp.route("/tasks")
@login_required
def index():
    cids = user_course_ids(current_user)
    flt = request.args.get("filter", "semua")
    items = Task.query.filter(Task.course_id.in_(cids or [0])).order_by(Task.deadline).all()
    rows = []
    for t in items:
        if current_user.is_student:
            sub = t.submission_of(current_user.id)
            status = student_task_status(t, sub)
        else:
            sub = None
            n = len(t.submissions)
            ungraded = sum(1 for s in t.submissions if not s.is_graded)
            status = f"{n} terkumpul, {ungraded} belum dinilai"
        rows.append({"task": t, "sub": sub, "status": status})
    if current_user.is_student and flt != "semua":
        rows = [r for r in rows if r["status"] == flt]
    elif not current_user.is_student and flt == "perlu-dinilai":
        rows = [r for r in rows if any(not s.is_graded for s in r["task"].submissions)]
    return render_template("tasks/list.html", rows=rows, flt=flt)


@bp.route("/courses/<int:course_id>/tasks/new", methods=["GET", "POST"])
@roles_required("admin", "dosen")
def new(course_id):
    course = course_for_user(course_id, manage=True)
    if request.method == "POST":
        task, errors = _read_task_form(Task(course_id=course.id, created_by=current_user.id))
        if errors:
            for e in errors:
                flash(e, "danger")
            return render_template("tasks/form.html", course=course, task=None, form=request.form, priorities=PRIORITIES), 400
        db.session.add(task)
        db.session.flush()
        for st in course.students:
            notify(st.id, f"Tugas baru di {course.name}: {task.title}", url_for("tasks.detail", task_id=task.id))
        audit("tugas_dibuat", f"{course.code}: {task.title}")
        db.session.commit()
        flash("Tugas dibuat dan mahasiswa diberi notifikasi.", "success")
        return redirect(url_for("tasks.detail", task_id=task.id))
    return render_template("tasks/form.html", course=course, task=None, form={}, priorities=PRIORITIES)


def _read_task_form(task):
    f = request.form
    errors = []
    task.title = f.get("title", "").strip()
    task.description = f.get("description", "").strip()
    task.priority = f.get("priority") if f.get("priority") in PRIORITIES else "sedang"
    task.allow_late = bool(f.get("allow_late"))
    deadline = parse_local_input(f.get("deadline", ""))
    if not task.title:
        errors.append("Judul tugas wajib diisi.")
    if not deadline:
        errors.append("Tenggat waktu tidak valid.")
    else:
        task.deadline = deadline
    try:
        task.max_score = int(f.get("max_score", 100))
        if not 1 <= task.max_score <= 1000:
            raise ValueError
    except ValueError:
        errors.append("Nilai maksimal harus angka 1-1000.")
    return task, errors


@bp.route("/tasks/<int:task_id>/edit", methods=["GET", "POST"])
@roles_required("admin", "dosen")
def edit(task_id):
    task = _task_or_403(task_id, manage=True)
    if request.method == "POST":
        _, errors = _read_task_form(task)
        if errors:
            db.session.rollback()
            for e in errors:
                flash(e, "danger")
            return render_template("tasks/form.html", course=task.course, task=task, form=request.form, priorities=PRIORITIES), 400
        audit("tugas_diubah", f"{task.course.code}: {task.title}")
        db.session.commit()
        flash("Tugas diperbarui.", "success")
        return redirect(url_for("tasks.detail", task_id=task.id))
    return render_template("tasks/form.html", course=task.course, task=task, form={}, priorities=PRIORITIES)


@bp.route("/tasks/<int:task_id>/delete", methods=["POST"])
@roles_required("admin", "dosen")
def delete(task_id):
    task = _task_or_403(task_id, manage=True)
    cid = task.course_id
    for s in task.submissions:
        remove_upload(s.file_name)
    audit("tugas_dihapus", f"{task.course.code}: {task.title}")
    db.session.delete(task)
    db.session.commit()
    flash("Tugas dihapus.", "info")
    return redirect(url_for("courses.detail", course_id=cid))


@bp.route("/tasks/<int:task_id>")
@login_required
def detail(task_id):
    task = _task_or_403(task_id)
    if current_user.is_student:
        sub = task.submission_of(current_user.id)
        can_submit = (not sub or not sub.is_graded) and (not task.is_overdue or task.allow_late)
        return render_template("tasks/detail.html", task=task, sub=sub, can_submit=can_submit,
                               status=student_task_status(task, sub))
    subs = {s.student_id: s for s in task.submissions}
    rows = [{"student": st, "sub": subs.get(st.id)} for st in task.course.students]
    graded = [r["sub"] for r in rows if r["sub"] and r["sub"].is_graded]
    stats = {"submitted": sum(1 for r in rows if r["sub"]), "total": len(rows), "graded": len(graded),
             "avg": round(sum(s.score for s in graded) / len(graded), 1) if graded else None,
             "late": sum(1 for r in rows if r["sub"] and r["sub"].is_late)}
    return render_template("tasks/detail.html", task=task, rows=rows, stats=stats)


@bp.route("/tasks/<int:task_id>/submit", methods=["POST"])
@roles_required("mahasiswa")
def submit(task_id):
    task = _task_or_403(task_id)
    sub = task.submission_of(current_user.id)
    if sub and sub.is_graded:
        flash("Tugas sudah dinilai dan tidak bisa diubah.", "warning")
        return redirect(url_for("tasks.detail", task_id=task.id))
    if task.is_overdue and not task.allow_late:
        flash("Tenggat sudah lewat dan pengumpulan terlambat tidak diizinkan.", "danger")
        return redirect(url_for("tasks.detail", task_id=task.id))
    content = request.form.get("content", "").strip()
    upload = request.files.get("file")
    has_file = bool(upload and upload.filename)
    if not content and not has_file and not (sub and sub.file_name):
        flash("Isi jawaban atau lampirkan file.", "danger")
        return redirect(url_for("tasks.detail", task_id=task.id))
    stored = original = None
    if has_file:
        try:
            stored, original = save_upload(upload)
        except ValueError as e:
            flash(str(e), "danger")
            return redirect(url_for("tasks.detail", task_id=task.id))
    if not sub:
        sub = Submission(task_id=task.id, student_id=current_user.id)
        db.session.add(sub)
    if stored:
        remove_upload(sub.file_name)
        sub.file_name, sub.original_name = stored, original
    sub.content = content
    sub.submitted_at = now()
    sub.is_late = task.is_overdue
    notify(task.course.teacher_id, f"{current_user.full_name} mengumpulkan '{task.title}'.",
           url_for("tasks.detail", task_id=task.id))
    audit("tugas_dikumpulkan", f"{task.course.code}: {task.title}{' (terlambat)' if sub.is_late else ''}")
    db.session.commit()
    flash("Tugas terkumpul." + (" Dicatat terlambat." if sub.is_late else ""), "success")
    return redirect(url_for("tasks.detail", task_id=task.id))


@bp.route("/submissions/<int:sub_id>/grade", methods=["POST"])
@roles_required("admin", "dosen")
def grade(sub_id):
    sub = db.get_or_404(Submission, sub_id)
    course_for_user(sub.task.course_id, manage=True)
    try:
        score = float(request.form.get("score", ""))
    except ValueError:
        flash("Nilai harus berupa angka.", "danger")
        return redirect(url_for("tasks.detail", task_id=sub.task_id))
    if not 0 <= score <= sub.task.max_score:
        flash(f"Nilai harus antara 0 dan {sub.task.max_score}.", "danger")
        return redirect(url_for("tasks.detail", task_id=sub.task_id))
    sub.score, sub.graded_at, sub.graded_by = score, now(), current_user.id
    sub.feedback = request.form.get("feedback", "").strip()
    notify(sub.student_id, f"Tugas '{sub.task.title}' dinilai: {score:g}/{sub.task.max_score}.",
           url_for("tasks.detail", task_id=sub.task_id))
    audit("tugas_dinilai", f"{sub.task.title}: {sub.student.username} = {score:g}")
    db.session.commit()
    flash(f"Nilai {sub.student.full_name} disimpan.", "success")
    return redirect(url_for("tasks.detail", task_id=sub.task_id) + f"#s{sub.id}")


@bp.route("/submissions/<int:sub_id>/download")
@login_required
def download(sub_id):
    sub = db.get_or_404(Submission, sub_id)
    if not sub.file_name:
        abort(404)
    if current_user.is_student:
        if sub.student_id != current_user.id:
            abort(403)
    else:
        course_for_user(sub.task.course_id, manage=True)
    return send_from_directory(current_app.config["UPLOAD_FOLDER"], sub.file_name, as_attachment=True,
                               download_name=sub.original_name or "file")
