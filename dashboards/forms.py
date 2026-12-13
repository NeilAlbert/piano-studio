from django import forms


class NoteForm(forms.Form):
    note = forms.CharField(
        max_length=2000,
        min_length=3,
        widget=forms.Textarea(attrs={"rows": 3, "placeholder": "Progress, repertoire, what to work on next…"}),
        label="Add a private note",
    )
