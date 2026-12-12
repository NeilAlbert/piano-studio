from datetime import datetime

from django import forms

from billing.credits import usable_purchases
from catalog.models import LessonType
from content.models import SiteSettings
from scheduling.slots import studio_today
from students.access import manageable_students

from .models import Booking


def _lesson_types():
    return LessonType.objects.active().filter(program__active=True).select_related("program")


class LessonTypeField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return f"{obj.name} · {obj.duration_minutes} min · {obj.program.name}"


class FindTimesForm(forms.Form):
    """Step 1 (GET): who, which lesson, which day."""

    student = forms.ModelChoiceField(queryset=None, empty_label=None, label="Student")
    lesson_type = LessonTypeField(queryset=None, empty_label=None, label="Lesson")
    date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"), label="Day")

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["student"].queryset = manageable_students(user)
        self.fields["lesson_type"].queryset = _lesson_types()
        today = studio_today()
        self.fields["date"].widget.attrs["min"] = today.isoformat()

    def clean_date(self):
        day = self.cleaned_data["date"]
        if day < studio_today():
            raise forms.ValidationError("Choose today or a later day.")
        return day


class BookForm(forms.Form):
    """Step 2 (POST): the chosen time and how to pay."""

    student = forms.ModelChoiceField(queryset=None, widget=forms.HiddenInput)
    lesson_type = forms.ModelChoiceField(queryset=None, widget=forms.HiddenInput)
    start = forms.CharField(widget=forms.HiddenInput, error_messages={"required": "Choose a time."})
    method = forms.ChoiceField(
        choices=[
            (Booking.PaymentMethod.PACKAGE_CREDIT, "Use a package credit"),
            (Booking.PaymentMethod.PAYSTACK, "Pay online (card or mobile money)"),
        ],
        widget=forms.RadioSelect,
        label="Payment",
    )
    purchase = forms.ModelChoiceField(queryset=None, required=False, empty_label=None, label="Package")
    weeks = forms.TypedChoiceField(coerce=int, initial=1, label="Repeat weekly")
    notes = forms.CharField(
        max_length=500, required=False, widget=forms.Textarea(attrs={"rows": 2}), label="Notes for the teacher"
    )

    def __init__(self, *args, user, lesson_type=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["student"].queryset = manageable_students(user)
        self.fields["lesson_type"].queryset = _lesson_types()
        self.fields["purchase"].queryset = usable_purchases(user, lesson_type)
        max_weeks = SiteSettings.load().max_series_weeks
        self.fields["weeks"].choices = [(1, "No, just this lesson")] + [
            (n, f"Every week for {n} weeks") for n in range(2, max_weeks + 1)
        ]

    def clean_start(self):
        try:
            value = datetime.fromisoformat(self.cleaned_data["start"])
        except ValueError as exc:
            raise forms.ValidationError("Choose a time from the list.") from exc
        if value.tzinfo is None:
            raise forms.ValidationError("Choose a time from the list.")
        return value

    def clean(self):
        data = super().clean()
        if data.get("method") == Booking.PaymentMethod.PACKAGE_CREDIT and not data.get("purchase"):
            self.add_error("purchase", "Choose the package to use.")
        return data


class CancelForm(forms.Form):
    reason = forms.CharField(max_length=500, required=False, label="Reason (optional)")


class RescheduleForm(forms.Form):
    start = forms.CharField(widget=forms.HiddenInput)

    def clean_start(self):
        try:
            value = datetime.fromisoformat(self.cleaned_data["start"])
        except ValueError as exc:
            raise forms.ValidationError("Choose a time from the list.") from exc
        if value.tzinfo is None:
            raise forms.ValidationError("Choose a time from the list.")
        return value
