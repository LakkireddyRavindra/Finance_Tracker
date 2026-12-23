from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from .models import SavingsGoal, Income, Expense
from .services import activity, summary, monthly
from .templatetags.finance_filters import money


class FinanceTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user('tester', email='test@example.org')
        self.client.force_login(self.user)
        self.today = timezone.localdate()
        self.data = dict(goal_name='Travel', target_amount='100', target_date=self.today)
        self.goal = SavingsGoal.objects.create(**self.data, user=self.user, current_amount=20)
        self.move = f'/finance/savings/{self.goal.pk}/move/'

    def test_cash_flow(self):
        self.client.post('/finance/income/', dict(income_type='SALARY', amount='300.15',
                                                 date_received=self.today))
        self.client.post('/finance/expense/', dict(expense_type='FOOD', amount='10.10',
                                                  date_incurred=self.today, source='CASH'))
        self.client.post(self.move, dict(action='deposit', amount='2.05'))
        self.client.post(self.move, dict(action='withdraw', amount='1.01'))
        for page in ('dashboard', 'transactions'):
            response = self.client.get(f'/finance/{page}/')
            self.assertEqual(response.context['balance'], Decimal('269.01'))
            self.assertContains(response, '₹269.01')
        csv = self.client.get('/finance/transactions/download/').content.decode()
        self.assertIn('Withdrawal,1.01', csv)
        self.assertIn('Deposit,-2.05', csv)
        self.assertIn('Opening balance,-20.00', csv)
        self.assertEqual(len(monthly(activity(self.user))), 6)
        self.assertEqual(money(Decimal('1234567.89')), '₹12,34,567.89')

    def test_exact_cent_boundary(self):
        Income.objects.create(user=self.user, amount=100, income_type='SALARY', date_received=self.today)
        for amount in ('79.90', '0.10'):
            self.client.post(self.move, dict(action='deposit', amount=amount))
        self.goal.refresh_from_db()
        self.assertEqual(self.goal.current_amount, 100)
        self.assertEqual(self.goal.movements.count(), 2)

    def test_goal_changes(self):
        Income.objects.create(user=self.user, amount=200, income_type='SALARY', date_received=self.today)
        self.client.post('/finance/savings/', dict(self.data, goal_name=' travel ', opening=3))
        self.assertEqual(SavingsGoal.objects.count(), 1)
        self.client.post(f'/finance/savings/edit/{self.goal.pk}/', dict(self.data, goal_name='Trip'))
        self.goal.refresh_from_db()
        self.assertEqual(self.goal.goal_name, 'Trip')
        self.assertEqual(self.goal.current_amount, 20)
        for action, amount in [('withdraw', 21), ('deposit', 81), ('deposit', -1)]:
            self.client.post(self.move, dict(action=action, amount=amount))
        self.assertFalse(self.goal.movements.exists())
        self.assertEqual(summary(activity(self.user))['savings'], 20)

    def test_invalid_cash_entries(self):
        for amount, day in [('0', self.today), ('-1', self.today), ('1', self.today + timedelta(days=1))]:
            self.client.post('/finance/income/', dict(income_type='SALARY', amount=amount, date_received=day))
            self.client.post('/finance/expense/', dict(expense_type='FOOD', amount=amount,
                                                      source='CASH', date_incurred=day))
        self.assertFalse(Income.objects.exists())
        self.assertFalse(Expense.objects.exists())

    def test_ownership_and_methods(self):
        delete = f'/finance/savings/delete/{self.goal.pk}/'
        self.assertEqual(self.client.get(delete).status_code, 405)
        other = get_user_model().objects.create_user('other', email='other@example.org')
        self.client.force_login(other)
        self.assertEqual(self.client.post(delete).status_code, 404)
        self.assertEqual(self.client.post(self.move, dict(action='deposit', amount=10)).status_code, 404)
        self.assertNotContains(self.client.get('/finance/savings/download/'), 'Travel')
        self.client.logout()
        for page in ('income', 'expenses', 'savings', 'transactions'):
            self.assertEqual(self.client.get(f'/finance/{page}/download/').status_code, 302)

    def test_planning(self):
        from .models import Account
        path = '/finance/planning/'
        self.client.post(path, {'action': 'account', 'account-name': 'Main', 'account-kind': 'BANK', 'account-opening': 100})
        account = Account.objects.get(user=self.user)
        self.client.post(path, {'action': 'budget', 'budget-category': 'FOOD', 'budget-limit': '80'})
        self.client.post(path, {'action': 'rule', 'rule-description': 'Lunch', 'rule-account': account.pk,
                                'rule-start': self.today, 'rule-category': 'out:FOOD', 'rule-amount': '30'})
        for _ in range(2):
            self.client.post(path, {'action': 'post'})
        self.assertEqual(Expense.objects.get().account, account)
        result = self.client.get(path)
        self.assertNotContains(result, 'name="budget-limit"')
        self.assertContains(self.client.get(path + '?tab=budget'), '₹50 remaining')
        self.assertContains(result, 'Finance Tracker')
        self.assertEqual(result.context['balances'], [('Main', 70), ('Unassigned', -20)])

    def test_month_end(self):
        from datetime import date
        from .models import Account, MonthlyRule
        from .planning import post_due
        account = Account.objects.create(user=self.user, name='Cash', kind='CASH')
        start = date(2026, 1, 31)
        MonthlyRule.objects.create(user=self.user, account=account, description='Pay', amount=15,
                                   category='in:SALARY', start=start, next_due=start)
        self.assertEqual(post_due(self.user, date(2026, 3, 31)), 3)
        self.assertEqual([i.date_received.day for i in Income.objects.all()], [31, 28, 31])

    def test_wealth(self):
        from .models import Position
        path = '/finance/wealth/'
        for kind in ['holding', 'borrowed', 'lent']:
            response = self.client.post(path, dict(kind=kind, name=kind, principal=100, tracked='on',
                                        opened=self.today, value=120 if kind == 'holding' else ''))
            self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.get(path).context['net_worth'], 20)
        for kind in ('borrowed', 'lent'):
            item = Position.objects.get(kind=kind)
            for amount in (30, 71):
                self.client.post(f'{path}{item.pk}/repay/', dict(amount=amount, day=self.today, tracked='on'))
            self.assertEqual(item.outstanding, 70)
            self.assertEqual(self.client.get(path).context['net_worth'], 20)
        dashboard = self.client.get('/finance/dashboard/')
        self.assertContains(dashboard, 'Net worth')
        self.assertEqual(dashboard.context['balance'], -120)
        self.assertEqual(dashboard.context['net_worth'], 20)

    def test_external_asset(self):
        from .models import Position
        path = '/finance/wealth/'
        item = Position.objects.create(user=self.user, kind='holding', principal=200, name='Fund', value=190)
        self.assertEqual(self.client.get(path).context['net_worth'], 190)
        self.client.post(f'{path}{item.pk}/', dict(kind='holding', name='Fund', principal=200,
                                                  opened=self.today, value=210))
        self.assertEqual(self.client.get(path).context['net_worth'], 210)
        self.client.force_login(get_user_model().objects.create_user('another', email='another@example.org'))
        self.assertEqual(self.client.post(f'{path}{item.pk}/remove/').status_code, 404)
        self.assertEqual(self.client.get(path).context['net_worth'], 0)

    def test_reports_reconcile_and_export(self):
        from io import BytesIO
        from openpyxl import load_workbook
        from .models import Position

        prior = self.today.replace(day=1) - timedelta(days=1)
        Income.objects.create(user=self.user, amount=900, income_type='SALARY', date_received=prior)
        Expense.objects.create(user=self.user, amount='51.25', expense_type='FOOD',
                               source='BANK', date_incurred=self.today, description='=1+2')
        Position.objects.create(user=self.user, name='Loan', kind='borrowed', principal=100, tracked=True)
        other = get_user_model().objects.create_user('unrelated', email='else@example.org')
        Income.objects.create(user=other, amount=500, income_type='OTHER', date_received=self.today)
        report = self.client.get('/finance/reports/')
        self.assertEqual(report.context['opening'], 900)
        self.assertEqual(report.context['closing'], Decimal('928.75'))
        self.assertEqual(report.context['groups'][0][2], 100)
        for url, key in [('dashboard', 'balance'), ('transactions', 'balance')]:
            self.assertEqual(self.client.get(f'/finance/{url}/').context[key], report.context['closing'])
        self.assertEqual(self.client.get('/finance/planning/').context['cash']['balance'], report.context['closing'])
        pdf = self.client.get('/finance/reports/?format=pdf')
        self.assertTrue(pdf.content.startswith(b'%PDF'))
        excel = self.client.get('/finance/reports/?format=xlsx')
        book = load_workbook(BytesIO(excel.content))
        self.assertEqual(book['Cash summary']['B5'].value, 928.75)
        self.assertEqual(book['Activity'].max_row, 5)
        self.assertTrue(any(c.value == '=1+2' and c.data_type == 's' for c in book['Activity']['D']))
        self.assertEqual(self.client.get('/finance/reports/?month=2025-13').status_code, 400)
        self.client.logout()
        self.assertEqual(self.client.get('/finance/reports/?format=xlsx').status_code, 302)

    def test_partial_month_comparison(self):
        from datetime import date
        from .reports import statement
        from .services import Entry
        rows = [Entry(date(2024, 2, day), 'expense', 'Food', Decimal('-10')) for day in (1, 29)]
        result = statement(rows, date(2024, 3, 1), date(2024, 3, 12))
        self.assertEqual(result['prior_end'], date(2024, 2, 12))
        self.assertEqual(result['comparison'][2][2], 10)
        self.assertEqual(result['closing'], -20)


