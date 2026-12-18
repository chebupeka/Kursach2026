from datetime import timedelta

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Count, F, Q
from django.urls import reverse
from django.utils import timezone

from .validators import validate_image_size


# ---------------------------------------------------------------------------
# Справочники
# ---------------------------------------------------------------------------

class WorkoutType(models.Model):
    """Вид тренировки (йога, кроссфит, бокс и т. д.)."""

    class Intensity(models.TextChoices):
        LOW = 'low', 'Низкая'
        MEDIUM = 'medium', 'Средняя'
        HIGH = 'high', 'Высокая'

    name = models.CharField('Название', max_length=100, unique=True)
    description = models.TextField('Описание', blank=True)
    intensity = models.CharField('Интенсивность', max_length=10,
                                 choices=Intensity.choices, default=Intensity.MEDIUM)
    duration_minutes = models.PositiveSmallIntegerField(
        'Длительность по умолчанию, мин', default=60,
        validators=[MinValueValidator(15), MaxValueValidator(240)])
    image = models.ImageField('Изображение', upload_to='workouts/', blank=True,
                              validators=[validate_image_size])
    is_active = models.BooleanField('Проводится', default=True)

    class Meta:
        verbose_name = 'Вид тренировки'
        verbose_name_plural = 'Виды тренировок'
        ordering = ['name']

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse('club:workout_detail', args=[self.pk])


class Hall(models.Model):
    """Зал, в котором проходят занятия."""

    name = models.CharField('Название', max_length=100, unique=True)
    capacity = models.PositiveSmallIntegerField('Вместимость, чел.',
                                                validators=[MinValueValidator(1)])
    description = models.TextField('Описание', blank=True)

    class Meta:
        verbose_name = 'Зал'
        verbose_name_plural = 'Залы'
        ordering = ['name']
        constraints = [
            models.CheckConstraint(check=Q(capacity__gt=0), name='hall_capacity_positive'),
        ]

    def __str__(self):
        return f'{self.name} ({self.capacity} чел.)'


class HallCapacity(models.Model):
    hall = models.ForeignKey(Hall, on_delete=models.CASCADE, verbose_name='Название зала')
    year = models.PositiveSmallIntegerField('Год', validators=[
        MinValueValidator(1000), MaxValueValidator(9999)])
    capacity = models.PositiveSmallIntegerField('Вместимость', validators=[MinValueValidator(1)])

    class Meta:
        verbose_name = 'вместимость зала за год'
        verbose_name_plural = 'Вместимость залов по годам'
        ordering = ['-year', 'hall__name']
        constraints = [
            models.UniqueConstraint(fields=['hall', 'year'], name='unique_hall_year'),
            models.CheckConstraint(check=Q(capacity__gt=0), name='annual_capacity_positive'),
        ]

    def __str__(self):
        return f'{self.hall.name} — {self.year}'


class MembershipPlan(models.Model):
    """Тариф абонемента: цена, срок действия, лимит посещений, допустимые тренировки."""

    name = models.CharField('Название', max_length=100, unique=True)
    description = models.TextField('Описание', blank=True)
    price = models.DecimalField('Цена, руб.', max_digits=9, decimal_places=2,
                                validators=[MinValueValidator(1)])
    duration_days = models.PositiveSmallIntegerField(
        'Срок действия, дней', validators=[MinValueValidator(1), MaxValueValidator(366)])
    visits_limit = models.PositiveSmallIntegerField(
        'Лимит посещений', null=True, blank=True,
        help_text='Пусто — безлимитный абонемент.',
        validators=[MinValueValidator(1)])
    freeze_days = models.PositiveSmallIntegerField(
        'Дней заморозки', default=0, validators=[MaxValueValidator(60)],
        help_text='0 — заморозка недоступна.')
    workout_types = models.ManyToManyField(WorkoutType, related_name='plans',
                                           verbose_name='Доступные виды тренировок')
    is_active = models.BooleanField('В продаже', default=True)

    class Meta:
        verbose_name = 'Тариф абонемента'
        verbose_name_plural = 'Тарифы абонементов'
        ordering = ['price']
        constraints = [
            models.CheckConstraint(check=Q(price__gt=0), name='plan_price_positive'),
            models.CheckConstraint(check=Q(duration_days__gt=0), name='plan_duration_positive'),
        ]

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse('club:plan_detail', args=[self.pk])

    @property
    def is_unlimited(self):
        return self.visits_limit is None

    def visits_display(self):
        return 'безлимит' if self.is_unlimited else str(self.visits_limit)


# ---------------------------------------------------------------------------
# Абонементы клиентов
# ---------------------------------------------------------------------------

