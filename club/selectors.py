"""Запросы на чтение (ORM), используемые в нескольких представлениях."""
from datetime import timedelta

from django.db.models import Avg, Count, Exists, OuterRef, Q
from django.utils import timezone

from accounts.models import Trainer, User

from .models import Booking, Membership, TrainingSession


def sessions_queryset():
    return TrainingSession.objects.select_related(
        'workout_type', 'hall', 'trainer__user').with_load()


def filter_sessions(data, user):
    """Фильтрация расписания по нескольким параметрам одновременно."""
    qs = sessions_queryset()
    today = timezone.localdate()
    date_from = data.get('date_from') or today
    date_to = data.get('date_to') or (date_from + timedelta(days=13))
    qs = qs.filter(start_at__date__gte=date_from, start_at__date__lte=date_to)

    if data.get('q'):
        q = data['q'].strip()
        qs = qs.filter(Q(workout_type__name__icontains=q) | Q(note__icontains=q)
                       | Q(trainer__user__last_name__icontains=q)
                       | Q(trainer__user__first_name__icontains=q)
                       | Q(hall__name__icontains=q))
    for field in ('workout_type', 'trainer', 'hall'):
        if data.get(field):
            qs = qs.filter(**{field: data[field]})
    if data.get('status'):
        qs = qs.filter(status=data['status'])
    else:
        qs = qs.exclude(status=TrainingSession.Status.CANCELLED)
    if data.get('free_only'):
        qs = qs.filter(free_places__gt=0, status=TrainingSession.Status.SCHEDULED)
    if data.get('favorites') and user.is_authenticated:
        qs = qs.filter(workout_type__favorited_by__client=user)
    if user.is_authenticated and user.is_client:
        # отметка «я записан» — подзапрос EXISTS по записям текущего клиента
        qs = qs.annotate(is_mine=Exists(Booking.objects.filter(
            session=OuterRef('pk'), client=user, status__in=Booking.TAKEN_STATUSES)))
    return qs.order_by('start_at'), date_from, date_to


def trainers_with_rating():
    return Trainer.objects.select_related('user').prefetch_related('specializations').annotate(
        rating=Avg('reviews__rating'),
        reviews_count=Count('reviews', distinct=True),
    )


def clients_queryset():
    """Клиенты с количеством посещений и признаком действующего абонемента."""
    return User.objects.filter(role=User.Role.CLIENT).annotate(
        visits=Count('bookings', filter=Q(bookings__status=Booking.Status.ATTENDED), distinct=True),
        has_active=Exists(Membership.objects.filter(client=OuterRef('pk'),
                                                    status=Membership.Status.ACTIVE)),
        has_pending=Exists(Membership.objects.filter(client=OuterRef('pk'),
                                                     status=Membership.Status.PENDING)),
    )