class LocationTests(TestCase):
    def setUp(self):
        from .models import Account
        self.user = get_user_model().objects.create_user('owner', email='owner@example.org')
        self.client.force_login(self.user)
        self.day = timezone.localdate()
        self.bank = Account.objects.create(user=self.user, name='Checking', kind='BANK', opening=400)
        self.cash = Account.objects.create(user=self.user, name='Pocket', kind='CASH')
        self.income = Income.objects.create(user=self.user, amount=100, income_type='SALARY',
                                            date_received=self.day, account=self.bank)
        self.goal = SavingsGoal.objects.create(user=self.user, goal_name='Trip', target_amount=500,
                                               target_date=self.day)
        self.move = f'/finance/savings/{self.goal.pk}/move/'
        self.payment = dict(account=self.bank.pk, funding=self.income.pk, action='deposit', amount=70)

    def test_cash_and_investments_reconcile(self):
        from .models import Position, Contribution, Policy, Account, Transfer
        wallet = Account.objects.create(user=self.user, kind='DIGITAL_WALLET', name='Wallet')
        Transfer.objects.create(user=self.user, source=self.bank, destination=wallet, amount=40)
        Transfer.objects.create(user=self.user, source=self.bank, destination=self.cash, amount=60)
        self.client.post(self.move, self.payment)
        fund = Position.objects.create(user=self.user, kind='holding', name='Index',
                                       principal=100, value=135, tracked=True, account=self.bank)
        Contribution.objects.create(position=fund, amount=50, account=self.bank, day=self.day)
        Position.objects.create(user=self.user, kind='asset', principal=200, value=600, ownership=25, name='Land')
        Position.objects.create(user=self.user, kind='borrowed', name='Loan', principal=90)
        Position.objects.create(user=self.user, kind='lent', name='Advance', principal=10)
        Policy.objects.create(user=self.user, name='Plan', kind='linked', coverage=500000, premium=10,
                              cash_value=15, next_date=self.day)
        for path in ('dashboard', 'wealth', 'assets'):
            page = self.client.get(f'/finance/{path}/')
            for field, expected in dict(in_hand=60, bank=180, wallets=40, balance=280, savings=70,
                                        cash=350, initial_investment=100, additions=50, contributions=150,
                                        market_change=-15, invested=135, physical=150, policy_value=15,
                                        lent=10, owed=90, total_assets=660, net_worth=570).items():
                self.assertEqual(page.context[field], expected, (path, field))
            self.assertContains(page, 'Total contributed')
            self.assertContains(page, '₹570')
            self.assertContains(page, '−₹15')
        self.client.post(self.move, dict(action='withdraw', amount=30, account=self.cash.pk))
        page = self.client.get('/finance/dashboard/')
        self.assertEqual(page.context['in_hand'], 90)
        self.assertEqual(page.context['net_worth'], 570)

    def test_income_corrections_respect_account_balance(self):
        Expense.objects.create(user=self.user, expense_type='FOOD', amount=480, date_incurred=self.day,
                               source='BANK', account=self.bank)
        self.client.post('/finance/income/delete/%s/' % self.income.pk)
        self.client.post('/finance/income/%s/' % self.income.pk, dict(amount=50, income_type='SALARY',
                         date_received=self.day, account=self.bank.pk))
        self.income.refresh_from_db()
        self.assertEqual(self.income.amount, 100)
        self.client.post('/finance/planning/?account=%s' % self.bank.pk, {
            'action': 'account', 'account-name': self.bank.name, 'account-kind': 'BANK',
            'account-opening': '100', 'account-opened': self.day})
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.opening, 400)

    def test_insufficient_manual_schedule_stays_pending(self):
        from .models import MonthlyRule
        rule = MonthlyRule.objects.create(user=self.user, account=self.bank, category='out:FOOD',
                                          amount=501, start=self.day, next_due=self.day)
        self.client.post('/finance/planning/', dict(action='post'))
        rule.refresh_from_db()
        self.assertEqual(rule.next_due, self.day)
        self.assertFalse(Expense.objects.exists())

    def test_locations_and_limits(self):
        self.client.post('/finance/transactions/', dict(source=self.bank.pk, destination=self.cash.pk,
                                                       day=self.day, amount=50))
        self.client.post('/finance/expense/', dict(account=self.cash.pk, funding=self.income.pk,
                         expense_type='FOOD', amount=20, date_incurred=self.day))
        for _ in range(2):
            self.client.post(self.move, self.payment)
        self.goal.refresh_from_db()
        self.assertEqual(self.goal.current_amount, 70)
        dashboard = self.client.get('/finance/dashboard/')
        self.assertEqual(dashboard.context['balance'], 410)
        self.assertEqual(dashboard.context['income'], 100)
        self.assertEqual(dashboard.context['expense'], 20)
        self.assertEqual([(n, v) for n, _, v in dashboard.context['locations']],
                         [('Checking', 380), ('Pocket', 30)])
        self.assertEqual(dashboard.context['net_worth'], 480)
        self.client.post(f'/finance/income/delete/{self.income.pk}/')
        self.assertTrue(Income.objects.filter(pk=self.income.pk).exists())
        self.client.post(self.move, dict(action='withdraw', amount=10, account=self.cash.pk))
        self.assertEqual(self.client.get('/finance/transactions/').context['balance'], 420)

    def test_opening_and_ownership(self):
        from .models import Account, Transfer
        other = get_user_model().objects.create_user('stranger', email='stranger@example.org')
        foreign = Account.objects.create(user=other, name='Foreign', kind='CASH')
        for dest, amount in [(foreign, 5), (self.bank, 1), (self.cash, 501)]:
            self.client.post('/finance/transactions/', dict(source=self.bank.pk, destination=dest.pk,
                                                            amount=amount, day=self.day))
        self.assertFalse(Transfer.objects.exists())
        self.client.post('/finance/savings/', dict(goal_name='Existing', target_amount=200,
                                                  target_date=self.day, opening=90))
        page = self.client.get('/finance/dashboard/')
        self.assertEqual(page.context['balance'], 500)
        self.assertEqual(page.context['net_worth'], 590)
        self.income.date_received = self.day.replace(day=1) - timedelta(days=1)
        self.income.save()
        self.client.post(self.move, self.payment)
        self.assertFalse(self.goal.movements.exists())

    def test_assign_legacy_and_edit_opening(self):
        old = Income.objects.create(user=self.user, amount=30, income_type='OTHER', date_received=self.day)
        path = '/finance/transactions/'
        self.assertContains(self.client.get(path), 'Confirm missing locations')
        self.client.post(path + 'assign/', dict(entry=old.pk, kind='income', account=self.cash.pk))
        page = self.client.get(path)
        self.assertEqual(page.context['balance'], 530)
        self.assertFalse(page.context['unassigned'])
        self.client.post(f'/finance/planning/?account={self.cash.pk}',
                         {'action': 'account', 'account-name': 'Pocket', 'account-kind': 'CASH',
                          'account-opening': '15', 'account-opened': self.day})
        self.assertEqual(self.client.get(path).context['balance'], 545)


