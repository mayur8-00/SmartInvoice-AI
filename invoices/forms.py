from django import forms
from .models import Invoice

class InvoiceUploadForm(forms.ModelForm):
    class Meta:
        model = Invoice
        fields = ["source_file"]
        widgets = {"source_file": forms.ClearableFileInput(attrs={"class": "form-control", "accept": ".png,.jpg,.jpeg"})}

    def clean_source_file(self):
        file = self.cleaned_data["source_file"]
        if file:
            if file.size > 10 * 1024 * 1024:
                raise forms.ValidationError("File size must be 10 MB or less.")
            ext = file.name.lower().rsplit(".", 1)[-1]
            if ext not in {"png", "jpg", "jpeg"}:
                raise forms.ValidationError("Only PNG and JPG images are supported in this starter.")
        return file
