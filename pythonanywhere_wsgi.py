"""
Paste this into PythonAnywhere → Web → WSGI configuration file.
It finds manage.py under your home folder so the username/path does not need to be hardcoded.
"""
import os
import sys
from pathlib import Path


def find_backend():
    home = Path.home()
    candidates = [
        home / 'ZarSar' / 'backend',
        home / 'zarsar' / 'backend',
        home / 'ZarSar',
        home / 'zarsar',
        Path('/home/zarsar/ZarSar/backend'),
        Path('/home/zarsar/zarsar/backend'),
    ]
    for candidate in candidates:
        if (candidate / 'manage.py').is_file():
            return candidate.resolve()
    for pattern in ('*/backend/manage.py', '*/manage.py'):
        for path in home.glob(pattern):
            return path.parent.resolve()
    return (home / 'ZarSar' / 'backend')


BASE = find_backend()
os.chdir(str(BASE))

try:
    from dotenv import load_dotenv
    load_dotenv(BASE / '.env')
except Exception:
    pass

if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'zarsar.settings')

from django.core.wsgi import get_wsgi_application

application = get_wsgi_application()
