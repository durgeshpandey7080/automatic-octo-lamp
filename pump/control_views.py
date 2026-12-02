from django import forms
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import IntegrityError, OperationalError, transaction
from django.http import HttpResponseForbidden
from django.shortcuts import render, redirect
from django.utils import timezone
from .models import BusinessDayClose, StaffAccess, AuditEvent
from .day_close import transition, review_data
from .access import can_manage, role_for


class CloseForm(forms.Form):
    date = forms.DateField(widget=forms.DateInput(attrs={'type': 'date'}))
    reason = forms.CharField(required=False, max_length=500, widget=forms.Textarea(attrs={'rows': 2}),
        help_text='Required for owner self-review, closing with unresolved exceptions, or reopening.')


@login_required
def day_close(request):
    form = CloseForm(request.POST or request.GET or {'date': timezone.localdate()})
    context = {'page_name': 'Approve daily close', 'form': form, 'can_review': can_manage(request.user),
        'can_close': request.user.is_superuser}
    if form.is_valid():
        date = form.cleaned_data['date']
        if request.method == 'POST':
            try:
                transition(date, request.POST.get('action'), request.user, form.cleaned_data['reason'])
            except ValidationError as exc:
                form.add_error(None, '; '.join(exc.messages))
            except IntegrityError:
                form.add_error(None, 'The day changed or is locked. Refresh and review its status.')
            except OperationalError:
                form.add_error(None, 'Another entry may be saving. Refresh and retry after it finishes; no closing was completed by this request.')
            else:
                messages.success(request, 'Daily closing status updated. No differences were erased.')
                from django.urls import reverse
                return redirect(reverse('day_close') + '?date=' + date.isoformat())
        if date <= timezone.localdate():
            report, issues, snapshot, digest = review_data(date)
            day = BusinessDayClose.objects.filter(date=date).first()
            context.update(day=day, report=report, issues=issues, current_snapshot=snapshot,
                changed=bool(day and day.fingerprint and day.fingerprint != digest),
                history=AuditEvent.objects.filter(model_name='pump.BusinessDayClose', object_id=day.pk).select_related('actor').order_by('-pk') if day else [])
        else:
            form.add_error('date', 'Choose today or a past business date.')
    return render(request, 'pump/day_close.html', context)


class AccessForm(forms.Form):
    user = forms.ModelChoiceField(queryset=get_user_model().objects.filter(is_superuser=False, is_active=True).order_by('username'))
    role = forms.ChoiceField(choices=StaffAccess._meta.get_field('role').choices, label='Staff Role')
    organisation = forms.ChoiceField(choices=StaffAccess.ORGANISATION_CHOICES, required=False, initial='station1', label='Assigned Organisation')
    active = forms.BooleanField(required=False, initial=True, label='Allow this user to access the assigned station')

    def clean_organisation(self):
        org = self.cleaned_data.get('organisation')
        if not org:
            from django.conf import settings
            return getattr(settings, 'STATION_CODE', 'station1')
        return org


class CreateStaffUserForm(forms.Form):
    username = forms.CharField(max_length=150, required=True, label='New Username')
    password = forms.CharField(widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}), required=True, min_length=1, label='Default / Initial Password', help_text='Superadmin can set any password format or length.')
    role = forms.ChoiceField(choices=StaffAccess._meta.get_field('role').choices, label='Staff Role')
    organisation = forms.ChoiceField(choices=StaffAccess.ORGANISATION_CHOICES, initial='station1', label='Assigned Organisation')
    must_change_password = forms.BooleanField(required=False, initial=True, label='Require password change on first login')

    def clean_username(self):
        name = self.cleaned_data['username'].strip()
        if get_user_model().objects.filter(username=name).exists():
            raise forms.ValidationError(f"Username '{name}' already exists.")
        return name


class ResetStaffPasswordForm(forms.Form):
    user = forms.ModelChoiceField(queryset=get_user_model().objects.filter(is_superuser=False, is_active=True).order_by('username'), label='Staff User')
    new_password = forms.CharField(widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}), required=True, min_length=1, label='New Default Password', help_text='Superadmin can set any password without restriction.')
    must_change_password = forms.BooleanField(required=False, initial=True, label='Require password change on next login')


class FirstLoginPasswordChangeForm(forms.Form):
    new_password = forms.CharField(widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}), required=True, min_length=4, label='New Personal Password')
    confirm_password = forms.CharField(widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}), required=True, min_length=4, label='Confirm New Password')

    def clean(self):
        cleaned_data = super().clean()
        p1 = cleaned_data.get('new_password')
        p2 = cleaned_data.get('confirm_password')
        if p1 and p2 and p1 != p2:
            raise forms.ValidationError('The two password fields did not match. Please re-enter.')
        return cleaned_data


@login_required
def change_password(request):
    if request.user.is_superuser:
        return redirect('owner_dashboard')

    access = getattr(request.user, 'station_access', None)
    from django.conf import settings
    assigned = access.organisation if access else 'station1'
    target_url = 'entry' if assigned == settings.STATION_CODE else 'organisations'

    # If the user is not required to change password, send to assigned station
    if not access or not access.must_change_password:
        return redirect(target_url)

    form = FirstLoginPasswordChangeForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        new_pwd = form.cleaned_data['new_password']
        request.user.set_password(new_pwd)
        request.user.save()
        from django.contrib.auth import update_session_auth_hash
        update_session_auth_hash(request, request.user)

        access.must_change_password = False
        access.save(update_fields=['must_change_password'])

        AuditEvent.objects.create(
            actor=request.user,
            model_name='pump.StaffAccess',
            object_id=access.pk,
            action='FIRST_LOGIN_PASSWORD_CHANGE',
            reason=f'User {request.user.username} successfully updated their default password on initial login.',
            before={'must_change_password': True},
            after={'must_change_password': False, 'username': request.user.username}
        )
        messages.success(request, 'Your personal password has been saved successfully! Welcome to your station.')
        return redirect(target_url)

    return render(request, 'pump/change_password.html', {
        'page_name': 'Change Default Password',
        'form': form,
        'access': access,
    })


