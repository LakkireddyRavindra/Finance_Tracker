from django import forms
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm

from .models import CustomUser


class SignupForm(UserCreationForm):
    phone_number = forms.CharField(label='Phone number (optional)', max_length=15, required=False)

    class Meta:
        model = CustomUser
        fields = ('username', 'email', 'phone_number', 'password1', 'password2')

    def clean_email(self):
        email = self.cleaned_data['email'].strip()
        if CustomUser.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError('This email is already registered. Sign in instead.')
        return email


class LoginForm(AuthenticationForm):
    username = forms.CharField(label='Username or email', max_length=254,
                               widget=forms.TextInput(attrs={'autocomplete': 'username', 'autofocus': True}))
    error_messages = {
        **AuthenticationForm.error_messages,
        'invalid_login': 'Check your username or email and password, then try again.',
    }

    def clean_username(self):
        identifier = self.cleaned_data['username']
        if '@' in identifier and not CustomUser.objects.filter(username=identifier).exists():
            matches = list(CustomUser.objects.filter(email__iexact=identifier)
                           .values_list('username', flat=True)[:2])
            if len(matches) == 1:
                return matches[0]
        return identifier
