from django.shortcuts import render
from django.utils import timezone

from accounts.models import User
from accounts.permissions import role_required

from .models import PackagePurchase


@role_required(User.Role.STUDENT, User.Role.PARENT)
def my_packages(request):
    purchases = (
        PackagePurchase.objects.filter(user=request.user)
        .exclude(status=PackagePurchase.Status.PENDING)
        .select_related("package__lesson_type")
        .prefetch_related("ledger")
    )
    return render(request, "billing/packages.html", {"purchases": purchases, "now": timezone.now()})
