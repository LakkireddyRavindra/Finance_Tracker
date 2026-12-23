"""Reconcile physical locations and income allocations independently."""
from collections import Counter
from decimal import Decimal

from django import forms
from django.contrib.auth import get_user_model
from django.utils import timezone

from .models import Account, Income, Transfer
from .services import activity
from .templatetags.finance_filters import money


def lock_cash(user):
    # All interactive balance checks run under this per-owner transaction lock.
    get_user_model().objects.select_for_update().only('pk').get(pk=user.pk)


def locations(user, rows):
    amounts = Counter()
    for row in rows:
        amounts[row.account_id] += row.amount
    result = [(a.name, a.get_kind_display(), amounts[a.pk]) for a in
              Account.objects.filter(user=user).order_by('kind', 'name')]
    if amounts[None]:
        result.append(('Unassigned', 'Location unknown', amounts[None]))
    return result


def validate_credit_change(user, original, replacement=None):
    # Compare end-of-day balances so existing shortfalls can be corrected incrementally.
    rows = activity(user)
    old = next((r for r in rows if (r.kind, r.pk) == original), None)
    if not old or old.amount <= 0 or old.account_id is None:
        return
    daily = Counter()
    for row in rows:
        if row.account_id == old.account_id:
            daily[row.day] += row.amount
    changes = Counter({old.day: -old.amount})
    if replacement:
        account, day, amount = replacement
        if account and account.pk == old.account_id:
            changes[day] += amount
    balance = delta = 0
    for day in sorted(daily.keys() | changes.keys()):
        balance += daily[day]
        delta += changes[day]
        if delta < 0 and balance + delta < 0:
            raise forms.ValidationError(
                f'This change would leave {old.location} short by {money(-balance - delta)} on {day:%d %b %Y}.')


def allocations(rows):
    used = Counter()
    for row in rows:
        if row.funding_id:
            used[row.funding_id] -= row.amount
    return [(row, row.amount - used[row.pk]) for row in rows if row.kind == 'income']


def income_options(user, original=None):
    queryset = Income.objects.filter(user=user, date_received__lte=timezone.localdate())
    field = forms.ModelChoiceField(queryset=queryset, required=False, label='Funding source',
                                   empty_label='Use account balance')
    used = Counter()
    for row in activity(user):
        if row.funding_id and not (original and (row.kind, row.pk) == original):
            used[row.funding_id] -= row.amount
    field.label_from_instance = lambda item: (
        f'{item.date_received:%d %b %Y} · {item.get_income_type_display()} #{item.pk} · '
        f'{money(item.amount - used[item.pk])} left')
    return field


def check_funds(user, amount, account, funding, day, original=None, current_only=False):
    rows = [r for r in activity(user) if (r.kind, r.pk) != original]
    if current_only and (not funding or funding.date_received < day.replace(day=1)):
        raise forms.ValidationError('Choose income received this month to fund this deposit.')
    if funding:
        if funding.date_received > day:
            raise forms.ValidationError('The selected income was received after this payment date.')
        available = funding.amount + sum(r.amount for r in rows if r.funding_id == funding.pk)
        if amount > available:
            raise forms.ValidationError(f'Only {money(available)} remains from this income. Choose another source.')
    if account or current_only:
        key = account.pk if account else None
        available = sum(r.amount for r in rows if r.account_id == key and r.day <= day)
        # An earlier entry must also leave room for later recorded payments.
        later = Counter()
        for row in rows:
            if row.account_id == key and row.day > day:
                later[row.day] += row.amount
        minimum = available
        for next_day in sorted(later):
            available += later[next_day]
            minimum = min(minimum, available)
        if amount > minimum:
            name = account.name if account else 'Unassigned'
            raise forms.ValidationError(f'{name} has {money(minimum)} available for this payment. Check the date or transfer money first.')


def cash_fields(form, user, original=None):
    form.fields['account'].queryset = Account.objects.filter(user=user)
    form.fields['account'].empty_label = 'Unassigned'
    form.fields['funding'] = income_options(user, original)


class TransferForm(forms.ModelForm):
    amount = forms.DecimalField(min_value=Decimal('0.01'), decimal_places=2, max_digits=12)

    class Meta:
        model = Transfer
        fields = ['source', 'destination', 'amount', 'day']
        widgets = {'day': forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date'})}

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        for name in ('source', 'destination'):
            self.fields[name].queryset = user.account_set.all()
        self.fields['day'].widget.attrs['max'] = timezone.localdate().isoformat()

    def clean(self):
        data = super().clean()
        if self.errors:
            return data
        if data['source'] == data['destination']:
            raise forms.ValidationError('Choose two different accounts.')
        if data['day'] > timezone.localdate():
            raise forms.ValidationError('Choose today or earlier.')
        check_funds(self.user, data['amount'], data['source'], None, data['day'])
        return data
