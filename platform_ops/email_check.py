"""Find out whether email really works, one stage at a time, without ever revealing the password.

Used by `manage.py send_test_email` and the company console's "Send a test email" button. Stages:
config -> dns -> connect -> tls -> login -> send. The first stage that fails says what to fix.
"""
import smtplib
import socket
import ssl

from django.conf import settings
from django.core.mail import EmailMessage, get_connection


def config_summary():
    """The effective email settings, safe to show (the password is only reported as set or not)."""
    user = getattr(settings, 'EMAIL_HOST_USER', '') or ''
    masked = (user[:2] + '***' + user[user.find('@'):]) if '@' in user else (user[:2] + '***' if user else '')
    return {
        'backend': getattr(settings, 'EMAIL_BACKEND', ''),
        'host': getattr(settings, 'EMAIL_HOST', ''),
        'port': getattr(settings, 'EMAIL_PORT', None),
        'use_ssl': bool(getattr(settings, 'EMAIL_USE_SSL', False)),
        'use_tls': bool(getattr(settings, 'EMAIL_USE_TLS', False)),
        'user': masked,
        'password_set': bool(getattr(settings, 'EMAIL_HOST_PASSWORD', '')),
        'from_email': getattr(settings, 'DEFAULT_FROM_EMAIL', ''),
        'timeout': getattr(settings, 'EMAIL_TIMEOUT', None),
    }


def _stage(name, ok, detail):
    return {'stage': name, 'ok': ok, 'detail': detail}


def _smtp_hint(exc):
    """A plain-language reason for the most common SMTP failures."""
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return 'The server refused the username or password. Check EMAIL_HOST_USER and EMAIL_HOST_PASSWORD (cPanel mailbox).'
    if isinstance(exc, smtplib.SMTPSenderRefused):
        return 'The server refused the From address. DEFAULT_FROM_EMAIL must be a mailbox on the same domain as the login.'
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return 'The server refused the recipient address.'
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return 'Timed out. The port may be blocked by the host, or the server is not answering.'
    if isinstance(exc, ssl.SSLError):
        return 'The secure connection failed. Check that the port matches EMAIL_USE_SSL / EMAIL_USE_TLS (465 = SSL, 587 = TLS) and that the certificate matches EMAIL_HOST.'
    if isinstance(exc, ConnectionRefusedError):
        return 'Connection refused: wrong port, or the mail server is not running.'
    return f'{type(exc).__name__}: {exc}'


def run_checks(to=None):
    """Runs every stage until one fails. With `to`, also sends a real message. Returns {ok, config, stages}."""
    cfg = config_summary()
    stages = []

    def finish():
        return {'ok': all(s['ok'] for s in stages), 'config': cfg, 'stages': stages}

    if not cfg['backend'].endswith('smtp.EmailBackend'):
        stages.append(_stage('config', False, f'The email backend is "{cfg["backend"].rsplit(".", 2)[-2:]}", not SMTP, so nothing real is sent. Set EMAIL_BACKEND to the SMTP backend.'))
        return finish()
    missing = [n for n, ok in (('EMAIL_HOST', cfg['host']), ('EMAIL_HOST_USER', cfg['user']), ('EMAIL_HOST_PASSWORD', cfg['password_set'])) if not ok]
    if missing:
        stages.append(_stage('config', False, f'Missing: {", ".join(missing)}.'))
        return finish()
    stages.append(_stage('config', True, f'{cfg["host"]}:{cfg["port"]} as {cfg["user"]}, from {cfg["from_email"]}'))

    host, port, timeout = cfg['host'], int(cfg['port'] or 587), cfg['timeout'] or 10
    try:
        socket.getaddrinfo(host, port)
        stages.append(_stage('dns', True, f'{host} resolves'))
    except OSError as exc:
        stages.append(_stage('dns', False, f'Cannot find {host}: {exc}. Check EMAIL_HOST spelling and the server DNS.'))
        return finish()
    try:
        socket.create_connection((host, port), timeout=timeout).close()
        stages.append(_stage('connect', True, f'port {port} is open'))
    except Exception as exc:  # noqa: BLE001 - every failure is reported to the operator
        stages.append(_stage('connect', False, _smtp_hint(exc)))
        return finish()

    client = None
    try:
        if cfg['use_ssl']:
            client = smtplib.SMTP_SSL(host, port, timeout=timeout, context=ssl.create_default_context())
            stages.append(_stage('tls', True, 'secure connection (SSL) established'))
        else:
            client = smtplib.SMTP(host, port, timeout=timeout)
            client.ehlo()
            if cfg['use_tls']:
                client.starttls(context=ssl.create_default_context())
                client.ehlo()
                stages.append(_stage('tls', True, 'secure connection (STARTTLS) established'))
            else:
                stages.append(_stage('tls', True, 'no encryption requested (not recommended)'))
    except Exception as exc:  # noqa: BLE001
        stages.append(_stage('tls', False, _smtp_hint(exc)))
        return finish()
    try:
        client.login(settings.EMAIL_HOST_USER, settings.EMAIL_HOST_PASSWORD)
        stages.append(_stage('login', True, 'the server accepted the username and password'))
    except Exception as exc:  # noqa: BLE001
        stages.append(_stage('login', False, _smtp_hint(exc)))
        return finish()
    finally:
        try:
            client.quit()
        except Exception:  # noqa: BLE001
            pass

    if to:
        try:
            message = EmailMessage('Kaksha test email',
                                   'This is a test from your Kaksha server. If you can read it, email delivery is working.\n\n'
                                   'Check that it did not land in spam, and look at the message headers for SPF, DKIM and DMARC.',
                                   cfg['from_email'], [to], connection=get_connection(fail_silently=False))
            message.send()
            stages.append(_stage('send', True, f'handed to the mail server for {to}. Now check the inbox (and spam).'))
        except Exception as exc:  # noqa: BLE001
            stages.append(_stage('send', False, _smtp_hint(exc)))
    return finish()
