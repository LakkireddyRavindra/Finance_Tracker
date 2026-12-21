import csv
from collections import Counter

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .forms import ExpenseForm, GoalForm, IncomeForm, MovementForm
from .models import Expense, Income, SavingsGoal
from .wealth import snapshot
from .services import activity, monthly, move_money, summary


def period(request, default='6'):
    choice = request.GET.get('months', default)
    return int(choice) if choice in ('1', '3', '6', '12') else int(default)


@login_required
def dashboard(request):
    rows = activity(request.user)
    count = period(request)
    totals = summary(rows)
    return render(request, 'finance/dashboard.html', {
        **totals, 'net_worth': snapshot(request.user, totals)['net_worth'], 'rows': rows[:5], 'months': monthly(rows, count), 'count': count,
        'goals': SavingsGoal.objects.filter(user=request.user)[:3],
        'title': 'Overview', 'today': timezone.localdate(),
    })


def entries(request, kind, form_class, pk):
    model = form_class.Meta.model
    records = model.objects.filter(user=request.user)
    instance = get_object_or_404(records, pk=pk) if pk else None
    form = form_class(request.POST if request.method == 'POST' else None, instance=instance, user=request.user)
    if form.is_valid():
        item = form.save(commit=False)
        item.user = request.user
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
            saved.current_amount = form.cleaned_data.get('opening') or 0
        saved.save()
        messages.success(request, 'Goal saved.')
        return redirect('finance:savings')
    return render(request, 'finance/savings.html', {
        'goals': goals, 'form': form, 'editing': edit_id, 'title': 'Savings',
        'total': sum(g.current_amount for g in goals),
    })


@login_required
@require_POST
def movement(request, pk):
    goal = get_object_or_404(SavingsGoal, user=request.user, pk=pk)
    form = MovementForm(request.POST)
    if form.is_valid():
        data = form.cleaned_data
        try:
            move_money(goal, data['amount'] if data['action'] == 'deposit' else -data['amount'])
            messages.success(request, 'Savings updated.')
        except ValueError as error:
            messages.error(request, str(error))
    else:
        messages.error(request, 'Enter a positive amount with up to two decimal places.')
    return redirect('finance:savings')


@login_required
@require_POST
def remove(request, pk, model, page):
    get_object_or_404(model, pk=pk, user=request.user).delete()
    messages.success(request, 'Record deleted.')
    return redirect('finance:' + page)


@login_required
def transactions(request):
    rows = activity(request.user)
    query = request.GET.get('q', '').strip()
    filtered = [r for r in rows if query.casefold() in f'{r.kind} {r.label} {r.note or ""} {r.day}'.casefold()]
    return render(request, 'finance/transactions.html', {
        **summary(rows), 'title': 'Transactions', 'query': query,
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
        columns = ['Date', 'Type', 'Category', 'Description', 'Available balance change']
        rows = ((r.day, r.kind, r.label, r.note, r.amount) for r in activity(user))
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="{page}.csv"'
    writer = csv.writer(response)
    writer.writerow(columns)
    writer.writerows([safe_cell(cell) for cell in row] for row in rows)
    return response