class PortfolioTests(TestCase):
    def setUp(self):
        from .models import Account
        self.user = get_user_model().objects.create_user('portfolio', email='portfolio@example.org')
        self.client.force_login(self.user)
        self.bank = Account.objects.create(user=self.user, name='Current', kind='BANK', opening=10000)
        self.day = timezone.localdate()
        self.payment = dict(day=self.day, account=self.bank.pk, amount=500, due=self.day.isoformat())

    def test_investment(self):
        from .models import Position
        data = dict(category='fund', name='Fund', opened=self.day, principal=2000, value=2100,
                    tracked='on', account=self.bank.pk, installment=500, next_date=self.day)
        response = self.client.post('/finance/investments/', data)
        self.assertRedirects(response, '/finance/investments/')
        item = Position.objects.get()
        for _ in range(2):
            self.client.post(f'/finance/investments/{item.pk}/pay/', self.payment)
        item.refresh_from_db()
        self.assertEqual(item.invested_cost, 2500)
        self.assertEqual(item.gain, 100)
        self.assertGreater(item.next_date, self.day)
        page = self.client.get('/finance/dashboard/')
        self.assertEqual(page.context['balance'], 7500)
        self.assertEqual(page.context['net_worth'], 10100)
        self.assertEqual(page.context['expense'], 0)
        self.assertContains(self.client.get('/finance/investments/'), '₹2,600')

    def test_physical_share_and_debt(self):
        from .models import Position
        data = dict(category='home', name='House', opened=self.day, principal=15000,
                    value=40000, ownership=50)
        self.assertRedirects(self.client.post('/finance/assets/', data), '/finance/assets/')
        item = Position.objects.get()
        loan = dict(kind='borrowed', name='Home loan', opened=self.day, principal=6000,
                    linked_asset=item.pk, installment=1000, next_date=self.day)
        self.assertRedirects(self.client.post('/finance/wealth/', loan), '/finance/wealth/')
        debt = Position.objects.get(kind='borrowed')
        page = self.client.get('/finance/assets/')
        self.assertContains(page, 'Home loan')
        self.assertEqual(page.context['physical'], 20000)
        self.assertEqual(page.context['net_worth'], 24000)
        self.client.post(f'/finance/wealth/{debt.pk}/repay/', dict(self.payment, tracked='on'))
        self.assertEqual(self.client.get('/finance/wealth/').context['net_worth'], 24000)
        self.client.post('/finance/assets/', dict(data, ownership=101))
        self.assertEqual(Position.objects.count(), 2)

    def test_policy(self):
        from .models import Policy
        data = dict(kind='term', name='Cover', coverage=1000000, premium=500,
                    frequency=12, next_date=self.day, cash_value=100000)
        self.assertRedirects(self.client.post('/finance/insurance/', data), '/finance/insurance/')
        policy = Policy.objects.get()
        self.assertContains(self.client.get('/finance/dashboard/'), 'Payment reminders')
        self.assertEqual(policy.cash_value, 0)
        self.assertEqual(self.client.get('/finance/wealth/').context['net_worth'], 10000)
        path = f'/finance/insurance/{policy.pk}/pay/'
        self.client.post(path, dict(self.payment, amount=11000))
        self.assertFalse(Expense.objects.exists())
        for _ in range(2):
            self.client.post(path, self.payment)
        self.assertEqual(Expense.objects.get().amount, 500)
        self.assertEqual(self.client.get('/finance/wealth/').context['net_worth'], 9500)
        self.client.post('/finance/insurance/', dict(data, name='Plan', kind='linked', cash_value=300))
        self.assertEqual(self.client.get('/finance/wealth/').context['net_worth'], 9800)
        self.client.force_login(get_user_model().objects.create_user('separate', email='other@example.org'))
        self.assertEqual(self.client.post(path, self.payment).status_code, 404)
        self.assertEqual(self.client.get('/finance/wealth/').context['net_worth'], 0)


