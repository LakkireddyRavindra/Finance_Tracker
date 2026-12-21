import calendar
from datetime import date
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .services import activity, summary
from .models import Account, Budget, Expense, Income, MonthlyRule


class AccountForm(forms.ModelForm):
    class Meta:
        model = Account
        fields = ['name', 'kind']


class BudgetForm(forms.ModelForm):
    limit = forms.DecimalField(min_value=Decimal('0.01'), max_digits=12, decimal_places=2)

    class Meta:
        model = Budget
        fields = ['category', 'limit']


class RuleForm(forms.ModelForm):
    amount = forms.DecimalField(min_value=Decimal('0.01'), max_digits=12, decimal_places=2)

    class Meta:
        model = MonthlyRule
        fields = ['description', 'category', 'account', 'amount', 'start']
        widgets = {'start': forms.DateInput(attrs={'type': 'date'})}
        labels = {'start': 'First payment date'}

    def clean_start(self):
        day = self.cleaned_data['start']
        if day < timezone.localdate():
            raise forms.ValidationError('Choose today or a future date.')
        return day


@transaction.atomic
def post_due(user, today):
    rules = MonthlyRule.objects.select_for_update().filter(user=user, next_due__lte=today)
    count = 0
    for rule in rules:
        account = Account.objects.get(user=user, pk=rule.account_id)
        while rule.next_due <= today:
            day = rule.next_due
            common = dict(user=user, account=account, amount=rule.amount, description=rule.description)
            kind, category = rule.category.split(':')
            if kind == 'in':
                Income.objects.create(**common, income_type=category, date_received=day)
            else:
                Expense.objects.create(**common, expense_type=category, date_incurred=day, source=account.kind)
            year, month = day.year + day.month // 12, day.month % 12 + 1
            rule.next_due = date(year, month, min(rule.start.day, calendar.monthrange(year, month)[1]))
            count += 1
        rule.save(update_fields=['next_due'])
    return count


@login_required
def planning(request):
    user = request.user
    today = timezone.localdate()
    month = today.replace(day=1)
    accounts = Account.objects.filter(user=user)
    action = request.POST.get('action')
    forms_by_name = {key: cls(request.POST if action == key else None, prefix=key)
                     for key, cls in [('account', AccountForm), ('budget', BudgetForm), ('rule', RuleForm)]}
    forms_by_name['rule'].fields['account'].queryset = accounts
    if action == 'post':
        count = post_due(user, today)
        messages.success(request, f'Posted {count} due transactions.')
        return redirect('finance:planning')
    form = forms_by_name.get(action)
    if form and form.is_valid():
        item = form.save(commit=False)
        item.user = user
        if action == 'budget':
            Budget.objects.update_or_create(user=user, category=item.category, month=month,
                                            defaults={'limit': item.limit})
        elif action == 'account':
            _, created = Account.objects.get_or_create(user=user, name=item.name, defaults={'kind': item.kind})
            if not created:
                form.add_error('name', 'That account already exists.')
        else:
            item.next_due = item.start
            item.save()
        if not form.errors:
            messages.success(request, 'Plan saved.')
            return redirect('finance:planning')

    def totals(qs, field):
        return dict(qs.values(field).annotate(total=Sum('amount')).values_list(field, 'total'))

    incoming = totals(Income.objects.filter(user=user), 'account_id')
    expenses = Expense.objects.filter(user=user)
    outgoing = totals(expenses, 'account_id')
    balances = [(a.name, incoming.get(a.pk, 0) - outgoing.get(a.pk, 0)) for a in accounts]
    if None in incoming or None in outgoing:
        balances.append(('Unassigned', incoming.get(None, 0) - outgoing.get(None, 0)))
    spending = totals(expenses.filter(date_incurred__range=(month, today)), 'expense_type')
    budgets = Budget.objects.filter(user=user, month=month)
    for budget in budgets:
        budget.spent = spending.get(budget.category, 0)
        budget.remaining = budget.limit - budget.spent
    return render(request, 'finance/planning.html', {
        **forms_by_name, 'title': 'Planning', 'month': month, 'balances': balances, 'cash': summary(activity(user)),
        'budgets': budgets, 'rules': MonthlyRule.objects.filter(user=user).select_related('account'),
    })


@login_required
@require_POST
def stop_rule(request, pk):
    get_object_or_404(MonthlyRule, user=request.user, pk=pk).delete()
    messages.success(request, 'Schedule stopped. Posted transactions are unchanged.')
    return redirect('finance:planning')