class MembershipQuerySet(models.QuerySet):
    def open(self):
        """Абонементы, которые ещё не завершены (заявка, действует, заморожен)."""
        return self.filter(status__in=Membership.OPEN_STATUSES)

    def valid_on(self, day):
        """Действующие на указанную дату абонементы, у которых остались посещения."""
        return self.filter(
            status=Membership.Status.ACTIVE,
            start_date__lte=day,
            end_date__gte=day,
        ).filter(Q(visits_left__isnull=True) | Q(visits_left__gt=0))


class Membership(models.Model):
    """Абонемент, купленный клиентом."""

    class Status(models.TextChoices):
        PENDING = 'pending', 'Ожидает оплаты'
        ACTIVE = 'active', 'Действует'
        FROZEN = 'frozen', 'Заморожен'
        EXPIRED = 'expired', 'Закончился'
        CANCELLED = 'cancelled', 'Отменён'

    OPEN_STATUSES = [Status.PENDING, Status.ACTIVE, Status.FROZEN]

    client = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                               related_name='memberships', verbose_name='Клиент')
    plan = models.ForeignKey(MembershipPlan, on_delete=models.PROTECT,
                             related_name='memberships', verbose_name='Тариф')
    status = models.CharField('Статус', max_length=10, choices=Status.choices,
                              default=Status.PENDING, db_index=True)
    price = models.DecimalField('Оплачено, руб.', max_digits=9, decimal_places=2)
    start_date = models.DateField('Начало действия', null=True, blank=True)
    end_date = models.DateField('Окончание действия', null=True, blank=True)
    visits_left = models.PositiveSmallIntegerField('Осталось посещений', null=True, blank=True)
    frozen_until = models.DateField('Заморожен до', null=True, blank=True)
    freeze_used = models.BooleanField('Заморозка использована', default=False)
    activated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                     null=True, blank=True, related_name='+',
                                     verbose_name='Оформил')
    paid_at = models.DateTimeField('Оплачен', null=True, blank=True)
    created_at = models.DateTimeField('Создан', auto_now_add=True)

    objects = MembershipQuerySet.as_manager()

    class Meta:
        verbose_name = 'Абонемент'
        verbose_name_plural = 'Абонементы'
        ordering = ['-created_at']
        constraints = [
            # у клиента не может быть двух незавершённых абонементов одновременно
            models.UniqueConstraint(
                fields=['client'],
                condition=Q(status__in=['pending', 'active', 'frozen']),
                name='one_open_membership_per_client',
            ),
            models.CheckConstraint(
                check=Q(end_date__isnull=True) | Q(end_date__gte=F('start_date')),
                name='membership_dates_order',
            ),
        ]

    def __str__(self):
        return f'{self.plan} — {self.client}'

    def get_absolute_url(self):
        return reverse('club:membership_detail', args=[self.pk])

    @property
    def is_open(self):
        return self.status in self.OPEN_STATUSES

    def covers(self, workout_type):
        return self.plan.workout_types.filter(pk=workout_type.pk).exists()

    def reserved_visits(self):
        """Сколько посещений уже «забронировано» будущими записями."""
        return self.bookings.filter(status=Booking.Status.BOOKED).count()

    def free_visits(self):
        """Сколько ещё записей можно сделать (None — без ограничений)."""
        if self.visits_left is None:
            return None
        return max(self.visits_left - self.reserved_visits(), 0)

    def days_left(self):
        if not self.end_date:
            return None
        return max((self.end_date - timezone.localdate()).days, 0)


# ---------------------------------------------------------------------------
# Расписание и записи
# ---------------------------------------------------------------------------

class TrainingSessionQuerySet(models.QuerySet):
    def with_load(self):
        """Добавляет к занятиям число активных записей и свободных мест."""
        return self.annotate(
            booked_count=Count('bookings', filter=Q(bookings__status__in=Booking.TAKEN_STATUSES)),
        ).annotate(free_places=F('capacity') - F('booked_count'))

    def upcoming(self):
        return self.filter(start_at__gte=timezone.now(), status=TrainingSession.Status.SCHEDULED)

    def overlapping(self, start_at, end_at):
        """Занятия, пересекающиеся по времени с интервалом [start_at, end_at)."""
        return self.filter(start_at__lt=end_at, end_at__gt=start_at).exclude(
            status=TrainingSession.Status.CANCELLED)


