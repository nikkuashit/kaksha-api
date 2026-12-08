"""Small request middleware."""
from django.urls import Resolver404, resolve


class AcceptMissingTrailingSlashMiddleware:
    """Let write requests (POST/PUT/PATCH/DELETE) reach the view when the client forgot the trailing slash.

    Django's APPEND_SLASH can only redirect, which drops the body of a POST (and raises RuntimeError in
    DEBUG). When ``/x/y`` does not resolve but ``/x/y/`` does, serve ``/x/y/`` directly. GET/HEAD keep the
    normal redirect behaviour.
    """
    UNSAFE = {'POST', 'PUT', 'PATCH', 'DELETE'}

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path_info
        if request.method in self.UNSAFE and path and not path.endswith('/'):
            try:
                resolve(path)
            except Resolver404:
                try:
                    resolve(path + '/')
                except Resolver404:
                    pass
                else:
                    request.path_info = path + '/'
                    request.path = request.path + '/'
        return self.get_response(request)
