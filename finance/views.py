import csv
from collections import Counter

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models.deletion import ProtectedError
from django.core.exceptions import ValidationError
from .cash import allocations, TransferForm, check_funds, locations, lock_cash, validate_credit_change
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .forms import ExpenseForm, GoalForm, IncomeForm, MovementForm
from .models import Account, Expense, Income, SavingsGoal, SavingsMovement, Position, Repayment
from .wealth import snapshot
from .portfolio import upcoming
from .insights import review_month
from .reports import statement
from .services import activity, monthly, move_money, summary


def period(request, default='6'):
    choice = request.GET.get('months', default)
    return int(choice) if choice in ('1', '3', '6', '12') else int(default)


@login_required
def dashboard(request):
    rows = activity(request.user)
    count = period(request)
    totals = summary(rows)
    today = timezone.localdate()
    review = review_month(request.user, statement(rows, today.replace(day=1), today))
    return render(request, 'finance/dashboard.html', {
        **totals, **snapshot(request.user, totals, rows),
        'rows': rows[:5], 'months': monthly(rows, count), 'count': count,
        'goals': SavingsGoal.objects.filter(user=request.user)[:3],
        'flags': len(review['flagged']), 'title': 'Overview', 'today': timezone.localdate(), 'upcoming': upcoming(request.user, timezone.localdate()),
    })


@transaction.atomic
def entries(request, kind, form_class, pk):
    if request.method == 'POST':
        lock_cash(request.user)
    model = form_class.Meta.model
    records = model.objects.filter(user=request.user)
    instance = get_object_or_404(records, pk=pk) if pk else None
    if isinstance(instance, Expense) and instance.policy_id:
        messages.info(request, 'Premium history is shown with the policy.')
        return redirect('finance:insurance')
    form = form_class(request.POST if request.method == 'POST' else None, instance=instance, user=request.user)
    if form.is_valid():
        item = form.save(commit=False)
        item.user = request.user
        if kind == 'expense' and form.has_changed():
            item.review = ''
        item.save()
        messages.success(request, f'{kind.title()} saved.')
        return redirect('finance:' + kind)
    count = period(request, '1')
    start = monthly([], count)[0]['day']
    totals = Counter()
    for item in records.filter(**{form_class.date_field + '__gte': start}):
        totals[getattr(item, f'get_{kind}_type_display')()] += item.amount
    peak = max(totals.values(), default=0) or 1
    rows = [row for row in activity(request.user) if row.kind == kind]
    return render(request, 'finance/entries.html', {
        'form': form, 'editing': pk, 'kind': kind, 'title': kind.title(),
        'total': abs(sum(r.amount for r in rows)), 'count': count,
        'groups': [(name, amount, round(amount * 100 / peak)) for name, amount in totals.most_common()],
        'rows': Paginator(rows, 12).get_page(request.GET.get('page')),
    })


@login_required
def income(request, id=None):
    return entries(request, 'income', IncomeForm, id)


@login_required
def expense(request, edit_id=None):
    return entries(request, 'expense', ExpenseForm, edit_id)


@login_required
@transaction.atomic
def savings(request, edit_id=None):
    goals = SavingsGoal.objects.filter(user=request.user)
    goal = get_object_or_404(goals.select_for_update(), pk=edit_id) if edit_id else None
    form = GoalForm(request.POST if request.method == 'POST' else None, instance=goal, user=request.user)
    if form.is_valid():
        saved = form.save(commit=False)
        saved.user = request.user
        if not edit_id:
            saved.existing_savings = saved.current_amount = form.cleaned_data.get('opening') or 0
        saved.save()
        messages.success(request, 'Goal saved.')
        return redirect('finance:savings')
    return render(request, 'finance/savings.html', {
        'goals': goals, 'form': form, 'movement': MovementForm(user=request.user), 'editing': edit_id, 'title': 'Savings',
        'total': sum(g.current_amount for g in goals),
    })


@login_required
@require_POST
@transaction.atomic
def movement(request, pk):
    lock_cash(request.user)
    goal = get_object_or_404(SavingsGoal, user=request.user, pk=pk)
    form = MovementForm(request.POST, user=request.user)
    if form.is_valid():
        data = form.cleaned_data
        try:
            deposit = data['action'] == 'deposit'
            funding = data['funding'] if deposit else None
            if deposit:
                if not funding:
                    choices = form.fields['funding'].queryset
                    if choices.count() == 1:
                        funding = choices.first()
                check_funds(request.user, data['amount'], data['account'], funding,
                            timezone.localdate(), current_only=True)
            move_money(goal, data['amount'] if deposit else -data['amount'], data['account'], funding)
            messages.success(request, 'Savings updated.')
        except ValidationError as error:
            messages.error(request, error.messages[0])
        except ValueError as error:
            messages.error(request, str(error))
    else:
        messages.error(request, form.errors.as_text())
    return redirect('finance:savings')


