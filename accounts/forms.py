from allauth.account.forms import SignupForm as AllauthSignupForm
from django import forms

from .models import Profile, User


class SignupForm(AllauthSignupForm):
    """Public sign-up. Only the self-service roles (student, parent) can be chosen here."""

    first_name = forms.CharField(
        max_length=80, label="First name", widget=forms.TextInput(attrs={"autocomplete": "given-name"})
    )
    last_name = forms.CharField(
        max_length=80, label="Last name", widget=forms.TextInput(attrs={"autocomplete": "family-name"})
    )
    role = forms.ChoiceField(
        label="I am signing up as",
        choices=[(r.value, r.label) for r in User.SELF_SERVICE_ROLES],
        initial=User.Role.STUDENT,
        widget=forms.RadioSelect,
        help_text="Parents can add and book for their children.",
    )
    phone = forms.CharField(
        max_length=25, required=False, label="Phone (optional)", widget=forms.TextInput(attrs={"autocomplete": "tel"})
    )

    field_order = ["first_name", "last_name", "email", "phone", "role", "password1", "password2"]

    def clean_role(self):
        role = self.cleaned_data["role"]
        if role not in User.SELF_SERVICE_ROLES:  # defence in depth; ChoiceField already rejects it
            raise forms.ValidationError("Choose student or parent.")
        return role

    def save(self, request):
        user = super().save(request)
        user.first_name = self.cleaned_data["first_name"].strip()
        user.last_name = self.cleaned_data["last_name"].strip()
        user.role = self.cleaned_data["role"]
        user.save()
        Profile.objects.update_or_create(user=user, defaults={"phone": self.cleaned_data.get("phone", "").strip()})
        return user


class ProfileForm(forms.Form):
    first_name = forms.CharField(max_length=80)
    last_name = forms.CharField(max_length=80)
    phone = forms.CharField(max_length=25, required=False)
    address = forms.CharField(max_length=255, required=False)

    def __init__(self, *args, user: User, **kwargs):
        self.user = user
        profile, _ = Profile.objects.get_or_create(user=user)
        kwargs.setdefault(
            "initial",
            {
                "first_name": user.first_name,
                "last_name": user.last_name,
                "phone": profile.phone,
                "address": profile.address,
            },
        )
        super().__init__(*args, **kwargs)

    def save(self):
        data = self.cleaned_data
        self.user.first_name = data["first_name"].strip()
        self.user.last_name = data["last_name"].strip()
        self.user.save(update_fields=["first_name", "last_name"])
        Profile.objects.update_or_create(
            user=self.user, defaults={"phone": data["phone"].strip(), "address": data["address"].strip()}
        )
