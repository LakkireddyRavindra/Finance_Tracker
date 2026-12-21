from decimal import Decimal

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import Position, Repayment
from .services import activity, summary


class PositionForm(forms.ModelForm):
    principal = forms.DecimalField(label='Cost or original principal', max_digits=12,
                                   decimal_places=2, min_value=Decimal('0.01'))
    value = forms.DecimalField(label='Current value (investments only)', required=False,
                              min_value=0, max_digits=12, decimal_places=2)

    class Meta:
        model = Position
        fields = ['kind', 'name', 'principal', 'value', 'opened', 'due', 'tracked']
        labels = {'name': 'Holding or counterparty', 'due': 'Due date (optional)',
                  'tracked': 'Apply original amount to available cash'}
        widgets = {k: forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date'}) for k in ('opened', 'due')}

    def clean(self):
        data = super().clean()
        opened = data.get('opened')
        if opened and opened > timezone.localdate():
            self.add_error('opened', 'Choose today or earlier.')
        if data.get('kind') == 'holding':
            if data.get('value') is None:
                self.add_error('value', 'Enter the current investment value.')
            if data.get('due'):
                self.add_error('due', 'Leave this blank for investments.')
        else:
            if data.get('value') is not None:
                self.add_error('value', 'Use principal for debts and leave this blank.')
            if opened and data.get('due') and data['due'] < opened:
                self.add_error('due', 'Due date must follow the opening date.')
        if self.instance.pk:
            payments = list(self.instance.payments.all())
            if payments and (data.get('kind') != self.instance.kind or
                             data.get('principal', 0) < sum(p.amount for p in payments) or
                             (opened and opened > min(p.day for p in payments))):
                raise forms.ValidationError('This change conflicts with recorded repayments.')
        return data


class PaymentForm(forms.ModelForm):
    amount = forms.DecimalField(min_value=Decimal('0.01'), max_digits=12, decimal_places=2)

    class Meta:
        model = Repayment
        fields = ['amount', 'day', 'tracked']


def snapshot(user, totals):
    items = list(Position.objects.filter(user=user).prefetch_related('payments').order_by('due', 'name'))
    invested = sum(p.value for p in items if p.kind == 'holding')
    owed = sum(p.outstanding for p in items if p.kind == 'borrowed')
    lent = sum(p.outstanding for p in items if p.kind == 'lent')
    cash = totals['balance'] + totals['savings']
    return dict(positions=items, invested=invested, owed=owed, lent=lent, cash=cash,
                net_worth=cash + invested + lent - owed)


@login_required
@transaction.atomic
def wealth(request, pk=None):
    item = get_object_or_404(Position.objects.select_for_update(), user=request.user, pk=pk) if pk else None
    form = PositionForm(request.POST if request.method == 'POST' else None, instance=item)
    if form.is_valid():
        form.instance.user = request.user
        form.save()
        messages.success(request, 'Record saved.')
        return redirect('finance:wealth')
    totals = summary(activity(request.user))
    return render(request, 'finance/wealth.html', {
        **snapshot(request.user, totals), 'title': 'Wealth', 'today': timezone.localdate(),
        'form': form, 'editing': pk,
    })


@login_required
@require_POST
@transaction.atomic
def repay(request, pk):
    item = get_object_or_404(Position.objects.select_for_update(), user=request.user, pk=pk,
                             kind__in=['borrowed', 'lent'])
    form = PaymentForm(request.POST)
    if (form.is_valid() and form.instance.amount <= item.outstanding
            and item.opened <= form.instance.day <= timezone.localdate()):
        form.instance.position = item
        form.save()
        messages.success(request, 'Principal repayment recorded.')
    else:
        messages.error(request, 'Check the outstanding amount and the payment date.')
    return redirect('finance:wealth')


@login_required
@require_POST
def remove(request, pk):
    get_object_or_404(Position, user=request.user, pk=pk).delete()
    messages.success(request, 'Record and related cash changes removed.')
    return redirect('finance:wealth')
