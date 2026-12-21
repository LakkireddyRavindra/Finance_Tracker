from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from .forms import LoginForm, SignupForm


def home_view(request):
    if request.user.is_authenticated:
        return redirect('finance:dashboard')
    return render(request, 'users/home.html')


def signup_view(request):
    if request.user.is_authenticated:
        return redirect('finance:dashboard')
    form = SignupForm(request.POST if request.method == 'POST' else None)
    if form.is_valid():
        login(request, form.save())
        return redirect('finance:dashboard')
    return render(request, 'users/auth.html', {'form': form, 'signup': True})


login_view = LoginView.as_view(authentication_form=LoginForm, template_name='users/auth.html', redirect_authenticated_user=True)


@require_POST
def logout_view(request):
    logout(request)
    return redirect('home')


@login_required
def dashboard_view(request):
    return redirect('finance:dashboard')
