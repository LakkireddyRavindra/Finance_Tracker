"""Start Finance Tracker against the local PostgreSQL database."""
import os
import socket
import sys
from pathlib import Path

ADDRESS = '127.0.0.1:8002'
LOCAL_DATABASE = 'postgresql://postgres@127.0.0.1:5432/finance_tracker'


def configure_local():
    os.environ['DATABASE_URL'] = os.environ.get('LOCAL_DATABASE_URL', LOCAL_DATABASE)
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'finance_tracker.settings')


if __name__ == '__main__':
    os.chdir(Path(__file__).resolve().parent)
    configure_local()
    with socket.socket() as probe:
        try:
            probe.bind(('127.0.0.1', 8002))
        except OSError:
            sys.exit(f'Port 8002 is in use. Check http://{ADDRESS}/ before starting another server.')

    import django
    from django.core.management import call_command

    django.setup()
    call_command('migrate', interactive=False)
    from finance.automation import start_worker
    stop = start_worker()
    try:
        call_command('runserver', ADDRESS, use_reloader=False)
    finally:
        stop.set()
