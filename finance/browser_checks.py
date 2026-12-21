"""Optional Edge smoke test. Run with manage.py test finance.browser_checks."""
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.utils import timezone
from playwright.sync_api import sync_playwright


class BrowserChecks(StaticLiveServerTestCase):
    def test_workflow(self):
        with sync_playwright() as driver:
            browser = driver.chromium.launch(channel='msedge')
            page = browser.new_page()
            page.set_default_timeout(4000)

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
            page.locator('.move input[type=number]').fill('1000')
            page.locator('[value=deposit]').click()
            visit('/finance/dashboard/')
            self.assertIn('₹84,150', page.locator('.hero').inner_text())
            for width in (1366, 960, 390, 320):
                page.set_viewport_size(dict(width=width, height=880))
                for section in ('dashboard', 'income', 'expense', 'savings', 'transactions'):
                    visit('/finance/' + section + '/')
                    self.assertLessEqual(page.evaluate('document.body.scrollWidth'), width, section)
                    if section == 'dashboard' and width in (1366, 390):
                        cards = page.locator('.metrics a').evaluate_all(
                            'elements => elements.map(e => e.getBoundingClientRect().top)')
                        self.assertEqual(len(set(cards)), 1)
                        page.screenshot(path=f'preview-{width}.png', full_page=True)
            page.locator('[data-theme-switch]').click()
            page.locator('[aria-label="Sign out"]').click()
            page.locator('.landing').wait_for()
            browser.close()
