from django import forms

from .models import AvailabilityException, AvailabilityRule
from .slots import studio_today

TIME = forms.TimeInput(attrs={"type": "time"}, format="%H:%M")


class RuleForm(forms.ModelForm):
    class Meta:
        model = AvailabilityRule
        fields = ["day_of_week", "start_time", "end_time"]
        labels = {"day_of_week": "Day", "start_time": "From", "end_time": "To"}
        widgets = {"start_time": TIME, "end_time": TIME}


class ExceptionForm(forms.ModelForm):
    class Meta:
        model = AvailabilityException
        fields = ["date", "type", "start_time", "end_time", "reason"]
        labels = {"start_time": "From", "end_time": "To", "reason": "Reason (private)"}
        widgets = {
            "date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "start_time": TIME,
            "end_time": TIME,
            "reason": forms.TextInput(attrs={"placeholder": "Public holiday, vacation…"}),
        }

    def clean_date(self):
        day = self.cleaned_data["date"]
        if day < studio_today():
            raise forms.ValidationError("Choose today or a later date.")
        return day
