from django.db import models
from django.conf import settings
from django.utils import timezone
import logging

logger = logging.getLogger(__name__)

class Income(models.Model):
    INCOME_TYPE_CHOICES = [
        ('SALARY', 'Salary'),
        ('BUSINESS', 'Business'),
        ('INVESTMENT', 'Investment'),
        ('FREELANCE', 'Freelance'),
        ('RENTAL', 'Rental'),
        ('OTHER', 'Other'),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE
    )
    income_type = models.CharField(max_length=20, choices=INCOME_TYPE_CHOICES)
    account = models.ForeignKey('Account', null=True, blank=True, on_delete=models.PROTECT)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    date_received = models.DateField()
    description = models.TextField(blank=True, null=True)

    class Meta:
        db_table = 'finance_income'
        ordering = ['-date_received']

    def __str__(self):
        return f"{self.get_income_type_display()} - ₹{self.amount}"

class Expense(models.Model):
    review = models.CharField(max_length=12, blank=True, choices=[
        ('necessary', 'Necessary'), ('avoidable', 'Avoidable'), ('reviewed', 'Reviewed')])
    policy = models.ForeignKey('Policy', null=True, blank=True, on_delete=models.PROTECT, related_name='premiums')
    funding = models.ForeignKey(Income, null=True, blank=True, on_delete=models.PROTECT)
    EXPENSE_TYPE_CHOICES = [
        ('INSURANCE', 'Insurance premium'),
        ('FOOD', 'Food'),
        ('TRANSPORT', 'Transport'),
        ('HOUSING', 'Housing'),
        ('UTILITIES', 'Utilities'),
        ('HEALTHCARE', 'Healthcare'),
        ('ENTERTAINMENT', 'Entertainment'),
        ('EDUCATION', 'Education'),
        ('SHOPPING', 'Shopping'),
        ('OTHER', 'Other'),
    ]

    SOURCE_CHOICES = [
        ('CASH', 'Cash'),
        ('BANK', 'Bank Account'),
        ('CREDIT_CARD', 'Credit Card'),
        ('DIGITAL_WALLET', 'Digital Wallet'),
        ('OTHER', 'Other'),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE
    )
    expense_type = models.CharField(
        max_length=20,
        choices=EXPENSE_TYPE_CHOICES,
        default='OTHER'
    )
    account = models.ForeignKey('Account', null=True, blank=True, on_delete=models.PROTECT)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    date_incurred = models.DateField()
    source = models.CharField(max_length=20, choices=SOURCE_CHOICES)
    description = models.TextField(blank=True, null=True)

    class Meta:
        db_table = 'finance_expense'
        ordering = ['-date_incurred']

    def __str__(self):
        return f"{self.get_expense_type_display()} - ₹{self.amount}"

class SavingsGoal(models.Model):
    opening_account = models.ForeignKey('Account', null=True, blank=True, on_delete=models.PROTECT)
    existing_savings = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE
    )
    goal_name = models.CharField(max_length=100)
    target_amount = models.DecimalField(max_digits=12, decimal_places=2)
    current_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    target_date = models.DateField()
    description = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'finance_savingsgoal'
        ordering = ['target_date']

    @property
    def progress_percentage(self):
        try:
            if self.target_amount:
                return (self.current_amount / self.target_amount) * 100
        except (ZeroDivisionError, TypeError):
            pass
        return 0

    @property
    def days_remaining(self):
        return (self.target_date - timezone.localdate()).days

    def __str__(self):
        return f"{self.goal_name} - ₹{self.current_amount}/₹{self.target_amount}"


class SavingsMovement(models.Model):
    funding = models.ForeignKey(Income, null=True, blank=True, on_delete=models.PROTECT)
    account = models.ForeignKey('Account', null=True, blank=True, on_delete=models.PROTECT)
    goal = models.ForeignKey(SavingsGoal, related_name='movements', on_delete=models.CASCADE)
    # Positive deposits, negative withdrawals. Older balances remain on the goal.
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)


class Account(models.Model):
    opening = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    opened = models.DateField(default=timezone.localdate)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    name = models.CharField(max_length=60)
    kind = models.CharField(max_length=20, choices=Expense.SOURCE_CHOICES)

    def __str__(self):
        return self.name

    class Meta:
        unique_together = [('user', 'name')]


