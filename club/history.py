"""Журнал операций и уведомления — общие функции, используемые сервисами и представлениями."""
from datetime import date, datetime
from decimal import Decimal

from django.contrib.contenttypes.models import ContentType
from django.db import models
from django.utils import timezone

from .models import Notification, OperationLog


def snapshot(instance):
    """Человекочитаемый снимок полей объекта: {подпись поля: значение}."""
    data = {}
    for field in instance._meta.concrete_fields:
        if field.primary_key:
            continue
        label = str(field.verbose_name)
        if field.choices:
            value = getattr(instance, f'get_{field.name}_display')()
        elif isinstance(field, models.ForeignKey):
            related = getattr(instance, field.name, None)
            value = str(related) if related is not None else None
        elif isinstance(field, models.FileField):
            value = getattr(instance, field.name).name or None
        else:
            value = _readable(field.value_from_object(instance))
        data[label] = value
    return data


def _readable(value):
    """Значение поля в виде, удобном для чтения человеком."""
    if isinstance(value, bool):
        return 'да' if value else 'нет'
    if isinstance(value, datetime):
        return timezone.localtime(value).strftime('%d.%m.%Y %H:%M') if timezone.is_aware(value) \
            else value.strftime('%d.%m.%Y %H:%M')
    if isinstance(value, date):
        return value.strftime('%d.%m.%Y')
    if isinstance(value, Decimal):
        return str(value)
    return value


def log_operation(instance, user, action, *, old_status='', new_status='', comment='',
                  before=None):
    """Записывает операцию в журнал.

    before — снимок состояния до изменения (если не передан, снимается с instance).
    """
    return OperationLog.objects.create(
        content_type=ContentType.objects.get_for_model(instance),
        object_id=instance.pk,
        object_repr=str(instance)[:200],
        action=action,
        old_status=old_status,
        new_status=new_status,
        comment=comment[:255],
        snapshot=before if before is not None else snapshot(instance),
        user=user if (user and user.is_authenticated) else None,
    )


def history_for(instance):
    ct = ContentType.objects.get_for_model(instance)
    return OperationLog.objects.filter(content_type=ct, object_id=instance.pk).select_related('user')


def notify(user, text, url=''):
    return Notification.objects.create(user=user, text=text[:300], url=url)


def notify_managers(text, url=''):
    from accounts.models import User
    managers = User.objects.filter(models.Q(role=User.Role.MANAGER) | models.Q(is_superuser=True),
                                   is_active=True)
    Notification.objects.bulk_create(
        [Notification(user=m, text=text[:300], url=url) for m in managers])
