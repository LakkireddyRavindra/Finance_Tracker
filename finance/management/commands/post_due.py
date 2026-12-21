from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.utils import timezone

from finance.planning import post_due


class Command(BaseCommand):
    help = 'Post outstanding monthly transactions for all users.'

    def handle(self, **options):
        today = timezone.localdate()
        users = get_user_model().objects.filter(monthlyrule__next_due__lte=today).distinct()
        count = sum(post_due(user, today) for user in users)
        self.stdout.write(f'Posted {count} transactions.')
