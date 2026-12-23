"""Opt-in bookkeeping for the single-process local launcher."""
import logging
from threading import Event, Thread

from django.contrib.auth import get_user_model
from django.db import close_old_connections, connections
from django.utils import timezone

from .planning import post_due

logger = logging.getLogger(__name__)


def process_automatic():
    today = timezone.localdate()
    owners = get_user_model().objects.filter(
        monthlyrule__automatic=True, monthlyrule__next_due__lte=today, is_active=True).distinct()
    for owner in owners:
        try:
            post_due(owner, today, automatic_only=True)
        except Exception:
            logger.exception('Automatic posting failed for user %s', owner.pk)


def start_worker():
    stop = Event()

    def loop():
        while not stop.is_set():
            try:
                close_old_connections()
                process_automatic()
            except Exception:
                logger.exception('Could not check scheduled transactions')
            finally:
                connections.close_all()
            stop.wait(300)

    worker = Thread(target=loop, daemon=True, name='monthly-postings')
    worker.start()
    return stop
