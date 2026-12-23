import calendar
from datetime import date
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Sum
from django.urls import reverse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .services import activity, summary
from .cash import check_funds, locations, lock_cash, validate_credit_change
from .models import Account, Budget, Expense, Income, MonthlyRule, BalanceCheck


class AccountForm(forms.ModelForm):
    opening = forms.DecimalField(required=False, min_value=0, max_digits=12, decimal_places=2,
                                 label='Opening balance before tracked activity')
    opened = forms.DateField(required=False, initial=timezone.localdate,
                             widget=forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date'}))

    def clean_opened(self):
        day = self.cleaned_data.get('opened') or timezone.localdate()
        if day > timezone.localdate():
            raise forms.ValidationError('Choose today or earlier.')
        return day

    class Meta:
        model = Account
        fields = ['name', 'kind', 'opening', 'opened']


class BudgetForm(forms.ModelForm):
    limit = forms.DecimalField(min_value=Decimal('0.01'), max_digits=12, decimal_places=2)

    class Meta:
        model = Budget
        fields = ['category', 'limit']


class RuleForm(forms.ModelForm):
    amount = forms.DecimalField(min_value=Decimal('0.01'), max_digits=12, decimal_places=2)

    class Meta:
        model = MonthlyRule
        fields = ['description', 'category', 'account', 'amount', 'start', 'automatic']
        widgets = {'start': forms.DateInput(attrs={'type': 'date'})}
        labels = {'start': 'First payment date', 'automatic': 'Record automatically when due'}

    def clean_start(self):
        day = self.cleaned_data['start']
        if day < timezone.localdate():
            raise forms.ValidationError('Choose today or a future date.')
        return day


@transaction.atomic
def post_due(user, today, automatic_only=False):
    lock_cash(user)
    rules = MonthlyRule.objects.select_for_update().filter(user=user, next_due__lte=today)
    if automatic_only:
        rules = rules.filter(automatic=True)
    count = 0
    for rule in rules.order_by('category', 'pk'):
        account = Account.objects.get(user=user, pk=rule.account_id)
        while rule.next_due <= today:
            day = rule.next_due
            common = dict(user=user, account=account, amount=rule.amount, description=rule.description)
            kind, category = rule.category.split(':')
            if kind == 'in':
                Income.objects.create(**common, income_type=category, date_received=day)
            else:
                try:
                    check_funds(user, rule.amount, account, None, day)
                except forms.ValidationError:
                    break
                Expense.objects.create(**common, expense_type=category, date_incurred=day, source=account.kind)
            year, month = day.year + day.month // 12, day.month % 12 + 1
            rule.next_due = date(year, month, min(rule.start.day, calendar.monthrange(year, month)[1]))
            count += 1
        rule.save(update_fields=['next_due'])
    return count


class CheckForm(forms.ModelForm):
    class Meta:
        model = BalanceCheck
        fields = ['account', 'actual']
        labels = {'actual': 'Actual available balance (₹)'}


def plan_page(tab):
    return redirect(reverse('finance:planning') + '?tab=' + tab)


@login_required
@transaction.atomic
def planning(request):
    user = request.user
    if request.method == 'POST':
        lock_cash(user)
    today = timezone.localdate()
    month = today.replace(day=1)
    accounts = Account.objects.filter(user=user)
    action = request.POST.get('action')
    tab = action or request.GET.get('tab', 'account')
    if tab not in ('budget', 'rule', 'check'):
        tab = 'account'
    edit_id = request.GET.get('account')
    editing = get_object_or_404(accounts, pk=edit_id) if edit_id and edit_id.isdecimal() else None
    forms_by_name = {key: cls(request.POST if action == key else None, prefix=key)
                     for key, cls in [('account', AccountForm), ('budget', BudgetForm), ('rule', RuleForm), ('check', CheckForm)]}
    if editing:
        forms_by_name['account'] = AccountForm(request.POST if action == 'account' else None,
                                               prefix='account', instance=editing)
    forms_by_name['rule'].fields['account'].queryset = accounts
    forms_by_name['check'].fields['account'].queryset = accounts
    if action == 'post':
        count = post_due(user, today)
        messages.success(request, f'Posted {count} due transactions.')
        if MonthlyRule.objects.filter(user=user, next_due__lte=today).exists():
            messages.warning(request, 'Some payments remain pending. Check the account balance on their due dates.')
        return plan_page('rule')
    form = forms_by_name.get(action)
    if form and form.is_valid():
        item = form.save(commit=False)
        if action == 'check':
            item.recorded = sum(row.amount for row in activity(user) if row.account_id == item.account_id)
            item.save()
            messages.success(request, 'Balance checked. No transactions were changed.')
            return plan_page('check')
        item.user = user
        if action == 'budget':
            Budget.objects.update_or_create(user=user, category=item.category, month=month,
                                            defaults={'limit': item.limit})
        elif action == 'account':
            if accounts.exclude(pk=item.pk).filter(name__iexact=item.name).exists():
                form.add_error('name', 'That account already exists.')
            else:
                item.opening = item.opening or 0
                try:
                    if item.pk:
                        validate_credit_change(user, ('opening', item.pk), (item, item.opened, item.opening))
                    item.save()
                except forms.ValidationError as error:
                    form.add_error('opening', error)
        else:
            if MonthlyRule.objects.filter(user=user, account=item.account, category=item.category,
                                          amount=item.amount, description__iexact=item.description).exists():
                form.add_error('description', 'This monthly schedule already exists.')
            else:
                item.next_due = item.start
                item.save()
        if not form.errors:
            messages.success(request, 'Plan saved.')
            return plan_page(tab)

    def totals(qs, field):
        return dict(qs.values(field).annotate(total=Sum('amount')).values_list(field, 'total'))

    rows = activity(user)
    balances = [(name, amount) for name, kind, amount in locations(user, rows)]
    expenses = Expense.objects.filter(user=user)
    spending = totals(expenses.filter(date_incurred__range=(month, today)), 'expense_type')
    budgets = Budget.objects.filter(user=user, month=month)
    for budget in budgets:
        budget.spent = spending.get(budget.category, 0)
        budget.remaining = budget.limit - budget.spent
    return render(request, 'finance/planning.html', {
        'tabs': [('account', 'Accounts'), ('budget', 'Budgets'), ('rule', 'Schedules'), ('check', 'Reconcile')],
        'tab': tab, 'checks': BalanceCheck.objects.filter(account__user=user).select_related('account').order_by('-checked_at')[:10],
        **forms_by_name, 'title': 'Planning', 'month': month, 'balances': balances, 'accounts': accounts, 'editing': editing, 'cash': summary(rows),
        'budgets': budgets, 'rules': MonthlyRule.objects.filter(user=user).select_related('account'),
    })


@login_required
@require_POST
def stop_rule(request, pk):
    get_object_or_404(MonthlyRule, user=request.user, pk=pk).delete()
    messages.success(request, 'Schedule stopped. Posted transactions are unchanged.')
    return plan_page('rule')


@login_required
@require_POST
@transaction.atomic
def toggle_rule(request, pk):
    lock_cash(request.user)
    rule = get_object_or_404(MonthlyRule, user=request.user, pk=pk)
    rule.automatic = request.POST.get('mode') == 'automatic'
    rule.save(update_fields=['automatic'])
    return plan_page('rule')
