import re

import bcrypt
import pytest
from allauth.account.models import EmailAddress
from django.contrib.auth import authenticate
from django.core import mail
from django.urls import reverse

from accounts.models import Profile, User

pytestmark = pytest.mark.django_db

PASSWORD = "a-long-pass-phrase"


def signup(client, **overrides):
    data = {
        "first_name": "Ama",
        "last_name": "Owusu",
        "email": "ama@example.com",
        "phone": "+233 20 000 0000",
        "role": "parent",
        "password1": PASSWORD,
        "password2": PASSWORD,
    }
    data.update(overrides)
    return client.post(reverse("account_signup"), data)


class TestSignup:
    def test_signup_creates_unverified_user_with_role_and_profile(self, client):
        response = signup(client)
        assert response.status_code == 302
        user = User.objects.get(email="ama@example.com")
        assert (user.first_name, user.last_name, user.role) == ("Ama", "Owusu", "parent")
        assert not user.is_staff and not user.is_superuser
        assert Profile.objects.get(user=user).phone == "+233 20 000 0000"
        assert not EmailAddress.objects.get(user=user).verified
        assert len(mail.outbox) == 1
        assert "ama@example.com" in mail.outbox[0].to

    @pytest.mark.parametrize("role", ["admin", "instructor", "superuser"])
    def test_signup_cannot_pick_a_privileged_role(self, client, role):
        response = signup(client, role=role)
        assert response.status_code == 200  # form redisplayed with an error
        assert not User.objects.filter(email="ama@example.com").exists()

    def test_signup_page_renders_in_site_layout(self, client):
        response = client.get(reverse("account_signup"))
        assert response.status_code == 200
        html = response.content.decode()
        assert 'class="auth-card"' in html and 'class="site-header"' in html
        assert 'class="role-pick"' in html

    def test_weak_password_rejected(self, client):
        signup(client, password1="12345678", password2="12345678")
        assert not User.objects.filter(email="ama@example.com").exists()


class TestVerificationAndLogin:
    def test_login_blocked_until_email_verified_then_allowed(self, client):
        signup(client)
        client.logout()
        response = client.post(reverse("account_login"), {"login": "ama@example.com", "password": PASSWORD})
        assert response.status_code == 302
        assert response["Location"] == reverse("account_email_verification_sent")
        assert "_auth_user_id" not in client.session

        # Follow the emailed link (key is in the body), confirm, and land logged in.
        body = mail.outbox[-1].body
        confirm_url = re.search(r"https?://[^/]+(/accounts/confirm-email/[^\s]+/)", body).group(1)
        response = client.post(confirm_url)
        assert response.status_code == 302
        assert EmailAddress.objects.get(email="ama@example.com").verified
        assert client.session.get("_auth_user_id")

    def test_verified_user_logs_in_and_is_routed_by_role(self, client, make_user):
        make_user("kid@example.com", role=User.Role.STUDENT)
        response = client.post(
            reverse("account_login"), {"login": "KID@example.com", "password": PASSWORD}, follow=True
        )
        assert response.redirect_chain[-1][0] == reverse("accounts:member_home")

    def test_suspended_user_cannot_log_in(self, client, make_user):
        make_user("gone@example.com", is_active=False)
        client.post(reverse("account_login"), {"login": "gone@example.com", "password": PASSWORD})
        assert "_auth_user_id" not in client.session

    def test_failed_logins_are_rate_limited(self, client, make_user):
        make_user("pat@example.com")
        for _ in range(5):
            client.post(reverse("account_login"), {"login": "pat@example.com", "password": "wrong-password"})
        response = client.post(reverse("account_login"), {"login": "pat@example.com", "password": PASSWORD})
        # Even the right password is refused while locked out, with a clear message.
        assert "_auth_user_id" not in client.session
        assert b"Too many failed login attempts" in response.content


