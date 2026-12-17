"""Бизнес-логика клуба.

Все операции, которые меняют состояние абонементов, записей и занятий, собраны здесь,
чтобы представления и админка использовали одни и те же правила. При нарушении правила
функции выбрасывают ValidationError с понятным сообщением.
"""
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from .history import log_operation, notify, notify_managers, snapshot
from .models import Booking, Membership, OperationLog, TrainingSession

Action = OperationLog.Action


def _change_status(obj, new_status, user, comment='', **fields):
    """Меняет статус объекта, сохраняет дополнительные поля и пишет запись в журнал."""
    before = snapshot(obj)
    old_display = obj.get_status_display()
    obj.status = new_status
    for name, value in fields.items():
        setattr(obj, name, value)
    obj.save()
    log_operation(obj, user, Action.STATUS, old_status=old_display,
                  new_status=obj.get_status_display(), comment=comment, before=before)
    return obj


def _is_staff_for_session(user, session):
    return user.is_manager or (user.is_trainer and session.trainer.user_id == user.pk)


# ---------------------------------------------------------------------------
# Абонементы
# ---------------------------------------------------------------------------

def refresh_membership(membership, today=None):
    """Приводит статус абонемента в соответствие с датами и остатком посещений."""
    today = today or timezone.localdate()
    if membership.status == Membership.Status.FROZEN and membership.frozen_until \
            and membership.frozen_until < today:
        _change_status(membership, Membership.Status.ACTIVE, None, 'Заморозка закончилась')
    if membership.status == Membership.Status.ACTIVE:
        if membership.end_date and membership.end_date < today:
            _change_status(membership, Membership.Status.EXPIRED, None, 'Истёк срок действия')
            notify(membership.client, f'Срок абонемента «{membership.plan}» закончился.',
                   membership.get_absolute_url())
        elif membership.visits_left == 0:
            _change_status(membership, Membership.Status.EXPIRED, None, 'Посещения израсходованы')
            notify(membership.client, f'Посещения по абонементу «{membership.plan}» закончились.',
                   membership.get_absolute_url())
    return membership


def refresh_all_memberships():
    """Обновляет статусы всех незавершённых абонементов. Возвращает число изменённых."""
    today = timezone.localdate()
    changed = 0
    for m in Membership.objects.filter(status__in=[Membership.Status.ACTIVE,
                                                   Membership.Status.FROZEN]).select_related('plan', 'client'):
        old = m.status
        refresh_membership(m, today)
        changed += old != m.status
    return changed


def request_membership(client, plan):
    """Клиент оформляет заявку на абонемент. Оплата подтверждается менеджером."""
    if not client.is_client:
        raise ValidationError('Абонементы оформляются только клиентам.')
    if not plan.is_active:
        raise ValidationError('Этот тариф больше не продаётся.')
    for m in client.memberships.filter(status__in=[Membership.Status.ACTIVE, Membership.Status.FROZEN]):
        refresh_membership(m)
    if client.memberships.open().exists():
        raise ValidationError('У вас уже есть действующий абонемент или неоплаченная заявка.')
    try:
        with transaction.atomic():
            membership = Membership.objects.create(client=client, plan=plan, price=plan.price)
    except IntegrityError:
        raise ValidationError('У вас уже есть действующий абонемент или неоплаченная заявка.')
    log_operation(membership, client, Action.CREATE, new_status=membership.get_status_display(),
                  comment='Заявка клиента')
    notify_managers(f'Новая заявка на абонемент «{plan}» от {client}.', membership.get_absolute_url())
    return membership


def activate_membership(membership, manager, start_date=None):
    """Менеджер подтверждает оплату — абонемент начинает действовать."""
    if not manager.is_manager:
        raise PermissionDenied
    if membership.status != Membership.Status.PENDING:
        raise ValidationError('Активировать можно только абонемент, ожидающий оплаты.')
    today = timezone.localdate()
    start_date = start_date or today
    if start_date < today:
        raise ValidationError('Дата начала не может быть в прошлом.')
    if start_date > today + timedelta(days=30):
        raise ValidationError('Дата начала не может быть позже чем через 30 дней.')
    plan = membership.plan
    _change_status(
        membership, Membership.Status.ACTIVE, manager, 'Оплата подтверждена',
        start_date=start_date,
        end_date=start_date + timedelta(days=plan.duration_days - 1),
        visits_left=plan.visits_limit,
        activated_by=manager,
        paid_at=timezone.now(),
    )
    notify(membership.client, f'Абонемент «{plan}» активирован с {start_date:%d.%m.%Y}.',
           membership.get_absolute_url())
    return membership


