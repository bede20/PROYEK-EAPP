import pytest

from app import create_app
from app.config import TestConfig
from app.extensions import db
from app.routes import auth as auth_routes
from app.seed_data import seed


@pytest.fixture()
def app():
    app = create_app(TestConfig)
    auth_routes._failed.clear()  # reset penghitung gagal-login antar tes
    with app.app_context():
        db.drop_all()
        db.create_all()
        seed()
        yield app
        db.session.remove()


@pytest.fixture()
def client(app):
    return app.test_client()


def login(client, username, password):
    return client.post("/login", data={"username": username, "password": password}, follow_redirects=True)