class TestPasswordReset:
    def test_reset_email_sent_for_known_address(self, client, make_user):
        make_user("pat@example.com")
        response = client.post(reverse("account_reset_password"), {"email": "pat@example.com"})
        assert response.status_code == 302
        assert len(mail.outbox) == 1
        assert "/accounts/password/reset/key/" in mail.outbox[0].body

    def test_unknown_address_gets_same_response(self, client):
        response = client.post(reverse("account_reset_password"), {"email": "nobody@example.com"})
        assert response.status_code == 302  # no account enumeration


class TestRoles:
    def test_admin_role_gets_admin_site_access(self, make_user):
        user = make_user("owner@example.com", role=User.Role.ADMIN)
        assert user.is_staff and user.is_superuser

    def test_demoting_admin_revokes_access(self, make_user):
        user = make_user("owner@example.com", role=User.Role.ADMIN)
        user.role = User.Role.PARENT
        user.save()
        user.refresh_from_db()
        assert not user.is_staff and not user.is_superuser

    def test_instructor_gets_limited_admin(self, make_user):
        teacher = make_user("teacher@example.com", role=User.Role.INSTRUCTOR)
        assert teacher.is_staff and not teacher.is_superuser
        assert teacher.has_perm("catalog.change_lessontype") and teacher.has_perm("scheduling.add_availabilityrule")
        assert teacher.has_perm("billing.view_payment") and not teacher.has_perm("billing.change_refund")
        assert not teacher.has_perm("accounts.change_user")
        teacher.role = User.Role.PARENT
        teacher.save()
        teacher = User.objects.get(pk=teacher.pk)  # fresh permission cache
        assert not teacher.is_staff and not teacher.groups.exists()

    def test_dashboard_routes(self, client, make_user):
        cases = {
            User.Role.STUDENT: reverse("accounts:member_home"),
            User.Role.PARENT: reverse("accounts:member_home"),
            User.Role.INSTRUCTOR: reverse("accounts:instructor_home"),
            User.Role.ADMIN: reverse("admin:index"),
        }
        for i, (role, target) in enumerate(cases.items()):
            client.force_login(make_user(f"u{i}@example.com", role=role))
            assert client.get(reverse("accounts:dashboard"))["Location"] == target

    def test_student_cannot_open_instructor_area(self, client, make_user):
        client.force_login(make_user(role=User.Role.STUDENT))
        assert client.get(reverse("accounts:instructor_home")).status_code == 403

    def test_dashboard_requires_login(self, client):
        response = client.get(reverse("accounts:dashboard"))
        assert response.status_code == 302
        assert response["Location"].startswith(reverse("account_login"))


class TestProfile:
    def test_update_profile(self, client, make_user):
        user = make_user()
        client.force_login(user)
        response = client.post(
            reverse("accounts:profile"),
            {"first_name": "Pat", "last_name": "Boateng", "phone": "0200000000", "address": "Osu"},
        )
        assert response.status_code == 302
        user.refresh_from_db()
        assert user.get_full_name() == "Pat Boateng"
        assert user.profile.address == "Osu"


class TestLegacyPhpPasswords:
    def make_legacy_user(self, password):
        php_hash = bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=4)).decode().replace("$2b$", "$2y$", 1)
        user = User.objects.create(email="legacy@example.com", password=f"php_bcrypt${php_hash}")
        EmailAddress.objects.create(user=user, email=user.email, verified=True, primary=True)
        return user

    def test_php_hash_accepted_then_upgraded(self):
        self.make_legacy_user(PASSWORD)
        user = authenticate(email="legacy@example.com", password=PASSWORD)
        assert user is not None
        user.refresh_from_db()
        assert user.password.startswith("pbkdf2_sha256$")  # re-hashed on first login
        assert user.check_password(PASSWORD)

    def test_wrong_password_rejected(self):
        self.make_legacy_user(PASSWORD)
        assert authenticate(email="legacy@example.com", password="not-the-password") is None

    def test_legacy_user_logs_in_through_site(self, client):
        self.make_legacy_user(PASSWORD)
        client.post(reverse("account_login"), {"login": "legacy@example.com", "password": PASSWORD})
        assert client.session.get("_auth_user_id")
