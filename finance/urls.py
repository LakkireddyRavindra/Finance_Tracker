from django.urls import path
from . import views, planning, wealth, reports, portfolio, insights
from .models import Expense, Income, SavingsGoal

app_name = 'finance'

urlpatterns = [
    path('reports/review/<int:pk>/', insights.classify, name='classify'),
    path('planning/<int:pk>/mode/', planning.toggle_rule, name='toggle_rule'),
    path('investments/', wealth.wealth, {'section': 'holding'}, name='investments'),
    path('assets/', wealth.wealth, {'section': 'asset'}, name='assets'),
    path('investments/<int:pk>/pay/', portfolio.post_payment, name='contribute'),
    path('insurance/', portfolio.insurance, name='insurance'),
    path('insurance/<int:pk>/', portfolio.insurance, name='edit_policy'),
    path('insurance/<int:pk>/pay/', portfolio.post_payment, {'policy': True}, name='premium'),
    path('transactions/assign/', views.assign, name='assign'),
    path('reports/', reports.reports, name='reports'),
    path('wealth/', wealth.wealth, name='wealth'),
    path('wealth/<int:pk>/', wealth.wealth, name='edit_position'),
    path('wealth/<int:pk>/repay/', wealth.repay, name='repay'),
    path('wealth/<int:pk>/remove/', wealth.remove, name='remove_position'),
    path('planning/', planning.planning, name='planning'),
    path('planning/stop/<int:pk>/', planning.stop_rule, name='stop_rule'),
    path('', views.dashboard, name='overview'),
    path('dashboard/', views.dashboard, name='dashboard'),
    path('income/', views.income, name='income'),
    path('income/<int:id>/', views.income, name='edit_income'),
    path('expense/', views.expense, name='expense'),
    path('expense/<int:edit_id>/', views.expense, name='edit_expense'),
    path('savings/', views.savings, name='savings'),
    path('savings/edit/<int:edit_id>/', views.savings, name='edit_savings'),
    path('savings/<int:pk>/move/', views.movement, name='movement'),
    path('transactions/', views.transactions, name='transactions'),
]

for page, model in [('income', Income), ('expense', Expense), ('savings', SavingsGoal)]:
    urlpatterns.append(path(f'{page}/delete/<int:pk>/', views.remove,
                            {'model': model, 'page': page}, name=f'delete_{page}'))

for page in ['income', 'expenses', 'savings', 'transactions']:
    urlpatterns.append(path(f'{page}/download/', views.download, {'page': page}, name=f'download_{page}'))
