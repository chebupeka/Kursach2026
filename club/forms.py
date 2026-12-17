from datetime import datetime, timedelta

from django import forms
from django.utils import timezone

from accounts.forms import DateInput
from accounts.models import Trainer

from .models import Hall, Membership, MembershipPlan, OperationLog, Review, TrainingSession, WorkoutType


class TimeInput(forms.TimeInput):
    input_type = 'time'

    def __init__(self, **kwargs):
        super().__init__(format='%H:%M', **kwargs)


# ---------------------------------------------------------------------------
# Формы редактирования данных
# ---------------------------------------------------------------------------

class WorkoutTypeForm(forms.ModelForm):
    class Meta:
        model = WorkoutType
        fields = ['name', 'description', 'intensity', 'duration_minutes', 'image', 'is_active']

    def clean_name(self):
        name = self.cleaned_data['name'].strip()
        if WorkoutType.objects.filter(name__iexact=name).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError('Такой вид тренировки уже есть.')
        return name


class HallForm(forms.ModelForm):
    class Meta:
        model = Hall
        fields = ['name', 'capacity', 'description']

    def clean_capacity(self):
        capacity = self.cleaned_data['capacity']
        if self.instance.pk:
            biggest = self.instance.sessions.upcoming().order_by('-capacity').values_list(
                'capacity', flat=True).first()
            if biggest and capacity < biggest:
                raise forms.ValidationError(
                    f'В расписании есть занятие на {biggest} мест — уменьшить вместимость нельзя.')
        return capacity


class MembershipPlanForm(forms.ModelForm):
    class Meta:
        model = MembershipPlan
        fields = ['name', 'description', 'price', 'duration_days', 'visits_limit', 'freeze_days',
                  'workout_types', 'is_active']
        widgets = {'workout_types': forms.CheckboxSelectMultiple}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['workout_types'].queryset = WorkoutType.objects.filter(is_active=True)

    def clean(self):
        cleaned = super().clean()
        days = cleaned.get('duration_days')
        visits = cleaned.get('visits_limit')
        freeze = cleaned.get('freeze_days')
        if days and visits and visits > days * 2:
            self.add_error('visits_limit', 'Посещений не может быть больше двух в день.')
        if days and freeze is not None and freeze >= days:
            self.add_error('freeze_days', 'Заморозка должна быть короче срока действия.')
        return cleaned


