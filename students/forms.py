from django import forms

from .models import Student


class StudentForm(forms.ModelForm):
    class Meta:
        model = Student
        fields = ["first_name", "last_name", "date_of_birth", "skill_level", "preferred_format", "learning_goals"]
        labels = {"date_of_birth": "Date of birth (optional)", "learning_goals": "Learning goals (optional)"}
        widgets = {
            "date_of_birth": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "learning_goals": forms.Textarea(attrs={"rows": 3}),
        }
