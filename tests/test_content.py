from decimal import Decimal

import pytest
from django.urls import reverse

from catalog.models import LessonType, Package, Program
from content.models import ContactMessage, SiteSettings
from content.models import Testimonial as Review  # name starting with 'Test' confuses pytest

pytestmark = pytest.mark.django_db

PAGES = ["home", "about", "lessons", "pricing", "testimonials", "faq", "contact"]


@pytest.mark.parametrize("page", PAGES)
def test_public_pages_render_with_seed_data(client, seeded, page):
    response = client.get(reverse(f"content:{page}"))
    assert response.status_code == 200
    assert b"site-header" in response.content


@pytest.mark.parametrize("page", PAGES)
def test_public_pages_render_when_empty(client, page):
    assert client.get(reverse(f"content:{page}")).status_code == 200


def test_seed_is_idempotent(seeded):
    from django.core.management import call_command

    call_command("seed_studio", verbosity=0)
    assert Program.objects.count() == 5
    assert LessonType.objects.count() == 8
    assert Package.objects.count() == 3
    assert SiteSettings.objects.count() == 1


def test_pricing_shows_money_and_package_maths(client, seeded):
    html = client.get(reverse("content:pricing")).content.decode()
    assert "GH₵ 1,000.00" in html  # Progress 8-Pack
    assert "GH₵ 125.00 per lesson" in html
    assert "You save GH₵ 200.00" in html  # 8 × 150 − 1000


def test_package_maths():
    program = Program.objects.create(name="P", description="d")
    lt = LessonType.objects.create(program=program, name="L", duration_minutes=45, price=Decimal("150"))
    pkg = Package.objects.create(name="Pk", lesson_type=lt, lesson_count=4, price=Decimal("540"))
    assert pkg.per_lesson == Decimal("135.00")
    assert pkg.savings == Decimal("60")
    lt.active = False
    lt.save()
    assert pkg.savings == 0


def test_inactive_and_unpublished_content_hidden(client, seeded):
    Program.objects.filter(name="Kids Piano Club").update(active=False)
    Review.objects.filter(student_name="Efua A.").update(status=Review.Status.HIDDEN)
    assert b"Kids Piano Club" not in client.get(reverse("content:lessons")).content
    assert b"Efua A." not in client.get(reverse("content:testimonials")).content


def test_testimonial_text_is_escaped(client):
    Review.objects.create(student_name="<script>x</script>", testimonial="hi", status="published")
    html = client.get(reverse("content:testimonials")).content.decode()
    assert "<script>x</script>" not in html
    assert "&lt;script&gt;" in html


class TestContactForm:
    data = {
        "name": "Kofi",
        "email": "kofi@example.com",
        "phone": "",
        "subject": "Lessons",
        "message": "Do you teach jazz piano?",
    }

    def test_valid_message_saved_and_redirects(self, client):
        response = client.post(reverse("content:contact"), self.data)
        assert response.status_code == 302 and response["Location"].endswith("?sent=1")
        msg = ContactMessage.objects.get()
        assert msg.status == "new"
        assert len(msg.ip_hash) == 64 and "127.0.0.1" not in msg.ip_hash

    def test_invalid_message_shows_errors(self, client):
        response = client.post(reverse("content:contact"), {**self.data, "email": "nope", "message": "short"})
        assert response.status_code == 400
        assert ContactMessage.objects.count() == 0

    def test_honeypot_silently_drops_spam(self, client):
        response = client.post(reverse("content:contact"), {**self.data, "website": "http://spam"})
        assert response.status_code == 302
        assert ContactMessage.objects.count() == 0

    def test_rate_limited_after_three_messages(self, client):
        for _ in range(3):
            assert client.post(reverse("content:contact"), self.data).status_code == 302
        assert client.post(reverse("content:contact"), self.data).status_code == 429
        assert ContactMessage.objects.count() == 3

    def test_requires_csrf_token(self):
        from django.test import Client

        strict = Client(enforce_csrf_checks=True)
        assert strict.post(reverse("content:contact"), self.data).status_code == 403
