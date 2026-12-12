import pytest
from django.core.cache import cache
from django.core.management import call_command


@pytest.fixture(autouse=True)
def _clear_cache():
    # Rate-limit counters live in the cache; keep tests independent.
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def seeded(db):
    call_command("seed_studio", verbosity=0)


@pytest.fixture
def make_user(db):
    from accounts.models import User

    def _make(email="pat@example.com", password="a-long-pass-phrase", role=User.Role.STUDENT, verified=True, **extra):
        user = User.objects.create_user(email, password, role=role, **extra)
        if verified:
            from allauth.account.models import EmailAddress

            EmailAddress.objects.create(user=user, email=user.email, verified=True, primary=True)
        return user

    return _make
