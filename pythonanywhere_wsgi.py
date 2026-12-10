"""
Paste this into PythonAnywhere → Web → WSGI configuration file.
Replace YOURUSERNAME and the folder name if your clone path is different.
"""
import os
import sys

from dotenv import load_dotenv

BASE = '/home/YOURUSERNAME/ZarSar/backend'
load_dotenv(os.path.join(BASE, '.env'))

if BASE not in sys.path:
    sys.path.insert(0, BASE)

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'zarsar.settings')

from django.core.wsgi import get_wsgi_application

application = get_wsgi_application()
