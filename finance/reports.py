from calendar import monthrange
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.http import HttpResponseBadRequest
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache

from .insights import review_month
from .services import activity, summary


def statement(rows, start, today):
    last = start.replace(day=monthrange(start.year, start.month)[1])
    end = min(today, last)
    prior_last = start - timedelta(days=1)
    prior_start = prior_last.replace(day=1)
    prior_end = prior_last if end == last else prior_last.replace(day=min(end.day, prior_last.day))
    selected = [r for r in rows if start <= r.day <= end]
    prior = summary(r for r in rows if prior_start <= r.day <= prior_end)
    current = summary(selected)
    opening = sum((r.amount for r in rows if r.day < start), Decimal(0))
    closing = opening + current['balance']
    categories = Counter()
    for row in selected:
        if row.kind == 'expense':
            categories[row.label] -= row.amount
    groups = [(name, amount, round(amount * 100 / current['expense'], 1))
              for name, amount in categories.most_common()] if current['expense'] else []
    comparison = []
    for totals in (current, prior):
        totals['savings'] -= totals['reserves']
    for key, label in [('opening_cash', 'Opening balances added'), ('income', 'Income'), ('expense', 'Expenses'), ('savings', 'Net savings deposits'),
                       ('wealth', 'Investment and loan cash flow'), ('balance', 'Available cash change')]:
        comparison.append((label, current[key], prior[key], current[key] - prior[key]))
    return dict(start=start, end=end, prior_start=prior_start, prior_end=prior_end,
                selected=selected, opening=opening, closing=closing, groups=groups,
                comparison=comparison, **current)


@never_cache
@login_required
def reports(request):
    today = timezone.localdate()
    month = request.GET.get('month', today.strftime('%Y-%m'))
    try:
        start = date.fromisoformat(month + '-01')
        if start.year < 2 or month != start.isoformat()[:7] or start > today:
            raise ValueError
    except ValueError:
        return HttpResponseBadRequest('Choose a current or past month in YYYY-MM format.')
    data = statement(activity(request.user), start, today)
    fmt = request.GET.get('format')
    if fmt in ('pdf', 'xlsx'):
        from .exports import download_report
        return download_report(data, fmt)
    data.update(review_month(request.user, data))
    return render(request, 'finance/reports.html', dict(title='Reports', today=today, month=month, **data))