@login_required
def staff_access(request):
    if not request.user.is_superuser:
        return HttpResponseForbidden('Only the owner administrator can assign station roles.')

    create_form = CreateStaffUserForm()
    update_form = AccessForm()
    reset_form = ResetStaffPasswordForm()

    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'create_user':
            create_form = CreateStaffUserForm(request.POST)
            if create_form.is_valid():
                with transaction.atomic():
                    username = create_form.cleaned_data['username']
                    password = create_form.cleaned_data['password']
                    role = create_form.cleaned_data['role']
                    org = create_form.cleaned_data['organisation']
                    force_change = create_form.cleaned_data.get('must_change_password', True)

                    user = get_user_model().objects.create_user(
                        username=username,
                        password=password,
                        is_staff=(role == 'MANAGER'),
                    )
                    access = StaffAccess.objects.create(
                        user=user,
                        role=role,
                        organisation=org,
                        must_change_password=force_change,
                        active=True,
                    )
                    AuditEvent.objects.create(
                        actor=request.user,
                        model_name='pump.StaffAccess',
                        object_id=access.pk,
                        action='CREATE_STAFF_USER',
                        reason=f'Owner created user {username} assigned to {access.get_organisation_display()} (first-login change={force_change})',
                        before={},
                        after={'username': username, 'role': role, 'organisation': org, 'must_change_password': force_change}
                    )
                messages.success(request, f"User '{username}' created successfully with default password and assigned exclusively to {access.get_organisation_display()}.")
                return redirect('staff_access')
        elif action == 'reset_password':
            reset_form = ResetStaffPasswordForm(request.POST)
            if reset_form.is_valid():
                with transaction.atomic():
                    target_user = reset_form.cleaned_data['user']
                    new_pwd = reset_form.cleaned_data['new_password']
                    force_change = reset_form.cleaned_data.get('must_change_password', True)

                    target_user.set_password(new_pwd)
                    target_user.save(update_fields=['password'])

                    record, _ = StaffAccess.objects.get_or_create(
                        user=target_user,
                        defaults={'role': 'CASHIER', 'organisation': 'station1', 'active': True}
                    )
                    record.must_change_password = force_change
                    record.save(update_fields=['must_change_password'])

                    AuditEvent.objects.create(
                        actor=request.user,
                        model_name='pump.StaffAccess',
                        object_id=record.pk,
                        action='RESET_STAFF_PASSWORD',
                        reason=f'Owner reset default password for {target_user.username} (force_change={force_change})',
                        before={},
                        after={'username': target_user.username, 'must_change_password': force_change}
                    )
                messages.success(request, f"Default password reset successfully for '{target_user.username}'. First-login password change: {'Required' if force_change else 'Not required'}.")
                return redirect('staff_access')
        elif action == 'update_access' or not action:
            update_form = AccessForm(request.POST)
            if update_form.is_valid():
                with transaction.atomic():
                    user = update_form.cleaned_data['user']
                    role = update_form.cleaned_data['role']
                    org = update_form.cleaned_data['organisation']
                    active = update_form.cleaned_data['active']

                    record, created = StaffAccess.objects.get_or_create(
                        user=user,
                        defaults={'role': role, 'organisation': org, 'active': active}
                    )
                    before = {'role': record.role, 'organisation': record.organisation, 'active': record.active}
                    record.role = role
                    record.organisation = org
                    record.active = active
                    record.save()

                    user.is_staff = record.active and record.role == 'MANAGER'
                    user.save(update_fields=['is_staff'])

                    AuditEvent.objects.create(
                        actor=request.user,
                        model_name='pump.StaffAccess',
                        object_id=record.pk,
                        action='UPDATE_STAFF_ACCESS',
                        reason=f'Owner updated station access for {user.username}',
                        before=before,
                        after={'role': record.role, 'organisation': record.organisation, 'active': record.active, 'username': user.username}
                    )
                messages.success(request, f"Access updated for '{user.username}'. Assigned organisation: {record.get_organisation_display()}.")
                return redirect('staff_access')

    users = []
    for u in get_user_model().objects.order_by('username'):
        access = getattr(u, 'station_access', None)
        users.append({
            'username': u.username,
            'is_superuser': u.is_superuser,
            'role': 'OWNER (Full Admin)' if u.is_superuser else (access.get_role_display() if access else role_for(u)),
            'organisation': 'Both Organisations (Owner Access)' if u.is_superuser else (access.get_organisation_display() if access else 'Hamara Pump Narai (Default)'),
            'org_code': 'both' if u.is_superuser else (access.organisation if access else 'station1'),
            'must_change_password': access.must_change_password if access else False,
            'active': u.is_active and (access.active if access else True)
        })

    return render(request, 'pump/staff_access.html', {
        'page_name': 'Staff permissions',
        'create_form': create_form,
        'update_form': update_form,
        'reset_form': reset_form,
        'access_users': users,
    })
