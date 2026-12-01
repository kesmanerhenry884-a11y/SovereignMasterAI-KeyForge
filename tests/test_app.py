from flask import Flask
import app as application


def test_health_and_home():
    client = application.app.test_client()

    assert client.get("/health").status_code == 200
    assert client.get("/api/health").status_code == 200

    home = client.get("/")
    assert home.status_code == 200


def test_app_is_exportable():
    app_module = application.app
    assert isinstance(app_module, Flask)