class TrainingSession(models.Model):
    """Занятие в расписании."""

    class Status(models.TextChoices):
        SCHEDULED = 'scheduled', 'Запланировано'
        COMPLETED = 'completed', 'Проведено'
        CANCELLED = 'cancelled', 'Отменено'

    workout_type = models.ForeignKey(WorkoutType, on_delete=models.PROTECT,
                                     related_name='sessions', verbose_name='Вид тренировки')
    trainer = models.ForeignKey('accounts.Trainer', on_delete=models.PROTECT,
                                related_name='sessions', verbose_name='Тренер')
    hall = models.ForeignKey(Hall, on_delete=models.PROTECT, related_name='sessions',
                             verbose_name='Зал')
    start_at = models.DateTimeField('Начало', db_index=True)
    end_at = models.DateTimeField('Окончание')
    capacity = models.PositiveSmallIntegerField('Мест', validators=[MinValueValidator(1)])
    status = models.CharField('Статус', max_length=10, choices=Status.choices,
                              default=Status.SCHEDULED)
    note = models.CharField('Примечание', max_length=255, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+',
                                   verbose_name='Создал')

    objects = TrainingSessionQuerySet.as_manager()

    class Meta:
        verbose_name = 'Занятие'
        verbose_name_plural = 'Расписание занятий'
        ordering = ['start_at']
        constraints = [
            models.CheckConstraint(check=Q(end_at__gt=F('start_at')),
                                   name='session_end_after_start'),
            models.CheckConstraint(check=Q(capacity__gt=0), name='session_capacity_positive'),
        ]

    def __str__(self):
        local = timezone.localtime(self.start_at)
        return f'{self.workout_type} {local:%d.%m.%Y %H:%M}'

    def get_absolute_url(self):
        return reverse('club:session_detail', args=[self.pk])

    def clean(self):
        """Проверка бизнес-правил расписания (вызывается формой и админкой)."""
        errors = {}
        if self.start_at and self.end_at:
            if self.end_at <= self.start_at:
                errors[NON_FIELD_ERRORS] = 'Окончание должно быть позже начала.'
            elif self.end_at - self.start_at > timedelta(hours=4):
                errors[NON_FIELD_ERRORS] = 'Занятие не может длиться больше 4 часов.'
        if self.hall_id and self.capacity and self.capacity > self.hall.capacity:
            errors['capacity'] = f'В зале «{self.hall.name}» только {self.hall.capacity} мест.'
        if self.trainer_id and self.workout_type_id:
            if not self.trainer.specializations.filter(pk=self.workout_type_id).exists():
                errors['trainer'] = 'Тренер не ведёт этот вид тренировок.'
            if not self.trainer.is_active:
                errors['trainer'] = 'Тренер не работает в клубе.'

        times_ok = self.start_at and self.end_at and NON_FIELD_ERRORS not in errors
        if times_ok and self.status != self.Status.CANCELLED:
            others = TrainingSession.objects.overlapping(self.start_at, self.end_at).exclude(pk=self.pk)
            if self.trainer_id and 'trainer' not in errors and \
                    others.filter(trainer_id=self.trainer_id).exists():
                errors['trainer'] = 'У тренера в это время уже есть занятие.'
            if self.hall_id and others.filter(hall_id=self.hall_id).exists():
                errors['hall'] = 'Зал в это время занят.'
            if self.pk and 'capacity' not in errors:
                taken = self.bookings.filter(status__in=Booking.TAKEN_STATUSES).count()
                if self.capacity and self.capacity < taken:
                    errors['capacity'] = f'На занятие уже записано {taken} чел.'
        if errors:
            raise ValidationError(errors)

    @property
    def is_past(self):
        return self.start_at <= timezone.now()

    @property
    def is_bookable(self):
        return self.status == self.Status.SCHEDULED and not self.is_past

    def taken_places(self):
        if hasattr(self, 'booked_count'):
            return self.booked_count
        return self.bookings.filter(status__in=Booking.TAKEN_STATUSES).count()

    def places_left(self):
        return max(self.capacity - self.taken_places(), 0)


class Booking(models.Model):
    """Запись клиента на занятие; одновременно служит учётом посещения."""

    class Status(models.TextChoices):
        BOOKED = 'booked', 'Записан'
        ATTENDED = 'attended', 'Посетил'
        MISSED = 'missed', 'Не пришёл'
        CANCELLED = 'cancelled', 'Отменена'

    # статусы, которые занимают место на занятии
    TAKEN_STATUSES = [Status.BOOKED, Status.ATTENDED, Status.MISSED]

    client = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                               related_name='bookings', verbose_name='Клиент')
    session = models.ForeignKey(TrainingSession, on_delete=models.CASCADE,
                                related_name='bookings', verbose_name='Занятие')
    membership = models.ForeignKey(Membership, on_delete=models.PROTECT,
                                   related_name='bookings', verbose_name='Абонемент')
    status = models.CharField('Статус', max_length=10, choices=Status.choices,
                              default=Status.BOOKED, db_index=True)
    cancel_reason = models.CharField('Причина отмены', max_length=255, blank=True)
    marked_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                  null=True, blank=True, related_name='+',
                                  verbose_name='Отметил посещение')
    created_at = models.DateTimeField('Создана', auto_now_add=True)
    updated_at = models.DateTimeField('Изменена', auto_now=True)

    class Meta:
        verbose_name = 'Запись на занятие'
        verbose_name_plural = 'Записи на занятия'
        ordering = ['-session__start_at']
        constraints = [
            models.UniqueConstraint(
                fields=['client', 'session'],
                condition=Q(status__in=['booked', 'attended', 'missed']),
                name='one_active_booking_per_session',
            ),
        ]

    def __str__(self):
        return f'{self.client} → {self.session}'


