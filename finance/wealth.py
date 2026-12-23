from decimal import Decimal

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .portfolio import PostingForm, advance
from .models import Position, Repayment, Policy
from .services import activity, summary
from .cash import cash_fields, check_funds, lock_cash, locations, validate_credit_change


class CashForm(forms.ModelForm):
    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        cash_fields(self, user, ('wealth', self.instance.pk))

    def clean(self):
        data = super().clean()
        if not data.get('tracked'):
            data['account'] = data['funding'] = None
            return data
        if self.user.account_set.exists() and not data.get('account'):
            self.add_error('account', 'Select the account affected by this payment.')
        if self.errors:
            return data
        if isinstance(self.instance, Repayment):
            outgoing = self.instance.position.kind == 'borrowed'
            amount, day = data['amount'], data['day']
        else:
            outgoing = data['kind'] != 'borrowed'
            amount, day = data['principal'], data['opened']
        if outgoing:
            check_funds(self.user, amount, data['account'], data['funding'], day,
                        ('wealth', self.instance.pk))
        else:
            data['funding'] = None
        return data


class PositionForm(CashForm):
    principal = forms.DecimalField(label='Amount (₹)', max_digits=12, decimal_places=2,
                                   min_value=Decimal('0.01'))
    value = forms.DecimalField(label='Current value (₹)', required=False,
                              min_value=0, max_digits=12, decimal_places=2)

    class Meta:
        model = Position
        fields = ['kind', 'category', 'name', 'principal', 'value', 'ownership', 'weight',
                  'opened', 'due', 'installment', 'next_date', 'linked_asset', 'tracked', 'account', 'funding']
        labels = {'name': 'Name', 'due': 'Due date', 'opened': 'Start date',
                  'ownership': 'Your share (%)', 'weight': 'Gold weight (g)',
                  'installment': 'Monthly amount (₹)', 'next_date': 'Next payment',
                  'tracked': 'Update my cash balance'}
        widgets = {k: forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date'})
                   for k in ('opened', 'due', 'next_date')}

    def __init__(self, *args, section, **kwargs):
        super().__init__(*args, **kwargs)
        fields = self.fields
        self.section = section
        if section in ('asset', 'holding'):
            fields['kind'].initial = section
            fields['kind'].disabled = True
            fields['kind'].widget = forms.HiddenInput()
            fields['category'].choices = [('', 'Choose type')] + (
                Position.ASSETS if section == 'asset' else Position.INVESTMENTS)
            fields['category'].label = 'Asset type' if section == 'asset' else 'Investment type'
            fields['category'].required = section == 'asset' or self.data.get('kind') != 'holding'
            fields.pop('linked_asset')
            fields['principal'].label = 'Your purchase cost (₹)' if section == 'asset' else 'Initial investment (₹)'
            fields['due'].label = 'Maturity date'
            if section == 'asset':
                fields['value'].label = 'Full asset value (₹)'
                for key in ['installment', 'next_date', 'due']:
                    fields.pop(key)
            else:
                fields.pop('ownership')
                fields.pop('weight')
        else:
            for key in ['ownership', 'weight', 'value', 'category']:
                fields.pop(key)
            fields['kind'].choices = Position.KINDS[2:]
            fields['name'].label = 'Lender or borrower'
            fields['linked_asset'].queryset = Position.objects.filter(user=self.user, kind='asset')
            fields['installment'].label = 'Monthly EMI (₹)'
        fields['opened'].widget.attrs['max'] = timezone.localdate().isoformat()

    def clean_name(self):
        name = ' '.join(self.cleaned_data['name'].split())
        if self.section == 'holding':
            others = Position.objects.filter(user=self.user, kind='holding').exclude(pk=self.instance.pk)
            if any(' '.join(n.split()).casefold() == name.casefold()
                   for n in others.values_list('name', flat=True)):
                raise forms.ValidationError('You already track this investment. Use Add contribution on the existing holding.')
        return name

    def clean(self):
        data = super().clean()
        opened = data.get('opened')
        if opened and opened > timezone.localdate():
            self.add_error('opened', 'Choose today or earlier.')
        if self.section in ('asset', 'holding'):
            if data.get('value') is None:
                self.add_error('value', 'Enter the current value.')
            if self.section == 'holding':
                data['category'] = data.get('category') or 'other'
                if self.instance.pk and opened and self.instance.contributions.filter(day__lt=opened).exists():
                    self.add_error('opened', 'A contribution predates this start date.')
            else:
                if not 0 < data.get('ownership', 0) <= 100:
                    self.add_error('ownership', 'Choose a share above zero and up to 100%.')
                if data.get('category') != 'gold':
                    data['weight'] = None
                elif data.get('weight') is not None and data['weight'] <= 0:
                    self.add_error('weight', 'Enter a positive weight.')
        elif data.get('kind') != 'borrowed':
            data['linked_asset'] = None
        if opened and data.get('due') and data['due'] < opened:
            self.add_error('due', 'Choose a date on or after the start.')
        if data.get('installment') is not None and data['installment'] <= 0:
            self.add_error('installment', 'Enter a positive amount.')
        if bool(data.get('installment')) != bool(data.get('next_date')):
            raise forms.ValidationError('For monthly payments enter both amount and next date.')
        if opened and data.get('next_date') and data['next_date'] < opened:
            self.add_error('next_date', 'Choose a date on or after the start.')
        if self.instance.pk and not self.errors:
            if self.instance.kind == 'borrowed' and self.instance.tracked:
                replacement = None
                if data.get('tracked') and data.get('kind') == 'borrowed':
                    replacement = (data['account'], opened, data['principal'])
                validate_credit_change(self.user, ('wealth', self.instance.pk), replacement)
            payments = list(self.instance.payments.all())
            if payments and (data.get('kind') != self.instance.kind or
                             data.get('principal', 0) < sum(p.amount for p in payments) or
                             (opened and opened > min(p.day for p in payments))):
                raise forms.ValidationError('This change conflicts with recorded repayments.')
        return data


