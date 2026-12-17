from datetime import date

from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.db import transaction

from club.models import WorkoutType
from club.validators import validate_image_size

from .models import Trainer, User


def age_on(birth_date, today=None):
    today = today or date.today()
    return today.year - birth_date.year - ((today.month, today.day) < (birth_date.month, birth_date.day))


class DateInput(forms.DateInput):
    input_type = 'date'

    def __init__(self, **kwargs):
        super().__init__(format='%Y-%m-%d', **kwargs)


class PersonFieldsMixin:
    """Общие проверки персональных данных для регистрации и профиля."""
    min_age = 14

    def clean_birth_date(self):
        value = self.cleaned_data.get('birth_date')
        if value:
            if value > date.today():
                raise forms.ValidationError('Дата рождения не может быть в будущем.')
            age = age_on(value)
            if age < self.min_age:
                raise forms.ValidationError(f'Регистрация доступна с {self.min_age} лет.')
            if age > 100:
                raise forms.ValidationError('Проверьте дату рождения.')
        return value

    def clean_email(self):
        email = (self.cleaned_data.get('email') or '').strip().lower()
        if email and User.objects.filter(email__iexact=email).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError('Пользователь с таким e-mail уже зарегистрирован.')
        return email

    def clean_phone(self):
        phone = (self.cleaned_data.get('phone') or '').replace(' ', '').replace('-', '')
        if phone and User.objects.filter(phone=phone).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError('Этот телефон уже используется.')
        return phone


class RegisterForm(PersonFieldsMixin, UserCreationForm):
    """Регистрация клиента. Роль всегда «клиент» — повысить её может только менеджер в админке."""

    class Meta:
        model = User
        fields = ['username', 'last_name', 'first_name', 'patronymic', 'email', 'phone', 'birth_date']
        widgets = {'birth_date': DateInput()}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ('last_name', 'first_name', 'email', 'phone'):
            self.fields[name].required = True

    def save(self, commit=True):
        user = super().save(commit=False)
        user.role = User.Role.CLIENT
        if commit:
            user.save()
        return user


class ProfileForm(PersonFieldsMixin, forms.ModelForm):
    class Meta:
        model = User
        fields = ['last_name', 'first_name', 'patronymic', 'email', 'phone', 'birth_date', 'avatar']
        widgets = {'birth_date': DateInput()}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ('last_name', 'first_name', 'email'):
            self.fields[name].required = True


class TrainerFieldsMixin:
    def clean(self):
        cleaned = super().clean()
        exp = cleaned.get('experience_years')
        birth = cleaned.get('birth_date') or getattr(getattr(self, 'user', None), 'birth_date', None)
        # стаж не может быть больше, чем лет прошло с 16-летия тренера
        if exp is not None and birth and exp > max(age_on(birth) - 16, 0):
            self.add_error('experience_years', 'Стаж не соответствует возрасту тренера.')
        return cleaned


class TrainerSelfForm(TrainerFieldsMixin, forms.ModelForm):
    """Тренер редактирует свою анкету (без смены специализаций и статуса)."""

    class Meta:
        model = Trainer
        fields = ['bio', 'experience_years', 'photo']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = self.instance.user


class TrainerManagerForm(TrainerFieldsMixin, forms.ModelForm):
    """Менеджер редактирует тренера целиком."""

    class Meta:
        model = Trainer
        fields = ['specializations', 'experience_years', 'bio', 'photo', 'is_active']
        widgets = {'specializations': forms.CheckboxSelectMultiple}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = self.instance.user
        self.fields['specializations'].queryset = WorkoutType.objects.filter(is_active=True)

    def clean_is_active(self):
        active = self.cleaned_data['is_active']
        if not active and self.instance.pk and self.instance.sessions.upcoming().exists():
            raise forms.ValidationError('У тренера есть будущие занятия — сначала отмените или передайте их.')
        return active


class TrainerCreateForm(PersonFieldsMixin, TrainerFieldsMixin, UserCreationForm):
    """Менеджер создаёт учётную запись тренера вместе с анкетой."""
    min_age = 18

    specializations = forms.ModelMultipleChoiceField(
        label='Ведёт виды тренировок', queryset=WorkoutType.objects.filter(is_active=True),
        widget=forms.CheckboxSelectMultiple)
    experience_years = forms.IntegerField(label='Стаж, лет', min_value=0, max_value=60, initial=0)
    bio = forms.CharField(label='О тренере', widget=forms.Textarea, required=False)
    photo = forms.ImageField(label='Фото', required=False, validators=[validate_image_size])

    class Meta:
        model = User
        fields = ['username', 'last_name', 'first_name', 'patronymic', 'email', 'phone', 'birth_date']
        widgets = {'birth_date': DateInput()}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ('last_name', 'first_name', 'birth_date'):
            self.fields[name].required = True

    @transaction.atomic
    def save(self, commit=True):
        user = super().save(commit=False)
        user.role = User.Role.TRAINER
        user.save()
        trainer = Trainer.objects.create(
            user=user,
            experience_years=self.cleaned_data['experience_years'],
            bio=self.cleaned_data['bio'],
            photo=self.cleaned_data.get('photo') or '',
        )
        trainer.specializations.set(self.cleaned_data['specializations'])
        return trainer