# ---------------------------------------------------------------------------
# Дополнительные возможности: отзывы, избранное, уведомления
# ---------------------------------------------------------------------------

class Review(models.Model):
    """Отзыв клиента о тренере. Один клиент — один отзыв на тренера."""

    client = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                               related_name='reviews', verbose_name='Клиент')
    trainer = models.ForeignKey('accounts.Trainer', on_delete=models.CASCADE,
                                related_name='reviews', verbose_name='Тренер')
    rating = models.PositiveSmallIntegerField(
        'Оценка', validators=[MinValueValidator(1), MaxValueValidator(5)])
    text = models.TextField('Отзыв', max_length=2000)
    created_at = models.DateTimeField('Создан', auto_now_add=True)
    updated_at = models.DateTimeField('Изменён', auto_now=True)

    class Meta:
        verbose_name = 'Отзыв'
        verbose_name_plural = 'Отзывы'
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(fields=['client', 'trainer'], name='one_review_per_trainer'),
            models.CheckConstraint(check=Q(rating__gte=1, rating__lte=5), name='rating_1_5'),
        ]

    def __str__(self):
        return f'{self.client} о {self.trainer}: {self.rating}'


class Favorite(models.Model):
    """Избранный вид тренировок клиента (используется в фильтре расписания)."""

    client = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                               related_name='favorites', verbose_name='Клиент')
    workout_type = models.ForeignKey(WorkoutType, on_delete=models.CASCADE,
                                     related_name='favorited_by', verbose_name='Вид тренировки')
    created_at = models.DateTimeField('Добавлено', auto_now_add=True)

    class Meta:
        verbose_name = 'Избранное'
        verbose_name_plural = 'Избранное'
        constraints = [
            models.UniqueConstraint(fields=['client', 'workout_type'], name='unique_favorite'),
        ]

    def __str__(self):
        return f'{self.client}: {self.workout_type}'


class Notification(models.Model):
    """Уведомление внутри приложения."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='notifications', verbose_name='Получатель')
    text = models.CharField('Текст', max_length=300)
    url = models.CharField('Ссылка', max_length=200, blank=True)
    is_read = models.BooleanField('Прочитано', default=False)
    created_at = models.DateTimeField('Создано', auto_now_add=True)

    class Meta:
        verbose_name = 'Уведомление'
        verbose_name_plural = 'Уведомления'
        ordering = ['-created_at']

    def __str__(self):
        return self.text


class OperationLog(models.Model):
    """Журнал операций: кто, когда и что изменил. Хранит снимок состояния объекта ДО изменения."""

    class Action(models.TextChoices):
        CREATE = 'create', 'Создание'
        UPDATE = 'update', 'Изменение'
        STATUS = 'status', 'Смена статуса'
        DELETE = 'delete', 'Удаление'

    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE,
                                     verbose_name='Тип объекта')
    object_id = models.PositiveBigIntegerField('ID объекта')
    obj = GenericForeignKey('content_type', 'object_id')
    object_repr = models.CharField('Объект', max_length=200)
    action = models.CharField('Действие', max_length=10, choices=Action.choices)
    old_status = models.CharField('Старый статус', max_length=30, blank=True)
    new_status = models.CharField('Новый статус', max_length=30, blank=True)
    snapshot = models.JSONField('Предыдущее состояние', encoder=DjangoJSONEncoder,
                                default=dict, blank=True)
    comment = models.CharField('Комментарий', max_length=255, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                             blank=True, related_name='operations', verbose_name='Пользователь')
    created_at = models.DateTimeField('Время', auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = 'Запись журнала'
        verbose_name_plural = 'Журнал операций'
        ordering = ['-created_at', '-pk']
        indexes = [models.Index(fields=['content_type', 'object_id'])]

    def __str__(self):
        return f'{self.get_action_display()}: {self.object_repr}'