class PaymentForm(CashForm):
    amount = forms.DecimalField(min_value=Decimal('0.01'), max_digits=12, decimal_places=2)

    class Meta:
        model = Repayment
        fields = ['amount', 'day', 'tracked', 'account', 'funding']


def snapshot(user, totals, rows):
    items = list(Position.objects.filter(user=user).prefetch_related('payments', 'contributions').select_related('linked_asset').order_by('due', 'name'))
    holdings = [p for p in items if p.kind == 'holding']
    invested = sum(p.value for p in holdings)
    initial = sum(p.principal for p in holdings)
    contributed = sum(p.invested_cost for p in holdings)
    balances = locations(user, rows)
    breakdown = {}
    for _, category, amount in balances:
        breakdown[category] = breakdown.get(category, 0) + amount
    in_hand = breakdown.pop('Cash', 0)
    bank = breakdown.pop('Bank Account', 0)
    wallets = breakdown.pop('Digital Wallet', 0)
    physical = sum(p.owned_value for p in items if p.kind == 'asset')
    policies = Policy.objects.filter(user=user, kind__in=['life', 'linked'])
    policy_value = sum(p.cash_value for p in policies)
    owed = sum(p.outstanding for p in items if p.kind == 'borrowed')
    lent = sum(p.outstanding for p in items if p.kind == 'lent')
    cash = totals['balance'] + totals['savings']
    assets = cash + invested + physical + policy_value + lent
    return dict(positions=items, invested=invested, owed=owed, lent=lent, cash=cash,
                balance=totals['balance'], savings=totals['savings'], locations=balances,
                in_hand=in_hand, bank=bank, wallets=wallets, other_locations=breakdown.items(),
                initial_investment=initial, contributions=contributed, additions=contributed - initial,
                market_change=invested - contributed, total_assets=assets,
                physical=physical, policy_value=policy_value,
                net_worth=assets - owed)


@login_required
@transaction.atomic
def wealth(request, pk=None, section=None):
    if request.method == 'POST':
        lock_cash(request.user)
    item = get_object_or_404(Position.objects.select_for_update(), user=request.user, pk=pk) if pk else None
    if item:
        section = item.kind if item.kind in ('holding', 'asset') else 'debt'
    elif not section:
        section = 'holding' if request.POST.get('kind') == 'holding' else 'debt'
    form = PositionForm(request.POST if request.method == 'POST' else None, instance=item,
                        user=request.user, section=section)
    if form.is_valid():
        form.instance.user = request.user
        form.save()
        messages.success(request, 'Record saved.')
        return redirect({'asset': 'finance:assets', 'holding': 'finance:investments'}.get(section, 'finance:wealth'))
    rows = activity(request.user)
    context = snapshot(request.user, summary(rows), rows)
    kinds = ['borrowed', 'lent'] if section == 'debt' else [section]
    context['positions'] = [p for p in context['positions'] if p.kind in kinds]
    return render(request, 'finance/wealth.html', {
        **context, 'section': section, 'title': {'holding': 'Investments', 'asset': 'Assets', 'debt': 'Wealth'}[section], 'today': timezone.localdate(),
        'form': form, 'editing': pk, 'payment_form': PaymentForm(user=request.user, auto_id=False),
        'posting': PostingForm(user=request.user, auto_id=False),
    })


@login_required
@require_POST
@transaction.atomic
def repay(request, pk):
    lock_cash(request.user)
    item = get_object_or_404(Position.objects.select_for_update(), user=request.user, pk=pk,
                             kind__in=['borrowed', 'lent'])
    form = PaymentForm(request.POST, user=request.user, instance=Repayment(position=item))
    if (form.is_valid() and form.instance.amount <= item.outstanding
            and item.opened <= form.instance.day <= timezone.localdate()):
        form.instance.position = item
        form.save()
        if item.next_date:
            item.next_date = advance(item.next_date)
            item.save(update_fields=['next_date'])
        messages.success(request, 'Principal repayment recorded.')
    else:
        messages.error(request, form.errors.as_text() or 'Check the outstanding amount and the payment date.')
    return redirect('finance:wealth')


@login_required
@require_POST
@transaction.atomic
def remove(request, pk):
    lock_cash(request.user)
    item = get_object_or_404(Position, user=request.user, pk=pk)
    route = {'asset': 'finance:assets', 'holding': 'finance:investments'}.get(item.kind, 'finance:wealth')
    if item.contributions.exists() or item.payments.exists() or item.loans.exists():
        messages.error(request, 'Records with linked payments or loans must be kept for history.')
        return redirect(route)
    try:
        validate_credit_change(request.user, ('wealth', item.pk))
    except forms.ValidationError as error:
        messages.error(request, error.messages[0])
        return redirect(route)
    item.delete()
    messages.success(request, 'Record and related cash changes removed.')
    return redirect(route)
