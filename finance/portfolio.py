from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .cash import cash_fields, check_funds, lock_cash
from .models import Account, Contribution, Expense, Policy, Position, MonthlyRule


def advance(day, months=1):
    index = day.month - 1 + months
    year, month = day.year + index // 12, index % 12 + 1
    return date(year, month, min(day.day, monthrange(year, month)[1]))


def upcoming(user, today):
    horizon = today + timedelta(days=30)
    events = []
    for rule in MonthlyRule.objects.filter(user=user, next_due__lte=horizon):
        label = 'Scheduled income' if rule.category.startswith('in:') else 'Scheduled expense'
        if rule.automatic and rule.next_due <= today:
            label += ' · Pending'
        events.append((rule.next_due, label, rule.description, rule.amount, 'finance:planning'))
    for item in Position.objects.filter(user=user, next_date__lte=horizon).prefetch_related('payments'):
        if item.kind == 'holding':
            if item.due and item.next_date > item.due:
                continue
            route, label = 'finance:investments', 'Contribution'
        elif item.outstanding:
            route = 'finance:wealth'
            label = 'Repayment due to you' if item.kind == 'lent' else 'Loan payment'
        else:
            continue
        events.append((item.next_date, label, item.name, item.installment, route))
    for policy in Policy.objects.filter(user=user, next_date__lte=horizon):
        if policy.expiry and policy.expiry < max(policy.next_date, today):
            continue
        events.append((policy.next_date, 'Premium', policy.name, policy.premium, 'finance:insurance'))
    return sorted(events, key=lambda event: event[0])


class PolicyForm(forms.ModelForm):
    class Meta:
        model = Policy
        fields = ['kind', 'name', 'coverage', 'premium', 'frequency', 'next_date', 'expiry', 'cash_value']
        labels = {'kind': 'Policy type', 'name': 'Insurer and plan', 'coverage': 'Cover (₹)',
                  'premium': 'Premium (₹)', 'next_date': 'Next premium due', 'expiry': 'Expiry or maturity',
                  'cash_value': 'Current cash value (₹)'}
        widgets = {key: forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date'})
                   for key in ('next_date', 'expiry')}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['cash_value'].required = False

    def clean(self):
        data = super().clean()
        for key in ('coverage', 'premium'):
            if key in data and data[key] <= 0:
                self.add_error(key, 'Enter a positive amount.')
        data['cash_value'] = (data.get('cash_value') or 0) if data.get('kind') in ('life', 'linked') else 0
        if data['cash_value'] < 0:
            self.add_error('cash_value', 'Cash value cannot be negative.')
        return data


class PostingForm(forms.Form):
    amount = forms.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal('0.01'))
    day = forms.DateField(initial=timezone.localdate,
                          widget=forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date'}))
    account = forms.ModelChoiceField(queryset=Account.objects.none())

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        cash_fields(self, user)
        self.fields['account'].empty_label = 'Choose account'
        self.fields['day'].widget.attrs['max'] = timezone.localdate().isoformat()
        self.user = user

    def clean(self):
        data = super().clean()
        if not self.errors:
            if data['day'] > timezone.localdate():
                raise forms.ValidationError('Choose today or earlier.')
            check_funds(self.user, data['amount'], data['account'], data['funding'], data['day'])
        return data


@login_required
@transaction.atomic
def insurance(request, pk=None):
    if request.method == 'POST':
        lock_cash(request.user)
    policies = Policy.objects.filter(user=request.user).prefetch_related('premiums')
    item = get_object_or_404(policies, pk=pk) if pk else None
    form = PolicyForm(request.POST if request.method == 'POST' else None, instance=item)
    if form.is_valid():
        form.instance.user = request.user
        form.save()
        messages.success(request, 'Policy saved. Record a premium when you pay it.')
        return redirect('finance:insurance')
    return render(request, 'finance/insurance.html', {
        'title': 'Insurance', 'policies': policies.order_by('next_date'), 'editing': pk,
        'form': form, 'posting': PostingForm(user=request.user, auto_id=False),
        'today': timezone.localdate(),
    })


@login_required
@require_POST
@transaction.atomic
def post_payment(request, pk, policy=False):
    lock_cash(request.user)
    route = 'finance:insurance' if policy else 'finance:investments'
    if policy:
        item = get_object_or_404(Policy.objects.select_for_update(), user=request.user, pk=pk)
    else:
        item = get_object_or_404(Position.objects.select_for_update(), user=request.user, pk=pk, kind='holding')
    form = PostingForm(request.POST, user=request.user)
    if not form.is_valid():
        messages.error(request, ' '.join(msg for errors in form.errors.values() for msg in errors))
        return redirect(route)
    data = form.cleaned_data
    day, amount = data['day'], data['amount']
    expected = item.next_date.isoformat() if item.next_date else ''
    if request.POST.get('due', '') != expected:
        messages.error(request, 'The schedule changed. Review the latest payment before posting again.')
        return redirect(route)
    if policy:
        if item.expiry and (item.next_date > item.expiry or day > item.expiry):
            messages.error(request, 'Update the policy expiry before posting a renewal.')
            return redirect(route)
        Expense.objects.create(user=request.user, policy=item, expense_type='INSURANCE',
                               description=item.name, date_incurred=day, source=data['account'].kind,
                               account=data['account'], funding=data['funding'], amount=amount)
        item.next_date = advance(item.next_date, item.frequency)
        item.save(update_fields=['next_date'])
    else:
        if day < item.opened or (item.due and day > item.due):
            messages.error(request, 'Check the investment start and maturity dates.')
            return redirect(route)
        if item.value + amount >= Decimal('10000000000'):
            messages.error(request, 'This contribution exceeds the supported holding value.')
            return redirect(route)
        Contribution.objects.create(position=item, **data)
        item.value += amount
        if item.next_date:
            item.next_date = advance(item.next_date)
        item.save(update_fields=['next_date', 'value', 'updated'])
    messages.success(request, 'Payment recorded.')
    return redirect(route)