class Budget(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    month = models.DateField()
    category = models.CharField(max_length=20, choices=Expense.EXPENSE_TYPE_CHOICES)
    limit = models.DecimalField(max_digits=12, decimal_places=2)

    class Meta:
        unique_together = [('user', 'month', 'category')]


class MonthlyRule(models.Model):
    automatic = models.BooleanField(default=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    account = models.ForeignKey(Account, on_delete=models.PROTECT)
    description = models.CharField(max_length=100)
    category = models.CharField(max_length=20, choices=[
        ('Income', [('in:' + k, v) for k, v in Income.INCOME_TYPE_CHOICES]),
        ('Expense', [('out:' + k, v) for k, v in Expense.EXPENSE_TYPE_CHOICES])])
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    start = models.DateField()
    next_due = models.DateField()


class Position(models.Model):
    funding = models.ForeignKey(Income, null=True, blank=True, on_delete=models.PROTECT)
    account = models.ForeignKey('Account', null=True, blank=True, on_delete=models.PROTECT)
    INVESTMENTS = [('fund', 'Mutual fund'), ('stocks', 'Stocks'), ('fd', 'Fixed deposit'),
                   ('rd', 'Recurring deposit'), ('ppf', 'PPF'), ('epf', 'EPF'), ('nps', 'NPS'),
                   ('digital_gold', 'Digital gold'), ('other', 'Other investment')]
    ASSETS = [('gold', 'Physical gold'), ('home', 'House'), ('land', 'Land'),
              ('vehicle', 'Vehicle'), ('property', 'Other property'), ('personal', 'Other asset')]
    category = models.CharField(max_length=20, blank=True, choices=INVESTMENTS + ASSETS)
    ownership = models.DecimalField(max_digits=5, decimal_places=2, default=100)
    weight = models.DecimalField(max_digits=12, decimal_places=3, null=True, blank=True)
    installment = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    next_date = models.DateField(null=True, blank=True)
    linked_asset = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name='loans')
    KINDS = [('asset', 'Physical asset'), ('holding', 'Investment'), ('borrowed', 'I owe'), ('lent', 'Owed to me')]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    kind = models.CharField(max_length=10, choices=KINDS)
    name = models.CharField(max_length=90)
    principal = models.DecimalField(max_digits=12, decimal_places=2)
    value = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    due = models.DateField(null=True, blank=True)
    tracked = models.BooleanField(default=False)
    opened = models.DateField(default=timezone.localdate)
    updated = models.DateTimeField(auto_now=True)

    @property
    def outstanding(self):
        return self.principal - sum(p.amount for p in self.payments.all())

    @property
    def invested_cost(self):
        return self.principal + sum(c.amount for c in self.contributions.all())

    @property
    def owned_value(self):
        from decimal import Decimal
        return (self.value * self.ownership / Decimal(100)).quantize(Decimal('0.01'))

    @property
    def gain(self):
        return self.owned_value - self.invested_cost

    def __str__(self):
        return self.name


class Repayment(models.Model):
    funding = models.ForeignKey(Income, null=True, blank=True, on_delete=models.PROTECT)
    account = models.ForeignKey('Account', null=True, blank=True, on_delete=models.PROTECT)
    position = models.ForeignKey(Position, on_delete=models.CASCADE, related_name='payments')
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    day = models.DateField(default=timezone.localdate)
    tracked = models.BooleanField(default=True)


class Transfer(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    source = models.ForeignKey(Account, on_delete=models.PROTECT, related_name='transfers_out')
    destination = models.ForeignKey(Account, on_delete=models.PROTECT, related_name='transfers_in')
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    day = models.DateField(default=timezone.localdate)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name='positive_transfer'),
            models.CheckConstraint(condition=~models.Q(source=models.F('destination')), name='distinct_accounts'),
        ]


class Contribution(models.Model):
    position = models.ForeignKey(Position, on_delete=models.PROTECT, related_name='contributions')
    account = models.ForeignKey(Account, on_delete=models.PROTECT)
    funding = models.ForeignKey(Income, blank=True, null=True, on_delete=models.PROTECT)
    day = models.DateField()
    amount = models.DecimalField(max_digits=12, decimal_places=2)


class Policy(models.Model):
    TYPES = [('health', 'Health'), ('term', 'Term life'), ('life', 'Life with cash value'),
             ('linked', 'Investment-linked'), ('vehicle', 'Vehicle'), ('other', 'Other')]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    name = models.CharField(max_length=90)
    kind = models.CharField(max_length=12, choices=TYPES)
    coverage = models.DecimalField(max_digits=15, decimal_places=2)
    premium = models.DecimalField(max_digits=12, decimal_places=2)
    frequency = models.PositiveSmallIntegerField(choices=[(1, 'Monthly'), (3, 'Quarterly'),
                                                          (6, 'Half-yearly'), (12, 'Yearly')], default=12)
    next_date = models.DateField()
    expiry = models.DateField(null=True, blank=True)
    cash_value = models.DecimalField(max_digits=12, decimal_places=2, default=0)


class BalanceCheck(models.Model):
    account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name='checks')
    recorded = models.DecimalField(max_digits=18, decimal_places=2)
    actual = models.DecimalField(max_digits=18, decimal_places=2)
    checked_at = models.DateTimeField(auto_now_add=True)

    @property
    def difference(self):
        return self.actual - self.recorded
