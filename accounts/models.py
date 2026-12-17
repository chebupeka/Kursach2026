from django.contrib.auth.models import AbstractUser
from django.core.validators import RegexValidator
from django.db import models
from django.urls import reverse

from club.validators import validate_image_size


phone_validator = RegexValidator(
    regex=r'^\+?\d{10,15}$',
    message='Телефон: от 10 до 15 цифр, допускается + в начале.',
)


class User(AbstractUser):
    """Пользователь системы. Роль определяет набор доступных функций."""

    class Role(models.TextChoices):
        CLIENT = 'client', 'Клиент'
        TRAINER = 'trainer', 'Тренер'
        MANAGER = 'manager', 'Менеджер'

    role = models.CharField('Роль', max_length=10, choices=Role.choices, default=Role.CLIENT)
    patronymic = models.CharField('Отчество', max_length=150, blank=True)
    phone = models.CharField('Телефон', max_length=16, blank=True, validators=[phone_validator])
    birth_date = models.DateField('Дата рождения', null=True, blank=True)
    avatar = models.ImageField('Фото', upload_to='avatars/', blank=True,
                               validators=[validate_image_size])

    class Meta:
        verbose_name = 'Пользователь'
        verbose_name_plural = 'Пользователи'
        ordering = ['last_name', 'first_name']

    def __str__(self):
        return self.full_name or self.username

    @property
    def full_name(self):
        return ' '.join(p for p in [self.last_name, self.first_name, self.patronymic] if p)

    @property
    def is_client(self):
        return self.role == self.Role.CLIENT

    @property
    def is_trainer(self):
        return self.role == self.Role.TRAINER

    @property
    def is_manager(self):
        # суперпользователь имеет все права менеджера
        return self.role == self.Role.MANAGER or self.is_superuser


class Trainer(models.Model):
    """Профиль тренера. Связан с учётной записью один к одному."""

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='trainer',
                                verbose_name='Учётная запись')
    specializations = models.ManyToManyField('club.WorkoutType', related_name='trainers',
                                             verbose_name='Ведёт виды тренировок')
    bio = models.TextField('О тренере', blank=True)
    experience_years = models.PositiveSmallIntegerField('Стаж, лет', default=0)
    photo = models.ImageField('Фото', upload_to='trainers/', blank=True,
                              validators=[validate_image_size])
    is_active = models.BooleanField('Работает', default=True)

    class Meta:
        verbose_name = 'Тренер'
        verbose_name_plural = 'Тренеры'
        ordering = ['user__last_name', 'user__first_name']

    def __str__(self):
        return str(self.user)

    def get_absolute_url(self):
        return reverse('club:trainer_detail', args=[self.pk])
