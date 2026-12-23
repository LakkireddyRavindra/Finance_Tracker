"""Optional Edge smoke test. Run with manage.py test finance.browser_checks."""
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.utils import timezone
from playwright.sync_api import sync_playwright


class BrowserChecks(StaticLiveServerTestCase):
    host = '127.0.0.1'

    def test_workflow(self):
        with sync_playwright() as driver:
            browser = driver.chromium.launch(channel='msedge')
            page = browser.new_page()
            page.set_default_timeout(30000)

            def visit(path):
                self.assertEqual(page.goto(self.live_server_url + path).status, 200)

            def submit(path, fields):
                visit(path)
                for name, value in fields.items():
                    field = page.locator(f'[name="{name}"]').first
                    if field.evaluate('e => e.tagName') == 'SELECT':
                        field.select_option(value)
                    else:
                        field.fill(value)
                page.locator('.stack button').click()
                self.assertFalse(page.locator('.errorlist').count())

            password = 'Test-Account-4247'
            submit('/users/signup/', dict(username='Alex', email='alex@example.org',
                   phone_number='1234567890', password1=password, password2=password))
            submit('/finance/income/', dict(amount='125000', income_type='SALARY'))
            submit('/finance/expense/', dict(amount='4850', expense_type='FOOD', source='CASH'))
            submit('/finance/savings/', dict(goal_name='Coastal getaway', target_amount='50000',
                   target_date=timezone.localdate().isoformat(), opening='35000'))
            page.locator('.drawer summary').first.click()
            page.locator('.move input[type=number]').fill('1000')
            page.locator('[value=deposit]').click()
            visit('/finance/dashboard/')
            self.assertIn('₹1,19,150', page.locator('.hero').inner_text())
            visit('/finance/assets/')
            self.assertFalse(page.locator('[name=weight]').is_visible())
            page.locator('[name=category]').select_option('gold')
            self.assertTrue(page.locator('[name=weight]').is_visible())
            self.assertFalse(page.locator('[name=account]').is_visible())
            page.locator('[name=tracked]').check()
            self.assertTrue(page.locator('[name=account]').is_visible())
            submit('/finance/assets/', dict(category='gold', name='Ring', weight='8',
                                            principal='50000', value='61000'))
            submit('/finance/investments/', dict(category='fund', name='Fund',
                                                 principal='10000', value='12000'))
            visit('/finance/insurance/')
            page.locator('[name=kind]').select_option('term')
            self.assertFalse(page.locator('[name=cash_value]').is_visible())
            page.locator('[name=kind]').select_option('linked')
            self.assertTrue(page.locator('[name=cash_value]').is_visible())
            submit('/finance/insurance/', dict(kind='term', name='Family', premium='2500',
                                              coverage='1000000', next_date=timezone.localdate().isoformat()))
            visit('/finance/investments/')
            self.assertFalse(page.locator('#form').count())
            page.get_by_text('+ Add investment', exact=True).click()
            self.assertTrue(page.locator('#form').is_visible())
            for width in (1366, 960, 390, 320):
                page.set_viewport_size(dict(width=width, height=880))
                for section in ('dashboard', 'income', 'expense', 'savings', 'transactions', 'planning', 'planning/?tab=budget', 'planning/?tab=rule',
                                'planning/?tab=check', 'wealth', 'reports', 'assets', 'investments', 'insurance',
                                'investments/?new=1', 'insurance/?new=1', 'savings/?new=1'):
                    visit('/finance/' + section + ('' if '?' in section else '/'))
                    self.assertLessEqual(page.evaluate('document.body.scrollWidth'), width, section)
                    if section in ('dashboard', 'wealth', 'assets'):
                        sheet = page.locator('.worth-summary')
                        self.assertIn('₹2,28,150', sheet.inner_text())
                        self.assertIn('₹10,000', sheet.locator('.invested-summary').inner_text())
                        self.assertIn('₹12,000', sheet.locator('.invested-summary').inner_text())
                        self.assertIn('₹36,000', sheet.inner_text())
                    if section == 'dashboard' and width in (1366, 390):
                        cards = page.locator('.metrics a').evaluate_all(
                            'elements => elements.map(e => e.getBoundingClientRect().top)')
                        self.assertEqual(len(set(cards)), 1)
                        self.assertTrue(page.locator('.worth-summary').is_visible())
            page.locator('[data-theme-switch]').click()
            page.locator('[aria-label="Sign out"]').click()
            page.locator('.landing').wait_for()
            browser.close()