class SimplifiedFlowTests(TestCase):
    def setUp(self):
        from .models import Account
        self.user = get_user_model().objects.create_user('planner', email='planner@example.org')
        self.client.force_login(self.user)
        self.day = timezone.localdate()
        self.bank = Account.objects.create(user=self.user, name='Main', kind='BANK', opening=1000)

    def test_investment_name_and_forms(self):
        from .models import Position
        data = dict(category='fund', name='My Fund', opened=self.day, principal=100, value=100)
        path = '/finance/investments/'
        self.assertRedirects(self.client.post(path, data), path)
        self.assertNotContains(self.client.get(path), 'id="form"')
        self.assertContains(self.client.get(path + '?new=1'), 'id="form"')
        self.assertContains(self.client.post(path, dict(data, name=' my  FUND ')), 'already track')
        self.assertEqual(Position.objects.count(), 1)
        edit = '/finance/wealth/%s/' % Position.objects.get().pk
        self.assertRedirects(self.client.post(edit, dict(data, value=120)), path)

    def test_review_and_reconciliation(self):
        from .models import BalanceCheck
        for _ in range(2):
            item = Expense.objects.create(account=self.bank, user=self.user, source='BANK',
                                          expense_type='FOOD', amount=125, date_incurred=self.day)
        report = self.client.get('/finance/reports/')
        self.assertContains(report, 'Possible duplicate')
        self.assertEqual(len(report.context['flagged']), 1)
        review = f'/finance/reports/review/{item.pk}/'
        self.client.post(review, {'review': 'avoidable'})
        report = self.client.get('/finance/reports/')
        self.assertEqual(report.context['avoidable'], 125)
        self.assertFalse(report.context['flagged'])
        self.client.post(review, {'review': ''})
        self.assertContains(self.client.get('/finance/reports/'), 'Possible duplicate')
        path = '/finance/planning/?tab=check'
        self.assertRedirects(self.client.post(path, {'action': 'check', 'check-account': self.bank.pk,
                                                    'check-actual': '730'}), path)
        self.assertEqual(BalanceCheck.objects.get().difference, -20)
        self.assertEqual(self.client.get('/finance/dashboard/').context['balance'], 750)
        self.assertNotContains(self.client.get(path), 'name="rule-category"')

    def test_automatic_posting(self):
        from .automation import process_automatic
        from .models import MonthlyRule
        for name, amount, auto in [('Due', 300, True), ('Manual', 200, False), ('Pending', 1200, True)]:
            MonthlyRule.objects.create(user=self.user, account=self.bank, amount=amount, automatic=auto,
                                       category='out:FOOD', description=name, start=self.day, next_due=self.day)
        process_automatic()
        process_automatic()
        self.assertEqual(Expense.objects.get().description, 'Due')
        self.assertEqual(MonthlyRule.objects.filter(next_due=self.day).count(), 2)
        self.assertContains(self.client.get('/finance/dashboard/'), 'Pending')
        self.assertEqual(self.client.get('/finance/dashboard/').context['balance'], 700)