def cancel_membership(membership, user, reason=''):
    """Отмена абонемента. Клиент может отменить только неоплаченную заявку."""
    is_owner = membership.client_id == user.pk
    if not (user.is_manager or is_owner):
        raise PermissionDenied
    if not membership.is_open:
        raise ValidationError('Абонемент уже завершён.')
    if not user.is_manager and membership.status != Membership.Status.PENDING:
        raise ValidationError('Оплаченный абонемент может отменить только менеджер.')
    with transaction.atomic():
        for booking in membership.bookings.filter(status=Booking.Status.BOOKED):
            _change_status(booking, Booking.Status.CANCELLED, user, 'Абонемент отменён',
                           cancel_reason='Абонемент отменён')
        _change_status(membership, Membership.Status.CANCELLED, user, reason or 'Отмена')
    if not is_owner:
        notify(membership.client, f'Абонемент «{membership.plan}» отменён. {reason}'.strip(),
               membership.get_absolute_url())
    return membership


def freeze_membership(membership, user):
    """Заморозка абонемента на срок, указанный в тарифе. Срок действия продлевается."""
    if membership.client_id != user.pk and not user.is_manager:
        raise PermissionDenied
    refresh_membership(membership)
    plan = membership.plan
    if membership.status != Membership.Status.ACTIVE:
        raise ValidationError('Заморозить можно только действующий абонемент.')
    if plan.freeze_days == 0:
        raise ValidationError('Тариф не предусматривает заморозку.')
    if membership.freeze_used:
        raise ValidationError('Заморозка по этому абонементу уже использована.')
    today = timezone.localdate()
    frozen_until = today + timedelta(days=plan.freeze_days - 1)
    with transaction.atomic():
        # записи на период заморозки отменяются
        affected = membership.bookings.filter(
            status=Booking.Status.BOOKED, session__start_at__date__lte=frozen_until)
        for booking in affected:
            _change_status(booking, Booking.Status.CANCELLED, user, 'Заморозка абонемента',
                           cancel_reason='Заморозка абонемента')
        _change_status(
            membership, Membership.Status.FROZEN, user, f'Заморозка до {frozen_until:%d.%m.%Y}',
            frozen_until=frozen_until,
            freeze_used=True,
            end_date=membership.end_date + timedelta(days=plan.freeze_days),
        )
    return membership


# ---------------------------------------------------------------------------
# Записи на занятия и посещаемость
# ---------------------------------------------------------------------------

def find_membership_for(client, session):
    """Подбирает абонемент клиента, по которому можно записаться на занятие."""
    for m in client.memberships.filter(status__in=[Membership.Status.ACTIVE, Membership.Status.FROZEN]):
        refresh_membership(m)
    day = timezone.localtime(session.start_at).date()
    open_m = client.memberships.open().select_related('plan').first()
    if open_m is None:
        raise ValidationError('Нет действующего абонемента. Оформите абонемент на странице «Абонементы».')
    if open_m.status == Membership.Status.PENDING:
        raise ValidationError('Абонемент ещё не оплачен — дождитесь подтверждения менеджером.')
    if open_m.status == Membership.Status.FROZEN:
        raise ValidationError(f'Абонемент заморожен до {open_m.frozen_until:%d.%m.%Y}.')
    if not (open_m.start_date <= day <= open_m.end_date):
        raise ValidationError(
            f'Абонемент действует с {open_m.start_date:%d.%m.%Y} по {open_m.end_date:%d.%m.%Y}.')
    if not open_m.covers(session.workout_type):
        raise ValidationError(f'Тариф «{open_m.plan}» не включает «{session.workout_type}».')
    free = open_m.free_visits()
    if free is not None and free <= 0:
        raise ValidationError('Все посещения по абонементу уже израсходованы или забронированы.')
    return open_m


def book_session(client, session):
    """Запись клиента на занятие со всеми проверками."""
    if not client.is_client:
        raise ValidationError('Записываться на занятия могут только клиенты.')
    with transaction.atomic():
        # блокируем строку занятия, чтобы два клиента не заняли последнее место одновременно
        session = TrainingSession.objects.select_for_update().select_related(
            'workout_type', 'trainer').get(pk=session.pk)
        if session.status != TrainingSession.Status.SCHEDULED:
            raise ValidationError('Занятие отменено или уже проведено.')
        if session.start_at <= timezone.now():
            raise ValidationError('Занятие уже началось.')
        if Booking.objects.filter(client=client, session=session,
                                  status__in=Booking.TAKEN_STATUSES).exists():
            raise ValidationError('Вы уже записаны на это занятие.')
        if session.places_left() <= 0:
            raise ValidationError('Свободных мест нет.')
        overlap = Booking.objects.filter(
            client=client, status=Booking.Status.BOOKED,
            session__start_at__lt=session.end_at, session__end_at__gt=session.start_at,
        ).select_related('session').first()
        if overlap:
            raise ValidationError(f'В это время вы уже записаны: {overlap.session}.')
        active = Booking.objects.filter(client=client, status=Booking.Status.BOOKED,
                                        session__start_at__gte=timezone.now()).count()
        if active >= settings.CLUB_MAX_ACTIVE_BOOKINGS:
            raise ValidationError(
                f'Нельзя иметь больше {settings.CLUB_MAX_ACTIVE_BOOKINGS} будущих записей.')
        membership = find_membership_for(client, session)
        booking = Booking.objects.create(client=client, session=session, membership=membership)
    log_operation(booking, client, Action.CREATE, new_status=booking.get_status_display())
    return booking


