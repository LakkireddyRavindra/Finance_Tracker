from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.db import transaction
from django.db.models import F
from django.db.models.functions import Round
from django.utils import timezone

from .models import Income, Expense, SavingsGoal, SavingsMovement, Position, Account, Transfer


@transaction.atomic
def move_money(goal, amount, account=None, funding=None):
    # Conditional update prevents concurrent requests from exceeding either limit.
    goals = SavingsGoal.objects.filter(pk=goal.pk, user_id=goal.user_id)
    if amount > 0:
        goals = goals.filter(current_amount__lte=Round(F('target_amount') - amount, 2))
    else:
        goals = goals.filter(current_amount__gte=-amount)
    if not amount or not goals.update(current_amount=Round(F('current_amount') + amount, 2)):
        raise ValueError('Check the amount. Savings must stay between zero and your target.')
    SavingsMovement.objects.create(goal=goal, amount=amount, account=account, funding=funding)


@dataclass
class Entry:
    day: date
    kind: str
    label: str
    amount: Decimal
    note: str = ''
    pk: int = 0
    account_id: int = None
    funding_id: int = None
    location: str = ''
    reserve: Decimal = Decimal(0)


def activity(user):
    rows = [Entry(i.date_received, 'income', i.get_income_type_display(), i.amount,
                  i.description, i.pk, i.account_id) for i in Income.objects.filter(user=user)]
    rows.extend(Entry(e.date_incurred, 'expense', e.get_expense_type_display(), -e.amount,
                      e.description or e.get_source_display(), e.pk, e.account_id, e.funding_id)
                for e in Expense.objects.filter(user=user))
    for goal in SavingsGoal.objects.filter(user=user).prefetch_related('movements'):
        opening = goal.current_amount
        for change in goal.movements.all():
            opening -= change.amount
            rows.append(Entry(timezone.localdate(change.created_at), 'savings', goal.goal_name,
                              -change.amount, 'Deposit' if change.amount > 0 else 'Withdrawal', change.pk,
                              change.account_id, change.funding_id))
        if goal.existing_savings:
            opening -= goal.existing_savings
            rows.append(Entry(timezone.localdate(goal.created_at), 'reserve', goal.goal_name,
                              Decimal(0), f'Existing savings INR {goal.existing_savings:.2f}', goal.pk, reserve=goal.existing_savings))
        if opening:
            rows.append(Entry(timezone.localdate(goal.created_at), 'savings', goal.goal_name,
                              -opening, 'Opening balance', -goal.pk, goal.opening_account_id))
    for item in Position.objects.filter(user=user).prefetch_related('payments', 'contributions'):
        sign = 1 if item.kind == 'borrowed' else -1
        if item.tracked:
            rows.append(Entry(item.opened, 'wealth', item.name, sign * item.principal,
                              item.get_kind_display(), item.pk, item.account_id, item.funding_id))
        for contribution in item.contributions.all():
            rows.append(Entry(contribution.day, 'contribution', item.name, -contribution.amount,
                              'Investment contribution', contribution.pk, contribution.account_id,
                              contribution.funding_id))
        for payment in item.payments.all():
            if payment.tracked:
                rows.append(Entry(payment.day, 'wealth', item.name, -sign * payment.amount,
                                  'Principal repayment', -payment.pk, payment.account_id, payment.funding_id))
    accounts = {a.pk: a for a in Account.objects.filter(user=user)}
    for account in accounts.values():
        if account.opening:
            rows.append(Entry(account.opened, 'opening', account.name, account.opening,
                              'Opening cash', account.pk, account.pk))
    for transfer in Transfer.objects.filter(user=user):
        source, dest = accounts[transfer.source_id], accounts[transfer.destination_id]
        rows.extend([
            Entry(transfer.day, 'transfer', 'To ' + dest.name, -transfer.amount,
                  'Transfer out', transfer.pk, source.pk),
            Entry(transfer.day, 'transfer', 'From ' + source.name, transfer.amount,
                  'Transfer in', transfer.pk, dest.pk),
        ])
    for row in rows:
        row.location = accounts[row.account_id].name if row.account_id in accounts else 'Unassigned'
        if row.kind == 'reserve':
            row.location = 'Savings goal'
    return sorted(rows, key=lambda row: (row.day, row.pk), reverse=True)


def summary(rows):
    totals = dict.fromkeys(('income', 'expense', 'savings', 'wealth', 'opening', 'transfer', 'reserve'), Decimal(0))
    for row in rows:
        totals['wealth' if row.kind == 'contribution' else row.kind] += row.amount
        totals['reserve'] += row.reserve
    reserve = totals.pop('reserve')
    return dict(balance=sum(totals.values()), opening_cash=totals['opening'], reserves=reserve, income=totals['income'],
                wealth=totals['wealth'], expense=-totals['expense'], savings=reserve - totals['savings'])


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
