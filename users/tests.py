from django.contrib.auth import get_user_model
from django.test import TestCase


class AccountTests(TestCase):
    def test_authentication(self):
        password = 'Test-Account-4247'
        response = self.client.post('/users/signup/', dict(username='tester', email='test@example.org',
                                    phone_number='1234567890', password1=password, password2=password))
        self.assertRedirects(response, '/finance/dashboard/')
        self.assertEqual(get_user_model().objects.count(), 1)
        self.assertEqual(self.client.get('/users/logout/').status_code, 405)
        self.client.post('/users/logout/')
        response = self.client.post('/users/login/', dict(username='tester', password=password,
                                                          next='https://example.org/'))
        self.assertRedirects(response, '/finance/dashboard/')

    def test_email_login_and_form_errors(self):
        data = dict(username='member', email='member@example.org',
                    password1='Sample-Pass-5291', password2='Sample-Pass-5291')
        self.assertRedirects(self.client.post('/users/signup/', data), '/finance/dashboard/')
        self.client.post('/users/logout/')
        duplicate = self.client.post('/users/signup/', dict(data, username='other', email='MEMBER@example.org'))
        self.assertContains(duplicate, 'already registered')
        failed = self.client.post('/users/login/', {'username': 'member', 'password': 'wrong'})
        self.assertContains(failed, 'Check your username or email')
        success = self.client.post('/users/login/', {'username': 'MEMBER@example.org',
                                                     'password': data['password1']})
        self.assertRedirects(success, '/finance/dashboard/')
