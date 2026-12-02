from secrets import token_urlsafe
from urllib.parse import urlparse
from django.conf import settings
from django.core import signing
from django.core.cache import cache
from django.contrib.auth import login, logout, get_user_model
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.http import HttpResponseForbidden
from django.shortcuts import render, redirect
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

class PortalLoginView(LoginView):
    def dispatch(self, request, *args, **kwargs):
        ip = request.META.get('REMOTE_ADDR', '127.0.0.1')
        from .models import LoginAttemptTracker
        from django.utils import timezone
        ip_tracker = LoginAttemptTracker.objects.filter(key=f'ip_{ip}').first()
        if ip_tracker and ip_tracker.is_locked():
            wait_seconds = int((ip_tracker.locked_until - timezone.now()).total_seconds())
            wait_minutes = max(1, (wait_seconds + 59) // 60)
            return render(request, 'pump/security_locked.html', {
                'page_name': 'Access Locked',
                'wait_minutes': wait_minutes,
            })
        return super().dispatch(request, *args, **kwargs)

    def form_valid(self, form):
        user = form.get_user()
        ip = self.request.META.get('REMOTE_ADDR', '127.0.0.1')
        from .models import LoginAttemptTracker, AuditEvent, UserTwoFactor
        ip_tracker, _ = LoginAttemptTracker.objects.get_or_create(key=f'ip_{ip}')
        user_tracker, _ = LoginAttemptTracker.objects.get_or_create(key=f'user_{user.username}')
        ip_tracker.record_success()
        user_tracker.record_success()

        # Only admin has access to both organizations; non-admins are directed to assigned organization
        if user.is_superuser:
            success_url = '/owner/'
        else:
            access = getattr(user, 'station_access', None)
            assigned = access.organisation if access else 'station1'
            success_url = '/' if assigned == settings.STATION_CODE else '/organisations/'

        two_factor = UserTwoFactor.objects.filter(user=user, is_enabled=True).first()
        if two_factor:
            self.request.session['pre_2fa_user_id'] = user.pk
            self.request.session['pre_2fa_next'] = success_url
            return redirect('two_factor_verify')

        self.request.session['is_2fa_verified'] = False
        AuditEvent.objects.create(
            action='LOGIN_SUCCESS',
            model_name='auth.User',
            object_id=user.pk,
            reason='Successful password login',
            before={},
            after={'ip': ip},
            actor=user,
        )
        return super().form_valid(form)

    def form_invalid(self, form):
        ip = self.request.META.get('REMOTE_ADDR', '127.0.0.1')
        username = form.data.get('username') or 'unknown'
        from .models import LoginAttemptTracker
        ip_tracker, _ = LoginAttemptTracker.objects.get_or_create(key=f'ip_{ip}')
        user_tracker, _ = LoginAttemptTracker.objects.get_or_create(key=f'user_{username}')
        ip_tracker.record_failure(max_attempts=5, lockout_minutes=15)
        user_tracker.record_failure(max_attempts=5, lockout_minutes=15)
        return super().form_invalid(form)

    def get_success_url(self):
        user = self.request.user
        if user.is_superuser:
            return '/owner/'
        access = getattr(user, 'station_access', None)
        if access and access.must_change_password:
            return '/change-password/'
        assigned = access.organisation if access else 'station1'
        return '/' if assigned == settings.STATION_CODE else '/organisations/'

class PortalMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response
    def __call__(self, request):
        if (
            settings.STATION_CODE != 'station1'
            and not request.user.is_authenticated
            and request.path_info not in ['/sso/consume/', '/sso/logout/', '/owner-summary/']
            and not request.path_info.startswith('/api/')
            and not request.path_info.startswith('/static/')
            and '/static/' not in request.path_info
            and '/static/' not in getattr(request, 'path', '')
        ):
            return redirect(settings.PORTAL_URL + '/login/')
        return self.get_response(request)

def get_target_action(request, raw_url):
    """
    Ensure the target SSO consume URL matches the exact host & scheme the browser is currently visiting.
    This prevents hardcoded IP redirects (e.g. 192.168.1.27) when accessing from 127.0.0.1, localhost, or LAN.
    """
    parsed = urlparse(raw_url)
    current_host = request.get_host() if hasattr(request, 'get_host') else None
    scheme = request.scheme if hasattr(request, 'scheme') else 'http'
    path = (parsed.path.rstrip('/') + '/sso/consume/').replace('//', '/')
    if not path.startswith('/'):
        path = '/' + path
    if current_host and current_host != 'testserver':
        return f"{scheme}://{current_host}{path}"
    base = raw_url.rstrip('/')
    return f"{base}/sso/consume/"


def get_target_logout_action(request, target_station):
    current_host = request.get_host() if hasattr(request, 'get_host') else None
    scheme = request.scheme if hasattr(request, 'scheme') else 'http'
    path = '/station2/sso/logout/' if target_station == 'station2' else '/sso/logout/'
    if current_host and current_host != 'testserver':
        return f"{scheme}://{current_host}{path}"
    target_url = settings.PORTAL_URL + ('/station2/' if target_station == 'station2' else '/')
    return target_url + 'sso/logout/'


@login_required
def organisations(request):
    if not request.user.is_superuser:
        access = getattr(request.user, 'station_access', None)
        target = access.organisation if access else 'station1'
        if target == settings.STATION_CODE:
            return redirect('entry')
        choice = next((s for s in settings.STATION_LINKS if s['code'] == target), None)
        if choice:
            ticket = signing.dumps({
                'username': request.user.username,
                'station': target,
                'is_superuser': False,
                'role': access.role if access else 'CASHIER',
                'is_staff': request.user.is_staff,
                'password_hash': request.user.password,
                'nonce': token_urlsafe(32),
                'language': getattr(request, 'LANGUAGE_CODE', 'en'),
            }, salt='organisation-login')
            return render(request, 'pump/organisation_transfer.html', {
                'ticket': ticket,
                'action': get_target_action(request, choice.get('url', ''))
            })
        return redirect('entry')

    if settings.STATION_CODE != 'station1':
        return redirect(settings.PORTAL_URL + '/organisations/')
    return render(request, 'pump/organisations.html', {'choices': settings.STATION_LINKS, 'page_name': 'Choose organisation'})

@login_required
@require_POST
def select_organisation(request):
    choice = next((s for s in settings.STATION_LINKS if s['code'] == request.POST.get('organisation')), None)
    if not choice:
        return HttpResponseForbidden('Unknown organisation.')
    if choice['code'] == settings.STATION_CODE:
        return redirect('entry')
    # Multi-organisation switching is strictly limited to superuser owner administrator
    if not request.user.is_superuser:
        return HttpResponseForbidden('Organisation switching is strictly reserved for the owner administrator.')
    ticket = signing.dumps({
        'username': request.user.username,
        'station': choice['code'],
        'is_superuser': True,
        'nonce': token_urlsafe(32),
        'language': request.LANGUAGE_CODE
    }, salt='organisation-login')
    return render(request, 'pump/organisation_transfer.html', {'ticket': ticket,
        'action': get_target_action(request, choice.get('url', ''))})

@csrf_exempt
@require_POST
def consume_ticket(request):
    try:
        payload = signing.loads(request.POST.get('ticket', ''), salt='organisation-login', max_age=30)
        if payload['station'] != settings.STATION_CODE:
            raise ValueError()
        if not cache.add('sso:' + payload['nonce'], True, timeout=60):
            raise ValueError()
        User = get_user_model()
        if payload.get('is_superuser', False):
            user = User.objects.get(username=payload['username'], is_active=True, is_superuser=True)
        else:
            user = User.objects.filter(username=payload['username'], is_active=True).first()
            if not user and 'password_hash' in payload:
                user = User.objects.create(
                    username=payload['username'],
                    password=payload['password_hash'],
                    is_staff=payload.get('is_staff', False),
                    is_active=True
                )
            if user:
                from .models import StaffAccess
                access, _ = StaffAccess.objects.get_or_create(user=user)
                access.role = payload.get('role', access.role)
                access.organisation = payload['station']
                access.active = True
                access.save()
    except (signing.BadSignature, ValueError, KeyError, get_user_model().DoesNotExist):
        return HttpResponseForbidden('Organisation sign-in expired. Choose the organisation again.')
    login(request, user, backend='django.contrib.auth.backends.ModelBackend')
    from .interface_language import language_cookie
    code = payload.get('language', 'en')
    return language_cookie(redirect('entry'), code if code in {'en', 'hi'} else 'en', request)


@require_POST
def portal_logout(request):
    if not request.user.is_authenticated:
        return redirect(settings.PORTAL_URL + '/login/')
    username = request.user.username
    target = 'station2' if settings.STATION_CODE == 'station1' else 'station1'
    ticket = signing.dumps({'username':username, 'station':target}, salt='organisation-logout')
    logout(request)
    return render(request, 'pump/organisation_transfer.html', {'ticket':ticket,
        'action': get_target_logout_action(request, target)})

@csrf_exempt
@require_POST
def consume_logout(request):
    try:
        payload = signing.loads(request.POST.get('ticket',''), salt='organisation-logout', max_age=30)
        if payload['station'] != settings.STATION_CODE:
            raise ValueError()
    except (signing.BadSignature, ValueError, KeyError):
        return HttpResponseForbidden('Sign-out expired. Please sign out again.')
    if request.user.is_authenticated and request.user.username == payload['username']:
        logout(request)
    return redirect(settings.PORTAL_URL + '/login/')
