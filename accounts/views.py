from datetime import timedelta

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import PasswordChangeView
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.utils import timezone

from club import services
from club.models import Booking, Membership, TrainingSession
from club.selectors import sessions_queryset
from reports.services import trainer_stats

from .forms import ProfileForm, RegisterForm
from .models import User


def register(request):
    if request.user.is_authenticated:
        return redirect('accounts:cabinet')
    form = RegisterForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        user = form.save()
        login(request, user)
        messages.success(request, 'Регистрация прошла успешно. Оформите абонемент, чтобы записываться на занятия.')
        return redirect('club:plan_list')
    return render(request, 'accounts/register.html', {'form': form})


@login_required
def profile(request):
    form = ProfileForm(request.POST or None, request.FILES or None, instance=request.user)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Профиль сохранён.')
        return redirect('accounts:profile')
    return render(request, 'accounts/profile.html', {'form': form})


class PasswordChange(PasswordChangeView):
    template_name = 'club/form.html'
    success_url = reverse_lazy('accounts:profile')
    extra_context = {'title': 'Смена пароля'}

    def form_valid(self, form):
        messages.success(self.request, 'Пароль изменён.')
        return super().form_valid(form)


@login_required
def cabinet(request):
    """Личный кабинет: содержимое зависит от роли пользователя."""
    user = request.user
    if user.is_manager:
        return _manager_cabinet(request)
    if user.is_trainer and hasattr(user, 'trainer'):
        return _trainer_cabinet(request)
    return _client_cabinet(request)


def _client_cabinet(request):
    user = request.user
    for m in user.memberships.filter(status__in=[Membership.Status.ACTIVE, Membership.Status.FROZEN]):
        services.refresh_membership(m)
    now = timezone.now()
    bookings = user.bookings.select_related('session__workout_type', 'session__trainer__user',
                                            'session__hall')
    stats = user.bookings.aggregate(
        attended=Count('id', filter=Q(status=Booking.Status.ATTENDED)),
        missed=Count('id', filter=Q(status=Booking.Status.MISSED)),
        month=Count('id', filter=Q(status=Booking.Status.ATTENDED,
                                   session__start_at__gte=now - timedelta(days=30))),
    )
    return render(request, 'accounts/cabinet_client.html', {
        'membership': user.memberships.open().select_related('plan').first(),
        'upcoming': bookings.filter(status=Booking.Status.BOOKED, session__start_at__gte=now)
                            .order_by('session__start_at'),
        'recent': bookings.exclude(status=Booking.Status.BOOKED)[:10],
        'stats': stats,
        'favorites': user.favorites.select_related('workout_type'),
        'notifications': user.notifications.filter(is_read=False)[:5],
    })


def _trainer_cabinet(request):
    trainer = request.user.trainer
    now = timezone.now()
    today = timezone.localdate()
    my_sessions = sessions_queryset().filter(trainer=trainer)
    return render(request, 'accounts/cabinet_trainer.html', {
        'trainer': trainer,
        'upcoming': my_sessions.upcoming()[:15],
        'to_mark': my_sessions.filter(status=TrainingSession.Status.SCHEDULED, start_at__lt=now)
                              .order_by('-start_at'),
        'stats': trainer_stats(today - timedelta(days=30), today, trainer=trainer).first(),
        'notifications': request.user.notifications.filter(is_read=False)[:5],
    })


def _manager_cabinet(request):
    now = timezone.now()
    today = timezone.localdate()
    return render(request, 'accounts/cabinet_manager.html', {
        'pending': Membership.objects.filter(status=Membership.Status.PENDING)
                                     .select_related('client', 'plan').order_by('created_at'),
        'today': sessions_queryset().filter(start_at__date=today).exclude(
            status=TrainingSession.Status.CANCELLED),
        'unmarked': sessions_queryset().filter(status=TrainingSession.Status.SCHEDULED,
                                               start_at__lt=now - timedelta(hours=3)).count(),
        'counts': {
            'clients': User.objects.filter(role=User.Role.CLIENT).count(),
            'active': Membership.objects.filter(status=Membership.Status.ACTIVE).count(),
            'week_visits': Booking.objects.filter(status=Booking.Status.ATTENDED,
                                                  session__start_at__gte=now - timedelta(days=7)).count(),
        },
        'notifications': request.user.notifications.filter(is_read=False)[:5],
    })


@login_required
def my_bookings(request):
    qs = request.user.bookings.select_related('session__workout_type', 'session__trainer__user',
                                              'session__hall')
    status = request.GET.get('status')
    if status in Booking.Status.values:
        qs = qs.filter(status=status)
    return render(request, 'accounts/my_bookings.html', {
        'page': Paginator(qs, 15).get_page(request.GET.get('page')),
        'status': status, 'statuses': Booking.Status.choices,
        'memberships': request.user.memberships.select_related('plan'),
    })