def cancel_booking(booking, user, reason=''):
    """Отмена записи клиентом (не позднее чем за N часов) или менеджером."""
    session = booking.session
    is_owner = booking.client_id == user.pk
    if not (is_owner or user.is_manager):
        raise PermissionDenied
    if booking.status != Booking.Status.BOOKED:
        raise ValidationError('Эту запись уже нельзя отменить.')
    if session.start_at <= timezone.now():
        raise ValidationError('Занятие уже началось.')
    if is_owner and not user.is_manager:
        limit = timedelta(hours=settings.CLUB_CANCEL_HOURS)
        if session.start_at - timezone.now() < limit:
            raise ValidationError(
                f'Отменить запись можно не позднее чем за {settings.CLUB_CANCEL_HOURS} ч до начала.')
    reason = reason or ('Отменена клиентом' if is_owner else 'Отменена администрацией')
    _change_status(booking, Booking.Status.CANCELLED, user, reason, cancel_reason=reason)
    if not is_owner:
        notify(booking.client, f'Ваша запись на «{session}» отменена: {reason}',
               session.get_absolute_url())
    return booking


def mark_attendance(booking, user, status):
    """Отметка посещения тренером занятия или менеджером. Посещение списывается с абонемента."""
    session = booking.session
    if not _is_staff_for_session(user, session):
        raise PermissionDenied
    if status not in (Booking.Status.ATTENDED, Booking.Status.MISSED):
        raise ValidationError('Недопустимый статус посещения.')
    if session.status == TrainingSession.Status.CANCELLED:
        raise ValidationError('Занятие отменено.')
    if session.start_at > timezone.now():
        raise ValidationError('Отмечать посещение можно только после начала занятия.')
    if booking.status == Booking.Status.CANCELLED:
        raise ValidationError('Запись отменена.')
    if booking.status == status:
        return booking
    first_mark = booking.status == Booking.Status.BOOKED
    with transaction.atomic():
        _change_status(booking, status, user,
                       'Отметка посещения' if first_mark else 'Исправление отметки',
                       marked_by=user)
        if first_mark:
            # и посещение, и неявка без отмены списывают одно занятие
            Membership.objects.filter(pk=booking.membership_id, visits_left__gt=0).update(
                visits_left=F('visits_left') - 1)
    membership = Membership.objects.get(pk=booking.membership_id)
    refresh_membership(membership)
    if status == Booking.Status.MISSED and first_mark:
        notify(booking.client, f'Неявка на «{session}». Занятие списано с абонемента.',
               session.get_absolute_url())
    return booking


def complete_session(session, user):
    """Завершение занятия: всем неотмеченным ставится «не пришёл»."""
    if not _is_staff_for_session(user, session):
        raise PermissionDenied
    if session.status != TrainingSession.Status.SCHEDULED:
        raise ValidationError('Занятие уже завершено или отменено.')
    if session.start_at > timezone.now():
        raise ValidationError('Занятие ещё не началось.')
    for booking in session.bookings.filter(status=Booking.Status.BOOKED).select_related('session'):
        mark_attendance(booking, user, Booking.Status.MISSED)
    _change_status(session, TrainingSession.Status.COMPLETED, user, 'Занятие проведено')
    return session


def cancel_session(session, user, reason):
    """Отмена занятия с отменой всех записей и уведомлением клиентов."""
    if not _is_staff_for_session(user, session):
        raise PermissionDenied
    if session.status != TrainingSession.Status.SCHEDULED:
        raise ValidationError('Занятие уже завершено или отменено.')
    if session.start_at <= timezone.now():
        raise ValidationError('Нельзя отменить уже начавшееся занятие.')
    if not reason:
        raise ValidationError('Укажите причину отмены.')
    with transaction.atomic():
        bookings = list(session.bookings.filter(status=Booking.Status.BOOKED).select_related('client'))
        for booking in bookings:
            _change_status(booking, Booking.Status.CANCELLED, user, 'Занятие отменено',
                           cancel_reason=f'Занятие отменено: {reason}')
        _change_status(session, TrainingSession.Status.CANCELLED, user, reason)
    for booking in bookings:
        notify(booking.client, f'Занятие «{session}» отменено: {reason}', session.get_absolute_url())
    if user.is_trainer:
        notify_managers(f'Тренер {user} отменил занятие «{session}»: {reason}',
                        session.get_absolute_url())
    return session


# ---------------------------------------------------------------------------
# Отзывы
# ---------------------------------------------------------------------------

def can_review(client, trainer):
    """Оставить отзыв можно только тренеру, у которого клиент реально занимался."""
    return client.is_authenticated and client.is_client and Booking.objects.filter(
        client=client, session__trainer=trainer, status=Booking.Status.ATTENDED).exists()
