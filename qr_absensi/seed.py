from app import create_app
from app.seed_data import seed

app = create_app()
with app.app_context():
    seed()
