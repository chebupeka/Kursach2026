"""Статистика и отчёты клуба. Все расчёты выполняются средствами ORM (annotate/aggregate/F/Q)."""
from django.db.models import (Avg, Count, ExpressionWrapper, F, FloatField, OuterRef, Q, Subquery,
                              Sum)
from django.db.models.functions import ExtractHour, ExtractIsoWeekDay, NullIf, TruncMonth

from accounts.models import Trainer, User
from club.models import Booking, Membership, Review, TrainingSession

WEEKDAYS = ['', 'Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс']


def revenue(date_from, date_to):
    """Выручка по оплаченным абонементам за период: итог, по тарифам и по месяцам."""
    paid = Membership.objects.filter(paid_at__date__gte=date_from, paid_at__date__lte=date_to) \
        .exclude(status=Membership.Status.CANCELLED)
    totals = paid.aggregate(total=Sum('price'), count=Count('id'), avg=Avg('price'))
    by_plan = paid.values('plan__name').annotate(count=Count('id'), total=Sum('price')) \
        .order_by('-total')
    by_month = paid.annotate(month=TruncMonth('paid_at')).values('month') \
        .annotate(count=Count('id'), total=Sum('price')).order_by('month')
    return {'totals': totals, 'by_plan': list(by_plan), 'by_month': list(by_month)}


def trainer_stats(date_from, date_to, trainer=None):
    """Нагрузка тренеров: проведённые занятия, посещения, неявки, % явки, средняя оценка."""
    period = Q(sessions__start_at__date__gte=date_from, sessions__start_at__date__lte=date_to)
    rating = Review.objects.filter(trainer=OuterRef('pk')).values('trainer') \
        .annotate(a=Avg('rating')).values('a')
    qs = Trainer.objects.select_related('user').annotate(
        sessions_done=Count('sessions', filter=period & Q(sessions__status=TrainingSession.Status.COMPLETED),
                            distinct=True),
        attended=Count('sessions__bookings',
                       filter=period & Q(sessions__bookings__status=Booking.Status.ATTENDED)),
        missed=Count('sessions__bookings',
                     filter=period & Q(sessions__bookings__status=Booking.Status.MISSED)),
        rating=Subquery(rating),
    ).annotate(
        attendance_rate=ExpressionWrapper(
            F('attended') * 100.0 / NullIf(F('attended') + F('missed'), 0), output_field=FloatField()),
    ).order_by('-attended')
    if trainer is not None:
        qs = qs.filter(pk=trainer.pk)
    return qs


def workout_stats(date_from, date_to):
    """Популярность видов тренировок и заполняемость занятий."""
    sessions = TrainingSession.objects.filter(
        start_at__date__gte=date_from, start_at__date__lte=date_to) \
        .exclude(status=TrainingSession.Status.CANCELLED)
    places = {row['workout_type__name']: row for row in sessions.values('workout_type__name').annotate(
        sessions=Count('id'), places=Sum('capacity'))}
    visits = Booking.objects.filter(session__in=sessions).values('session__workout_type__name').annotate(
        taken=Count('id', filter=Q(status__in=Booking.TAKEN_STATUSES)),
        attended=Count('id', filter=Q(status=Booking.Status.ATTENDED)),
    )
    visits = {row['session__workout_type__name']: row for row in visits}
    result = []
    for name, row in places.items():
        v = visits.get(name, {})
        taken = v.get('taken', 0)
        result.append({
            'name': name,
            'sessions': row['sessions'],
            'places': row['places'],
            'taken': taken,
            'attended': v.get('attended', 0),
            'load': round(taken * 100 / row['places'], 1) if row['places'] else 0,
        })
    return sorted(result, key=lambda r: -r['taken'])


def attendance_by_weekday(date_from, date_to):
    rows = Booking.objects.filter(
        status=Booking.Status.ATTENDED,
        session__start_at__date__gte=date_from, session__start_at__date__lte=date_to,
    ).annotate(wd=ExtractIsoWeekDay('session__start_at')).values('wd').annotate(c=Count('id'))
    counts = {r['wd']: r['c'] for r in rows}
    return [{'day': WEEKDAYS[i], 'count': counts.get(i, 0)} for i in range(1, 8)]


def attendance_by_hour(date_from, date_to):
    return list(Booking.objects.filter(
        status=Booking.Status.ATTENDED,
        session__start_at__date__gte=date_from, session__start_at__date__lte=date_to,
    ).annotate(hour=ExtractHour('session__start_at')).values('hour').annotate(c=Count('id'))
        .order_by('hour'))


def top_clients(date_from, date_to, limit=10):
    period = Q(bookings__session__start_at__date__gte=date_from,
               bookings__session__start_at__date__lte=date_to)
    return User.objects.filter(role=User.Role.CLIENT).annotate(
        visits=Count('bookings', filter=period & Q(bookings__status=Booking.Status.ATTENDED)),
        missed=Count('bookings', filter=period & Q(bookings__status=Booking.Status.MISSED)),
    ).filter(visits__gt=0).order_by('-visits', 'last_name')[:limit]


def membership_status_counts():
    labels = dict(Membership.Status.choices)
    return [{'status': labels[r['status']], 'count': r['c']}
            for r in Membership.objects.values('status').annotate(c=Count('id')).order_by('-c')]
