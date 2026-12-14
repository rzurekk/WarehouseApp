import pytest
from flask_appbuilder import Model
from app import create_app


@pytest.fixture()
def app():
    test_app = create_app(
        {
            "TESTING": True,
            "WTF_CSRF_ENABLED": False,
            "CSRF_ENABLED": False,
            "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
            "SQLALCHEMY_ENGINE_OPTIONS": {},
        }
    )
    with test_app.app_context():
        db = test_app.extensions["warehouse_db"]
        ab = test_app.extensions["warehouse_ab"]
        db.create_all()
        Model.metadata.create_all(bind=db.engine)
        ab.security_cleanup()
        admin_role = ab.sm.find_role(ab.sm.auth_role_admin)
        ab.sm.add_user(
            username="admin",
            first_name="Test",
            last_name="Admin",
            email="admin@test.local",
            role=admin_role,
            password="admin",
        )
        yield test_app
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def session(app):
    return app.extensions["warehouse_db"].session


@pytest.fixture()
def auth_client(app):
    client = app.test_client()
    resp = client.post(
        "/login/",
        data={"username": "admin", "password": "admin"},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    return client
