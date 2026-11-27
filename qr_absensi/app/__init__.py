import click
from flask import Flask, render_template
from flask_login import current_user

from .config import Config
from .extensions import csrf, db, login_manager
from . import timeutil


def create_app(config_object=None):
    app = Flask(__name__)
    app.config.from_object(config_object or Config)

    db.init_app(app)
    csrf.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = "auth.login"
    login_manager.login_message = "Silakan masuk terlebih dahulu."
    login_manager.login_message_category = "warning"

    from .models import Notification, User

    @login_manager.user_loader
    def load_user(user_id):
        return db.session.get(User, int(user_id))

    from .routes import admin, attendance, auth, courses, main, reports, tasks
    for module in (auth, main, courses, attendance, tasks, reports, admin):
        app.register_blueprint(module.bp)

    # ---- template helpers ----
    app.jinja_env.filters["dt"] = timeutil.fmt_datetime
    app.jinja_env.filters["date"] = timeutil.fmt_date
    app.jinja_env.filters["time"] = timeutil.fmt_time
    app.jinja_env.filters["ago"] = timeutil.humanize_delta
    app.jinja_env.filters["inputdt"] = timeutil.to_input_value

    @app.context_processor
    def inject_globals():
        unread = 0
        if current_user.is_authenticated:
            unread = Notification.query.filter_by(user_id=current_user.id, is_read=False).count()
        return {"APP_NAME": app.config["APP_NAME"], "unread_count": unread, "now": timeutil.now()}

    # ---- error pages ----
    @app.errorhandler(403)
    def forbidden(_):
        return render_template("errors/403.html"), 403

    @app.errorhandler(404)
    def not_found(_):
        return render_template("errors/404.html"), 404

    @app.errorhandler(413)
    def too_large(_):
        return render_template("errors/413.html"), 413

    with app.app_context():
        db.create_all()

    # ---- CLI ----
    @app.cli.command("seed")
    def seed_cmd():
        """Isi database dengan data demo."""
        from .seed_data import seed
        seed()
        click.echo("Data demo berhasil dibuat.")

    return app
