from decimal import Decimal

from django import forms
from django.utils import timezone

from .models import Income, Expense, SavingsGoal, Account
from .cash import check_funds, cash_fields, income_options, validate_credit_change
from .services import activity


class EntryForm(forms.ModelForm):
    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['account'].queryset = user.account_set.all()
        self.fields['account'].empty_label = 'Unassigned'
        self.user = user
        if self.fields['account'].queryset.exists():
            self.fields['account'].required = True
            self.fields['account'].empty_label = 'Select account'
        today = timezone.localdate()
        field = self.fields[self.date_field]
        field.widget = forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date', 'max': today.isoformat()})
        field.initial = today
        self.fields['amount'].widget.attrs['min'] = '0.01'
        self.fields['description'].widget.attrs['rows'] = 2

    def clean(self):
        data = super().clean()
        if data.get(self.date_field) and data[self.date_field] > timezone.localdate():
            self.add_error(self.date_field, 'Choose today or an earlier date.')
        return data

    def clean_amount(self):
        if self.cleaned_data['amount'] <= 0:
            raise forms.ValidationError('Enter a positive amount.')
        return self.cleaned_data['amount']


class IncomeForm(EntryForm):
    date_field = 'date_received'

    def clean(self):
        data = super().clean()
        if self.instance.pk and not self.errors:
            validate_credit_change(self.user, ('income', self.instance.pk),
                                   (data.get('account'), data['date_received'], data['amount']))
            linked = [r for r in activity(self.user) if r.funding_id == self.instance.pk]
            if any(r.kind == 'savings' and r.day.replace(day=1) != data['date_received'].replace(day=1)
                   for r in linked):
                raise forms.ValidationError('Savings deposits must use income from the same month.')
            if linked and (data.get('amount', 0) < -sum(r.amount for r in linked)
                           or data.get('date_received', self.instance.date_received) > min(r.day for r in linked)):
                raise forms.ValidationError('This change conflicts with payments funded by this income.')
        return data

    class Meta:
        model = Income
        fields = ['income_type', 'amount', 'date_received', 'account', 'description']


class ExpenseForm(EntryForm):
    date_field = 'date_incurred'

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, user=user, **kwargs)
        self.original = ('expense', self.instance.pk)
        self.fields['funding'] = income_options(user, self.original)
        self.fields['source'].required = False
        if user.account_set.exists():
            self.fields['source'].widget = forms.HiddenInput()

    def clean(self):
        data = super().clean()
        if not self.errors:
            account = data.get('account')
            data['source'] = account.kind if account else data.get('source') or 'OTHER'
            check_funds(self.user, data['amount'], account, data.get('funding'),
                        data['date_incurred'], self.original)
        return data

    class Meta:
        model = Expense
        fields = ['expense_type', 'amount', 'date_incurred', 'source', 'account', 'funding', 'description']


class GoalForm(forms.ModelForm):
    opening = forms.DecimalField(label='Savings held before tracking (no cash deduction)', required=False, min_value=0,
                                 max_digits=12, decimal_places=2)

    class Meta:
        model = SavingsGoal
        fields = ['goal_name', 'target_amount', 'target_date', 'description']
        widgets = {'target_date': forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date'}),
                   'description': forms.Textarea(attrs={'rows': 2})}

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        if self.instance.pk:
            del self.fields['opening']

    def clean_goal_name(self):
        name = self.cleaned_data['goal_name']
        if SavingsGoal.objects.filter(user=self.user, goal_name__iexact=name).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError('That goal already exists. Use Deposit to add money.')
        return name

    def clean_target_date(self):
        day = self.cleaned_data['target_date']
        if day < timezone.localdate() and day != self.instance.target_date:
            raise forms.ValidationError('Choose today or a future date.')
        return day

    def clean(self):
        data = super().clean()
        target = data.get('target_amount')
        saved = self.instance.current_amount or data.get('opening') or 0
        if target is not None and (target <= 0 or target < saved):
            self.add_error('target_amount', 'Target must be positive and cover the amount saved.')
        return data


class MovementForm(forms.Form):
    account = forms.ModelChoiceField(queryset=Account.objects.none(), required=False)

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        cash_fields(self, user)
        self.fields['account'].required = user.account_set.exists()
        field = self.fields['funding']
        field.queryset = field.queryset.filter(date_received__gte=timezone.localdate().replace(day=1))
        field.empty_label = 'Choose income for deposits'
        if field.queryset.count() == 1:
            field.initial = field.queryset.first().pk

    action = forms.ChoiceField(choices=[('deposit', 'Deposit'), ('withdraw', 'Withdraw')])
    amount = forms.DecimalField(min_value=Decimal('0.01'), max_digits=12, decimal_places=2)
