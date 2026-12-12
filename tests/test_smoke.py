import pytest
from django.contrib.auth import get_user_model
from django.test import override_settings
from django.urls import reverse

pytestmark = pytest.mark.django_db


def test_home_page_renders(client):
    response = client.get(reverse("content:home"))
    assert response.status_code == 200
    assert b"Piano" in response.content


def test_home_rejects_post(client):
    assert client.post(reverse("content:home")).status_code == 405


def test_healthz_reports_ok(client):
    response = client.get(reverse("core:healthz"))
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert "no-cache" in response["Cache-Control"]


def test_admin_requires_login(client):
    response = client.get("/admin/")
    assert response.status_code == 302
    assert "/admin/login/" in response["Location"]


def test_security_headers(client):
    response = client.get(reverse("content:home"))
    assert response["X-Frame-Options"] == "DENY"
    assert response["X-Content-Type-Options"] == "nosniff"


class TestUserModel:
    def test_email_is_login_and_is_normalised(self):
        user = get_user_model().objects.create_user("Teacher@Example.COM", "a-long-pass-phrase")
        assert user.email == "teacher@example.com"
        assert user.role == "student"
        assert user.check_password("a-long-pass-phrase")
        assert not user.is_staff

    def test_superuser_is_admin_role(self):
        admin = get_user_model().objects.create_superuser("admin@example.com", "a-long-pass-phrase")
        assert admin.is_superuser and admin.is_staff
        assert admin.role == "admin"

    def test_email_required(self):
        with pytest.raises(ValueError):
            get_user_model().objects.create_user("", "x")


@override_settings(DEBUG=False)
def test_unknown_page_is_404(client):
    assert client.get("/does-not-exist").status_code == 404
