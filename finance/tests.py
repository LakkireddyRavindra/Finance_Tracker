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
        for amount in ('79.90', '0.10'):
            self.client.post(self.move, dict(action='deposit', amount=amount))
        self.goal.refresh_from_db()
        self.assertEqual(self.goal.current_amount, 100)
        self.assertEqual(self.goal.movements.count(), 2)

    def test_goal_changes(self):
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
        self.client.post(path, {'action': 'account', 'account-name': 'Main', 'account-kind': 'BANK'})
        account = Account.objects.get(user=self.user)
        self.client.post(path, {'action': 'budget', 'budget-category': 'FOOD', 'budget-limit': '80'})
        self.client.post(path, {'action': 'rule', 'rule-description': 'Lunch', 'rule-account': account.pk,
                                'rule-start': self.today, 'rule-category': 'out:FOOD', 'rule-amount': '30'})
        for _ in range(2):
            self.client.post(path, {'action': 'post'})
        self.assertEqual(Expense.objects.get().account, account)
        result = self.client.get(path)
        self.assertContains(result, '₹50 remaining')
        self.assertContains(result, 'Finance Tracker')
        self.assertEqual(result.context['balances'], [('Main', -30)])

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
        self.assertEqual(result['comparison'][1][2], 10)
        self.assertEqual(result['closing'], -20)
