from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.db import transaction
from django.db.models import F
from django.db.models.functions import Round
from django.utils import timezone

from .models import Income, Expense, SavingsGoal, SavingsMovement, Position


@transaction.atomic
def move_money(goal, amount):
    # Conditional update prevents concurrent requests from exceeding either limit.
    goals = SavingsGoal.objects.filter(pk=goal.pk, user_id=goal.user_id)
    if amount > 0:
        goals = goals.filter(current_amount__lte=Round(F('target_amount') - amount, 2))
    else:
        goals = goals.filter(current_amount__gte=-amount)
    if not amount or not goals.update(current_amount=Round(F('current_amount') + amount, 2)):
        raise ValueError('Check the amount. Savings must stay between zero and your target.')
    SavingsMovement.objects.create(goal=goal, amount=amount)


@dataclass
class Entry:
    day: date
    kind: str
    label: str
    amount: Decimal
    note: str = ''
    pk: int = 0


def activity(user):
    rows = [Entry(i.date_received, 'income', i.get_income_type_display(), i.amount,
                  i.description, i.pk) for i in Income.objects.filter(user=user)]
    rows.extend(Entry(e.date_incurred, 'expense', e.get_expense_type_display(), -e.amount,
                      e.description or e.get_source_display(), e.pk)
                for e in Expense.objects.filter(user=user))
    for goal in SavingsGoal.objects.filter(user=user).prefetch_related('movements'):
        opening = goal.current_amount
        for change in goal.movements.all():
            opening -= change.amount
            rows.append(Entry(timezone.localdate(change.created_at), 'savings', goal.goal_name,
                              -change.amount, 'Deposit' if change.amount > 0 else 'Withdrawal', change.pk))
        if opening:
            rows.append(Entry(timezone.localdate(goal.created_at), 'savings', goal.goal_name,
                              -opening, 'Opening balance', goal.pk))
    for item in Position.objects.filter(user=user).prefetch_related('payments'):
        sign = 1 if item.kind == 'borrowed' else -1
        if item.tracked:
            rows.append(Entry(item.opened, 'wealth', item.name, sign * item.principal,
                              item.get_kind_display(), item.pk))
        for payment in item.payments.all():
            if payment.tracked:
                rows.append(Entry(payment.day, 'wealth', item.name, -sign * payment.amount,
                                  'Principal repayment', payment.pk))
    return sorted(rows, key=lambda row: (row.day, row.pk), reverse=True)


def summary(rows):
    totals = dict.fromkeys(('income', 'expense', 'savings', 'wealth'), Decimal(0))
    for row in rows:
        totals[row.kind] += row.amount
    return dict(balance=sum(totals.values()), income=totals['income'],
                wealth=totals['wealth'], expense=-totals['expense'], savings=-totals['savings'])


def monthly(rows, count=6):
    today = timezone.localdate()
    end = today.year * 12 + today.month - 1
    months = {n: dict(day=date(n // 12, n % 12 + 1, 1), income=0, expense=0)
              for n in range(end - count + 1, end + 1)}
    for row in rows:
        key = row.day.year * 12 + row.day.month - 1
        if key in months and row.kind in ('income', 'expense'):
            months[key][row.kind] += abs(row.amount)
    peak = max(max(m['income'], m['expense']) for m in months.values()) or 1
    for m in months.values():
        for kind in ('income', 'expense'):
            m[kind + '_height'] = round(m[kind] * 100 / peak, 2)
    return list(months.values())