class TrainingSessionForm(forms.ModelForm):
    """Добавление/изменение занятия. Дата, время и длительность собираются в start_at/end_at."""

    day = forms.DateField(label='Дата', widget=DateInput())
    start_time = forms.TimeField(label='Время начала', widget=TimeInput())
    duration = forms.IntegerField(label='Длительность, мин', min_value=15, max_value=240,
                                  required=False,
                                  help_text='Пусто — по умолчанию для вида тренировки.')

    class Meta:
        model = TrainingSession
        fields = ['workout_type', 'trainer', 'hall', 'capacity', 'note']
        help_texts = {'capacity': 'Пусто — по вместимости зала.'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['capacity'].required = False
        self.fields['workout_type'].queryset = WorkoutType.objects.filter(is_active=True)
        self.fields['trainer'].queryset = Trainer.objects.filter(is_active=True).select_related('user')
        self.order_fields(['workout_type', 'trainer', 'hall', 'day', 'start_time', 'duration',
                           'capacity', 'note'])
        if self.instance.pk:
            start = timezone.localtime(self.instance.start_at)
            self.initial.update(
                day=start.date(), start_time=start.time(),
                duration=int((self.instance.end_at - self.instance.start_at).total_seconds() // 60))

    def clean(self):
        cleaned = super().clean()
        day, time = cleaned.get('day'), cleaned.get('start_time')
        workout = cleaned.get('workout_type')
        hall = cleaned.get('hall')
        if not (day and time and workout):
            return cleaned

        start = timezone.make_aware(datetime.combine(day, time))
        if (not self.instance.pk or start != self.instance.start_at) and start <= timezone.now():
            self.add_error('day', 'Нельзя назначить занятие на прошедшее время.')
        if not 7 <= time.hour < 23:
            self.add_error('start_time', 'Клуб работает с 07:00 до 23:00.')
        duration = cleaned.get('duration') or workout.duration_minutes
        end = start + timedelta(minutes=duration)
        end_local = timezone.localtime(end)
        if end_local.date() != day or (end_local.hour, end_local.minute) > (23, 0):
            self.add_error('duration', 'Занятие должно закончиться до 23:00.')

        if not cleaned.get('capacity') and hall:
            cleaned['capacity'] = hall.capacity

        if self.instance.pk and self.instance.bookings.filter(status='booked').exists():
            if workout != self.instance.workout_type:
                self.add_error('workout_type', 'На занятие уже есть записи — вид тренировки менять нельзя.')

        # модельная проверка (пересечения, квалификация тренера) выполнится в _post_clean
        self.instance.start_at = start
        self.instance.end_at = end
        return cleaned


class ReviewForm(forms.ModelForm):
    rating = forms.TypedChoiceField(label='Оценка', coerce=int,
                                    choices=[(i, str(i)) for i in range(5, 0, -1)])

    class Meta:
        model = Review
        fields = ['rating', 'text']
        widgets = {'text': forms.Textarea(attrs={'rows': 4})}

    def clean_text(self):
        text = self.cleaned_data['text'].strip()
        if len(text) < 10:
            raise forms.ValidationError('Отзыв слишком короткий (минимум 10 символов).')
        return text


class ReasonForm(forms.Form):
    reason = forms.CharField(label='Причина', max_length=200)


class ActivateMembershipForm(forms.Form):
    start_date = forms.DateField(label='Дата начала', widget=DateInput(),
                                 initial=timezone.localdate)


# ---------------------------------------------------------------------------
# Формы поиска и фильтрации
# ---------------------------------------------------------------------------

class ScheduleFilterForm(forms.Form):
    q = forms.CharField(label='Поиск', required=False)
    date_from = forms.DateField(label='С', required=False, widget=DateInput())
    date_to = forms.DateField(label='По', required=False, widget=DateInput())
    workout_type = forms.ModelChoiceField(label='Тренировка', required=False,
                                          queryset=WorkoutType.objects.filter(is_active=True))
    trainer = forms.ModelChoiceField(label='Тренер', required=False,
                                     queryset=Trainer.objects.filter(is_active=True).select_related('user'))
    hall = forms.ModelChoiceField(label='Зал', required=False, queryset=Hall.objects.all())
    status = forms.ChoiceField(label='Статус', required=False,
                               choices=[('', 'Все')] + list(TrainingSession.Status.choices))
    free_only = forms.BooleanField(label='Есть места', required=False)
    favorites = forms.BooleanField(label='Только избранное', required=False)

    def clean(self):
        cleaned = super().clean()
        d1, d2 = cleaned.get('date_from'), cleaned.get('date_to')
        if d1 and d2:
            if d2 < d1:
                self.add_error('date_to', 'Конечная дата раньше начальной.')
            elif (d2 - d1).days > 92:
                self.add_error('date_to', 'Период не больше 3 месяцев.')
        return cleaned


class TrainerFilterForm(forms.Form):
    q = forms.CharField(label='Поиск', required=False)
    workout_type = forms.ModelChoiceField(label='Ведёт', required=False,
                                          queryset=WorkoutType.objects.filter(is_active=True))
    order = forms.ChoiceField(label='Сортировка', required=False, choices=[
        ('name', 'по фамилии'), ('-rating', 'по рейтингу'), ('-experience_years', 'по стажу')])


class MembershipFilterForm(forms.Form):
    q = forms.CharField(label='Клиент', required=False)
    status = forms.ChoiceField(label='Статус', required=False,
                               choices=[('', 'Все')] + list(Membership.Status.choices))
    plan = forms.ModelChoiceField(label='Тариф', required=False, queryset=MembershipPlan.objects.all())


class ClientFilterForm(forms.Form):
    q = forms.CharField(label='ФИО, логин, телефон', required=False)
    membership = forms.ChoiceField(label='Абонемент', required=False, choices=[
        ('', 'Все'), ('active', 'Есть действующий'), ('pending', 'Ожидает оплаты'), ('none', 'Нет')])


class LogFilterForm(forms.Form):
    MODEL_CHOICES = [('', 'Все'), ('membership', 'Абонементы'), ('booking', 'Записи'),
                     ('trainingsession', 'Занятия'), ('membershipplan', 'Тарифы')]
    model = forms.ChoiceField(label='Объект', required=False, choices=MODEL_CHOICES)
    action = forms.ChoiceField(label='Действие', required=False,
                               choices=[('', 'Все')] + list(OperationLog.Action.choices))
    user = forms.CharField(label='Пользователь', required=False)
    date_from = forms.DateField(label='С', required=False, widget=DateInput())
    date_to = forms.DateField(label='По', required=False, widget=DateInput())
