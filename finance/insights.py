from collections import Counter

from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views.decorators.http import require_POST

from .models import Budget, Expense


def review_month(user, statement):
    start = statement['start']
    expenses = list(Expense.objects.filter(user=user, date_incurred__range=(start, statement['end']))
                    .select_related('account').order_by('date_incurred', 'pk'))
    prior = Counter()
    for category, amount in Expense.objects.filter(
            user=user, date_incurred__range=(statement['prior_start'], statement['prior_end'])
    ).values_list('expense_type', 'amount'):
        prior[category] += amount

    limits = dict(Budget.objects.filter(user=user, month=start).values_list('category', 'limit'))
    totals, small = Counter(), Counter()
    for item in expenses:
        totals[item.expense_type] += item.amount
        if item.amount <= 200:
            small[item.expense_type] += 1

    seen, flagged, reviewed = set(), [], []
    for item in expenses:
        key = item.expense_type
        note = ' '.join((item.description or '').casefold().split())
        signature = (item.date_incurred, item.account_id, item.source, key, item.amount, note)
        reasons = []
        if signature in seen:
            reasons.append('Possible duplicate on the same day')
        seen.add(signature)
        if item.amount <= 200 and small[key] >= 5:
            reasons.append(f'{small[key]} payments of ₹200 or less in this category')
        if key in limits and totals[key] > limits[key]:
            reasons.append('Category over budget')
        if prior[key] and totals[key] - prior[key] >= max(500, prior[key] / 4):
            reasons.append('Category up at least 25% and ₹500 from the prior period')
        if any(word in note for word in ('late fee', 'late payment', 'penalty', 'bank charge', 'overdraft fee')):
            reasons.append('Possible fee or penalty')
        if item.review:
            reviewed.append(item)
        elif reasons:
            flagged.append((item, reasons))
    return {'flagged': flagged, 'reviewed': reviewed,
            'avoidable': sum(e.amount for e in reviewed if e.review == 'avoidable')}


@login_required
@require_POST
def classify(request, pk):
    expense = get_object_or_404(Expense, user=request.user, pk=pk)
    value = request.POST.get('review')
    if value in ('necessary', 'avoidable', 'reviewed', ''):
        expense.review = value
        expense.save(update_fields=['review'])
    return redirect(reverse('finance:reports') + expense.date_incurred.strftime('?month=%Y-%m&review=1#review'))
