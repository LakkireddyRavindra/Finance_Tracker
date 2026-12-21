from decimal import Decimal

from django import forms
from django.utils import timezone

from .models import Income, Expense, SavingsGoal


class EntryForm(forms.ModelForm):
    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['account'].queryset = user.account_set.all()
        self.fields['account'].empty_label = 'Unassigned'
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

    class Meta:
        model = Income
        fields = ['income_type', 'amount', 'date_received', 'account', 'description']


class ExpenseForm(EntryForm):
    date_field = 'date_incurred'

    class Meta:
        model = Expense
        fields = ['expense_type', 'amount', 'date_incurred', 'source', 'account', 'description']


class GoalForm(forms.ModelForm):
    opening = forms.DecimalField(label='Already saved (optional)', required=False, min_value=0,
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
    action = forms.ChoiceField(choices=[('deposit', 'Deposit'), ('withdraw', 'Withdraw')])
    amount = forms.DecimalField(min_value=Decimal('0.01'), max_digits=12, decimal_places=2)
