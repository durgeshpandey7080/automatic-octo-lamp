import time
from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login as auth_login, authenticate
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.http import HttpResponseForbidden, HttpResponseRedirect
from django.shortcuts import render, redirect, get_object_or_404
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from .models import UserTwoFactor, LoginAttemptTracker, AuditEvent
from .totp import (
    generate_totp_secret, get_totp_code, verify_totp_code,
    generate_backup_codes, verify_and_consume_backup_code, get_totp_uri,
    get_totp_qr_svg
)


class TwoFactorVerifyForm(forms.Form):
    code = forms.CharField(
        max_length=16,
        required=True,
        widget=forms.TextInput(attrs={
            'autocomplete': 'one-time-code',
            'autofocus': True,
            'placeholder': '6-digit code or 8-char backup code',
            'style': 'text-align:center;font-size:1.3rem;letter-spacing:0.2em;font-weight:700',
        })
    )


class TwoFactorDisableForm(forms.Form):
    password = forms.CharField(
        widget=forms.PasswordInput(attrs={'placeholder': 'Confirm your account password'}),
        required=True,
    )
    code = forms.CharField(
        max_length=8,
        required=True,
        widget=forms.TextInput(attrs={'placeholder': 'Current 6-digit app code'}),
    )


def two_factor_verify(request):
    """Challenge view: authenticates the second factor (TOTP or backup code)."""
    user_id = request.session.get('pre_2fa_user_id')
    if not user_id:
        return redirect('login')

    user = get_object_or_404(User, pk=user_id)
    two_factor = getattr(user, 'two_factor', None)
    if not two_factor or not two_factor.is_enabled:
        # User does not have 2FA enabled, log in immediately
        auth_login(request, user)
        request.session['is_2fa_verified'] = True
        request.session.pop('pre_2fa_user_id', None)
        return redirect('/owner/' if user.is_superuser else 'organisations')

    ip = request.META.get('REMOTE_ADDR', '127.0.0.1')
    tracker, _ = LoginAttemptTracker.objects.get_or_create(key=f'2fa_{user.username}_{ip}')
    if tracker.is_locked():
        wait_seconds = int((tracker.locked_until - timezone.now()).total_seconds())
        wait_minutes = max(1, (wait_seconds + 59) // 60)
        return render(request, 'pump/security_locked.html', {
            'page_name': 'Account Locked',
            'wait_minutes': wait_minutes,
        })

    form = TwoFactorVerifyForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        raw_code = form.cleaned_data['code'].strip().replace(' ', '')
        is_valid = False
        is_backup = False

        if len(raw_code) == 6 and raw_code.isdigit():
            is_valid = verify_totp_code(two_factor.secret, raw_code)
        elif len(raw_code) == 8:
            is_valid = verify_and_consume_backup_code(two_factor.backup_codes, raw_code)
            if is_valid:
                is_backup = True
                two_factor.save()

        if is_valid:
            tracker.record_success()
            auth_login(request, user)
            request.session['is_2fa_verified'] = True
            request.session.pop('pre_2fa_user_id', None)
            two_factor.last_verified_at = timezone.now()
            two_factor.save()

            AuditEvent.objects.create(
                action='LOGIN_2FA_SUCCESS',
                model_name='auth.User',
                object_id=user.pk,
                reason=f'Successful 2FA verification (Method: {"Backup Code" if is_backup else "TOTP Token"})',
                before={},
                after={'method': 'backup' if is_backup else 'totp', 'ip': ip},
                actor=user,
            )

            messages.success(request, f'Welcome back, {user.username}. Two-factor authentication verified.')
            next_url = request.session.pop('pre_2fa_next', None)
            if next_url:
                return redirect(next_url)
            return redirect('/owner/' if user.is_superuser else 'organisations')
        else:
            tracker.record_failure(max_attempts=5, lockout_minutes=15)
            AuditEvent.objects.create(
                action='LOGIN_2FA_FAILED',
                model_name='auth.User',
                object_id=user.pk,
                reason=f'Failed 2FA code attempt from IP {ip}',
                before={},
                after={'ip': ip, 'failed_attempts': tracker.failed_attempts},
                actor=user,
            )
            form.add_error('code', 'Invalid 6-digit verification code or invalid recovery code.')

    return render(request, 'pump/security_2fa_verify.html', {
        'page_name': 'Two-Factor Verification',
        'user': user,
        'form': form,
    })


@login_required
def two_factor_setup(request):
    """Enables TOTP two-factor authentication for the logged-in user."""
    user = request.user
    two_factor, _ = UserTwoFactor.objects.get_or_create(user=user)

    if two_factor.is_enabled:
        return render(request, 'pump/security_2fa_status.html', {
            'page_name': 'Two-Factor Security',
            'two_factor': two_factor,
        })

    # Generate or retrieve pending secret
    if not two_factor.secret:
        two_factor.secret = generate_totp_secret()
        two_factor.save()

    totp_uri = get_totp_uri(two_factor.secret, user.username, issuer='HPCL Pump')
    qr_svg = get_totp_qr_svg(two_factor.secret, user.username, issuer='HPCL Pump', size=200)
    formatted_secret = ' '.join(two_factor.secret[i:i+4] for i in range(0, len(two_factor.secret), 4))
    form = TwoFactorVerifyForm(request.POST or None)

    if request.method == 'POST' and form.is_valid():
        code = form.cleaned_data['code'].strip().replace(' ', '').replace('-', '')
        if verify_totp_code(two_factor.secret, code):
            plain_codes, hashed_dict = generate_backup_codes(count=8)
            two_factor.is_enabled = True
            two_factor.backup_codes = hashed_dict
            two_factor.last_verified_at = timezone.now()
            two_factor.save()

            request.session['is_2fa_verified'] = True

            AuditEvent.objects.create(
                action='ENABLE_2FA',
                model_name='auth.User',
                object_id=user.pk,
                reason='Owner / Staff enabled Two-Factor Authentication (TOTP)',
                before={'is_enabled': False},
                after={'is_enabled': True},
                actor=user,
            )

            return render(request, 'pump/security_2fa_backup_codes.html', {
                'page_name': 'Emergency Backup Codes',
                'backup_codes': plain_codes,
            })
        else:
            form.add_error('code', 'Verification code was incorrect or expired. Check your device clock and try again.')

    return render(request, 'pump/security_2fa_setup.html', {
        'page_name': 'Set up Two-Factor Authentication',
        'secret': two_factor.secret,
        'formatted_secret': formatted_secret,
        'qr_svg': qr_svg,
        'totp_uri': totp_uri,
        'form': form,
    })


@login_required
def two_factor_disable(request):
    """Disables TOTP two-factor authentication with password re-check."""
    user = request.user
    two_factor = getattr(user, 'two_factor', None)
    if not two_factor or not two_factor.is_enabled:
        messages.info(request, 'Two-factor authentication is not currently active.')
        return redirect('owner_dashboard' if user.is_superuser else 'entry')

    form = TwoFactorDisableForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        password = form.cleaned_data['password']
        code = form.cleaned_data['code'].strip()

        if not user.check_password(password):
            form.add_error('password', 'Incorrect account password.')
        elif not verify_totp_code(two_factor.secret, code):
            form.add_error('code', 'Invalid 6-digit code.')
        else:
            two_factor.is_enabled = False
            two_factor.secret = ''
            two_factor.backup_codes = {}
            two_factor.save()
            request.session.pop('is_2fa_verified', None)

            AuditEvent.objects.create(
                action='DISABLE_2FA',
                model_name='auth.User',
                object_id=user.pk,
                reason='User disabled Two-Factor Authentication',
                before={'is_enabled': True},
                after={'is_enabled': False},
                actor=user,
            )

            messages.warning(request, 'Two-factor authentication has been disabled for your account.')
            return redirect('owner_dashboard' if user.is_superuser else 'entry')

    return render(request, 'pump/ledger_form.html', {
        'page_name': 'Disable Two-Factor Authentication',
        'title': 'Disable Two-Factor Authentication',
        'description': 'Disabling 2FA reduces account security. Re-enter your password and current authenticator code.',
        'guidance': 'Once disabled, you can log in with only your password until re-enabled.',
        'back_url': 'owner_dashboard' if user.is_superuser else 'entry',
        'form': form,
        'button': 'Disable 2FA',
    })