@login_required
@require_POST
@transaction.atomic
def remove(request, pk, model, page):
    lock_cash(request.user)
    item = get_object_or_404(model, pk=pk, user=request.user)
    if model == Expense and item.policy_id:
        messages.error(request, 'Paid premiums are linked to the policy history.')
        return redirect('finance:insurance')
    if model == SavingsGoal and (item.current_amount or item.movements.exists()):
        messages.error(request, 'Goals with balances or payment history cannot be deleted.')
        return redirect('finance:savings')
    try:
        if model == Income:
            validate_credit_change(request.user, ('income', pk))
        item.delete()
    except ValidationError as error:
        messages.error(request, error.messages[0])
        return redirect('finance:' + page)
    except ProtectedError:
        messages.error(request, 'This income funds other transactions and cannot be deleted.')
        return redirect('finance:' + page)
    messages.success(request, 'Record deleted.')
    return redirect('finance:' + page)


@login_required
@transaction.atomic
def transactions(request):
    if request.method == 'POST':
        lock_cash(request.user)
    transfer = TransferForm(request.POST if request.method == 'POST' else None, user=request.user)
    if transfer.is_valid():
        transfer.instance.user = request.user
        transfer.save()
        messages.success(request, 'Transfer recorded.')
        return redirect('finance:transactions')
    rows = activity(request.user)
    query = request.GET.get('q', '').strip()
    filtered = [r for r in rows if query.casefold() in f'{r.kind} {r.location} {r.label} {r.note or ""} {r.day}'.casefold()]
    return render(request, 'finance/transactions.html', {
        **summary(rows), 'title': 'Money flow', 'locations': locations(request.user, rows),
        'transfer': transfer, 'query': query, 'accounts': request.user.account_set.all(),
        'allocations': allocations(rows),
        'unassigned': [r for r in rows if r.account_id is None and r.amount],
        'rows': Paginator(filtered, 20).get_page(request.GET.get('page')),
    })


def safe_cell(value):
    if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@')):
        return "'" + value
    return value


@login_required
def download(request, page):
    user = request.user
    if page == 'income':
        columns = ['Type', 'Amount', 'Date', 'Description']
        rows = ((i.get_income_type_display(), i.amount, i.date_received, i.description)
                for i in Income.objects.filter(user=user))
    elif page == 'expenses':
        columns = ['Category', 'Amount', 'Date', 'Source', 'Description']
        rows = ((e.get_expense_type_display(), e.amount, e.date_incurred, e.get_source_display(), e.description)
                for e in Expense.objects.filter(user=user))
    elif page == 'savings':
        columns = ['Goal Name', 'Target Amount', 'Saved Amount', 'Start Date', 'Target Date']
        rows = ((g.goal_name, g.target_amount, g.current_amount, timezone.localdate(g.created_at), g.target_date)
                for g in SavingsGoal.objects.filter(user=user))
    else:
        columns = ['Date', 'Type', 'Category', 'Description', 'Available balance change', 'Location', 'Income ID']
        rows = ((r.day, r.kind, r.label, r.note, r.amount, r.location, r.funding_id) for r in activity(user))
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="{page}.csv"'
    writer = csv.writer(response)
    writer.writerow(columns)
    writer.writerows([safe_cell(cell) for cell in row] for row in rows)
    return response


@login_required
@require_POST
@transaction.atomic
def assign(request):
    lock_cash(request.user)
    account_id = request.POST.get('account', '')
    if not account_id.isdecimal():
        return redirect('finance:transactions')
    account = get_object_or_404(Account, user=request.user, pk=account_id)
    try:
        key = int(request.POST.get('entry', 0))
    except ValueError:
        key = 0
    kind = request.POST.get('kind')
    models = {
        'income': (Income, 'user', 'account'),
        'expense': (Expense, 'user', 'account'),
        'savings': (SavingsMovement, 'goal__user', 'account') if key > 0
                   else (SavingsGoal, 'user', 'opening_account'),
        'wealth': (Position, 'user', 'account') if key > 0
                  else (Repayment, 'position__user', 'account'),
    }
    if kind not in models or not key:
        return redirect('finance:transactions')
    model, owner, field = models[kind]
    record = get_object_or_404(model, pk=abs(key), **{owner: request.user, field: None})
    setattr(record, field, account)
    fields = [field]
    if model == Expense:
        record.source = account.kind
        fields.append('source')
    record.save(update_fields=fields)
    messages.success(request, 'Cash location updated. Your total is unchanged.')
    return redirect('finance:transactions')
