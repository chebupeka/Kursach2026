import csv
from datetime import timedelta

from django import forms
from django.http import HttpResponse
from django.shortcuts import render
from django.utils import timezone

from accounts.forms import DateInput
from accounts.permissions import role_required

from . import services


class PeriodForm(forms.Form):
    date_from = forms.DateField(label='С', widget=DateInput())
    date_to = forms.DateField(label='По', widget=DateInput())

    def clean(self):
        cleaned = super().clean()
        d1, d2 = cleaned.get('date_from'), cleaned.get('date_to')
        if d1 and d2 and d2 < d1:
            raise forms.ValidationError('Конечная дата раньше начальной.')
        if d1 and d2 and (d2 - d1).days > 366:
            raise forms.ValidationError('Период не больше одного года.')
        return cleaned


def get_period(request):
    today = timezone.localdate()
    default = {'date_from': today - timedelta(days=30), 'date_to': today}
    bound = 'date_from' in request.GET or 'date_to' in request.GET
    form = PeriodForm(request.GET if bound else None, initial=default)
    if bound and form.is_valid():
        return form, form.cleaned_data['date_from'], form.cleaned_data['date_to']
    return form, default['date_from'], default['date_to']


@role_required('manager')
def dashboard(request):
    form, d1, d2 = get_period(request)
    return render(request, 'reports/dashboard.html', {
        'form': form, 'date_from': d1, 'date_to': d2,
        'revenue': services.revenue(d1, d2),
        'trainers': services.trainer_stats(d1, d2),
        'workouts': services.workout_stats(d1, d2),
        'weekdays': services.attendance_by_weekday(d1, d2),
        'hours': services.attendance_by_hour(d1, d2),
        'top_clients': services.top_clients(d1, d2),
        'statuses': services.membership_status_counts(),
    })


@role_required('manager')
def export_trainers_csv(request):
    _, d1, d2 = get_period(request)
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="trainers_{d1}_{d2}.csv"'
    response.write('﻿')  # BOM, чтобы Excel правильно открыл кириллицу
    writer = csv.writer(response, delimiter=';')
    writer.writerow(['Тренер', 'Проведено занятий', 'Посещений', 'Неявок', 'Явка, %', 'Рейтинг'])
    for t in services.trainer_stats(d1, d2):
        writer.writerow([t.user.full_name, t.sessions_done, t.attended, t.missed,
                         f'{t.attendance_rate:.1f}' if t.attendance_rate is not None else '',
                         f'{t.rating:.2f}' if t.rating is not None else ''])
    return response
