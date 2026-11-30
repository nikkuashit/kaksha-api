"""
Phusion Passenger entry point (cPanel "Setup Python App").

Passenger looks for a WSGI callable named `application` in this file
(see `startup_file` in Passengerfile.json). It simply exposes Django's
WSGI application for the `kaksha` project.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'kaksha.settings')

from kaksha.wsgi import application  # noqa: E402,F401
