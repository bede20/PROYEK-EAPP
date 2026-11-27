from flask import Blueprint, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ..extensions import db
from ..models import (AttendanceSession, AuditLog, Course, Enrollment, Notification, Submission, Task, User,
                      ROLE_ADMIN, ROLE_STUDENT, ROLE_TEACHER)
from ..services import student_attendance_summary, student_task_status
from ..timeutil import now
from ..utils import user_course_ids

bp = Blueprint("main", __name__)


@bp.route("/")
@login_required
def dashboard():
    ctx = {}
    cids = user_course_ids(current_user)
    active_sessions = [s for s in AttendanceSession.query.filter(AttendanceSession.course_id.in_(cids or [0]),
                                                                  AttendanceSession.is_open.is_(True))
                       if s.is_active]
    ctx["active_sessions"] = active_sessions

    if current_user.is_admin:
        ctx.update(
            counts={"mahasiswa": User.query.filter_by(role=ROLE_STUDENT).count(),
                    "dosen": User.query.filter_by(role=ROLE_TEACHER).count(),
                    "admin": User.query.filter_by(role=ROLE_ADMIN).count(),
                    "kelas": Course.query.count(),
                    "sesi": AttendanceSession.query.count(),
                    "tugas": Task.query.count()},
            recent_logs=AuditLog.query.order_by(AuditLog.created_at.desc()).limit(8).all())
    elif current_user.is_teacher:
        courses = Course.query.filter_by(teacher_id=current_user.id).all()
        task_ids = [t.id for c in courses for t in c.tasks]
        pending = Submission.query.filter(Submission.task_id.in_(task_ids or [0]), Submission.score.is_(None)) \
            .order_by(Submission.submitted_at.desc()).all()
        ctx.update(courses=courses, pending=pending[:8], pending_total=len(pending),
                   student_total=len({e.student_id for c in courses for e in c.enrollments}))
    else:
        summary = student_attendance_summary(current_user)
        upcoming = []
        for t in Task.query.filter(Task.course_id.in_(cids or [0])).order_by(Task.deadline):
            sub = t.submission_of(current_user.id)
            status = student_task_status(t, sub)
            if status in ("belum", "lewat tenggat"):
                upcoming.append((t, status))
        total_closed = sum(x["total"] for x in summary)
        total_present = sum(x["present"] for x in summary)
        ctx.update(summary=summary, upcoming=upcoming[:6], upcoming_total=len(upcoming),
                   overall_pct=round(total_present / total_closed * 100) if total_closed else None,
                   course_total=len(cids))
    return render_template("dashboard.html", **ctx)


@bp.route("/notifications")
@login_required
def notifications():
    items = Notification.query.filter_by(user_id=current_user.id).order_by(Notification.created_at.desc()).limit(100).all()
    return render_template("notifications.html", items=items)


@bp.route("/notifications/read", methods=["POST"])
@login_required
def notifications_read():
    Notification.query.filter_by(user_id=current_user.id, is_read=False).update({"is_read": True})
    db.session.commit()
    return redirect(request.referrer or url_for("main.notifications"))


@bp.route("/notifications/<int:nid>/open")
@login_required
def notification_open(nid):
    n = db.get_or_404(Notification, nid)
    if n.user_id != current_user.id:
        return redirect(url_for("main.notifications"))
    n.is_read = True
    db.session.commit()
    return redirect(n.link or url_for("main.notifications"))


@bp.route("/api/notifications/count")
@login_required
def notif_count():
    return jsonify(count=Notification.query.filter_by(user_id=current_user.id, is_read=False).count())
