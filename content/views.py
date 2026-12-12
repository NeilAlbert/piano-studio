import logging

from django.contrib import messages
from django.db.models import Prefetch
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_http_methods

from catalog.models import LessonType, Package, Program
from core.ratelimit import allow, ip_hash

from .forms import ContactForm
from .models import FAQ, Testimonial

logger = logging.getLogger(__name__)

CONTACT_LIMIT = 3  # messages
CONTACT_WINDOW = 600  # seconds


def _active_packages():
    return Package.objects.active().select_related("lesson_type")


@require_GET
def home(request):
    return render(
        request,
        "content/home.html",
        {
            "programs": Program.objects.active()[:3],
            "testimonials": Testimonial.objects.published()[:3],
            "faqs": FAQ.objects.filter(active=True)[:4],
            "packages": _active_packages()[:3],
        },
    )


@require_GET
def about(request):
    return render(request, "content/about.html")


@require_GET
def lessons(request):
    programs = Program.objects.active().prefetch_related(
        Prefetch("lesson_types", queryset=LessonType.objects.active().order_by("duration_minutes", "is_trial"))
    )
    return render(request, "content/lessons.html", {"programs": programs})


@require_GET
def pricing(request):
    types = LessonType.objects.active().filter(program__active=True).select_related("program")
    return render(
        request,
        "content/pricing.html",
        {
            "trials": [t for t in types if t.is_trial],
            "singles": [t for t in types if not t.is_trial],
            "packages": _active_packages(),
        },
    )


@require_GET
def testimonials(request):
    return render(request, "content/testimonials.html", {"testimonials": Testimonial.objects.published()[:50]})


@require_GET
def faq(request):
    return render(request, "content/faq.html", {"faqs": FAQ.objects.filter(active=True)})


@require_http_methods(["GET", "POST"])
def contact(request):
    if request.method == "GET":
        sent = request.GET.get("sent") == "1"
        return render(request, "content/contact.html", {"form": ContactForm(), "sent": sent})

    form = ContactForm(request.POST)
    if not allow(request, "contact", CONTACT_LIMIT, CONTACT_WINDOW):
        messages.error(request, "Too many messages sent. Please try again later.")
        return render(request, "content/contact.html", {"form": form, "sent": False}, status=429)
    if not form.is_valid():
        return render(request, "content/contact.html", {"form": form, "sent": False}, status=400)

    if form.is_spam:
        logger.info("contact form honeypot triggered")
    else:
        message = form.save(commit=False)
        message.ip_hash = ip_hash(request)
        message.save()
        from notifications.events import contact_message

        contact_message(message)
        logger.info("contact message received", extra={"contact_message_id": message.pk})
    # Same response either way, so bots learn nothing. Redirect so a refresh can't resend.
    return redirect(f"{request.path}?sent=1")
