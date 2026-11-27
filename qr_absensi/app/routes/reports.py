import csv
import io

from flask import Blueprint, Response, render_template, send_file
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from ..models import STATUS_LABELS
from ..services import attendance_matrix, task_grade_matrix
from ..timeutil import fmt_date
from ..utils import audit, course_for_user, roles_required
from ..extensions import db

bp = Blueprint("reports", __name__, url_prefix="/courses/<int:course_id>/report")

_FILL = {"hadir": "C6EFCE", "terlambat": "FFEB9C", "izin": "BDD7EE", "sakit": "E2CFEA", "alpa": "FFC7CE"}


@bp.route("/")
@roles_required("admin", "dosen")
def course(course_id):
    c = course_for_user(course_id, manage=True)
    att, grades = attendance_matrix(c), task_grade_matrix(c)
    chart = {"status": {STATUS_LABELS[k]: v for k, v in att["totals"].items()},
             "sessions": [{"label": fmt_date(p["session"].opened_at), "present": p["present"], "total": p["total"]}
                          for p in att["per_session"]]}
    return render_template("reports/course.html", course=c, att=att, grades=grades, chart=chart, labels=STATUS_LABELS)


@bp.route("/export.csv")
@roles_required("admin", "dosen")
def course_csv(course_id):
    c = course_for_user(course_id, manage=True)
    att = attendance_matrix(c)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["NIM", "Nama"] + [f"{fmt_date(s.opened_at)} {s.title}" for s in att["sessions"]] +
               ["Hadir", "Terlambat", "Izin", "Sakit", "Alpa", "% Kehadiran"])
    for r in att["rows"]:
        w.writerow([r["student"].identifier or "", r["student"].full_name] +
                   [STATUS_LABELS.get(x, "-") if x else "-" for x in r["cells"]] +
                   [r["counts"][k] for k in ("hadir", "terlambat", "izin", "sakit", "alpa")] + [r["pct"]])
    audit("ekspor_csv", c.code)
    db.session.commit()
    return Response("\ufeff" + buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=rekap_{c.code}.csv"})


@bp.route("/export.xlsx")
@roles_required("admin", "dosen")
def course_xlsx(course_id):
    c = course_for_user(course_id, manage=True)
    att, grades = attendance_matrix(c), task_grade_matrix(c)
    wb = Workbook()
    head_font, head_fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1E2A4A")

    ws = wb.active
    ws.title = "Absensi"
    ws.append([f"Rekap Absensi - {c.code} {c.name}"])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append([])
    header = ["NIM", "Nama"] + [f"{fmt_date(s.opened_at)}\n{s.title}" for s in att["sessions"]] + \
             ["Hadir", "Terlambat", "Izin", "Sakit", "Alpa", "% Hadir"]
    ws.append(header)
    for cell in ws[3]:
        cell.font, cell.fill = head_font, head_fill
        cell.alignment = Alignment(wrap_text=True, horizontal="center", vertical="center")
    for r in att["rows"]:
        ws.append([r["student"].identifier or "", r["student"].full_name] +
                  [STATUS_LABELS.get(x, "-") if x else "-" for x in r["cells"]] +
                  [r["counts"][k] for k in ("hadir", "terlambat", "izin", "sakit", "alpa")] + [r["pct"] / 100])
        row = ws.max_row
        for i, x in enumerate(r["cells"]):
            if x:
                ws.cell(row=row, column=3 + i).fill = PatternFill("solid", fgColor=_FILL[x])
                ws.cell(row=row, column=3 + i).alignment = Alignment(horizontal="center")
        ws.cell(row=row, column=ws.max_column).number_format = "0%"
    ws.column_dimensions["A"].width = 14
    ws.column_dimensions["B"].width = 30
    for i in range(3, ws.max_column + 1):
        ws.column_dimensions[get_column_letter(i)].width = 13
    ws.row_dimensions[3].height = 34
    ws.freeze_panes = "C4"

    wt = wb.create_sheet("Nilai Tugas")
    wt.append([f"Rekap Nilai Tugas - {c.code} {c.name}"])
    wt["A1"].font = Font(bold=True, size=13)
    wt.append([])
    wt.append(["NIM", "Nama"] + [f"{t.title}\n(maks {t.max_score})" for t in grades["tasks"]] + ["Rata-rata (%)", "Terkumpul"])
    for cell in wt[3]:
        cell.font, cell.fill = head_font, head_fill
        cell.alignment = Alignment(wrap_text=True, horizontal="center", vertical="center")
    for r in grades["rows"]:
        vals = []
        for sub in r["cells"]:
            vals.append("-" if not sub else (sub.score if sub.is_graded else "belum dinilai"))
        wt.append([r["student"].identifier or "", r["student"].full_name] + vals +
                  [r["avg"] if r["avg"] is not None else "-", f'{r["submitted"]}/{len(grades["tasks"])}'])
    wt.column_dimensions["A"].width = 14
    wt.column_dimensions["B"].width = 30
    for i in range(3, wt.max_column + 1):
        wt.column_dimensions[get_column_letter(i)].width = 16
    wt.row_dimensions[3].height = 34
    wt.freeze_panes = "C4"

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    audit("ekspor_xlsx", c.code)
    db.session.commit()
    return send_file(buf, as_attachment=True, download_name=f"rekap_{c.code}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
