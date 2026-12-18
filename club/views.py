from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Count, F, ProtectedError, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
from django.views.generic import CreateView, DeleteView, UpdateView

from accounts.forms import TrainerCreateForm, TrainerManagerForm, TrainerSelfForm
from accounts.models import Trainer
from accounts.permissions import ManagerRequiredMixin, role_required

from . import services
from .forms import (ActivateMembershipForm, ClientFilterForm, HallForm, LogFilterForm,
                    MembershipFilterForm, MembershipPlanForm, ReasonForm, ReviewForm,
                    ScheduleFilterForm, TrainerFilterForm, TrainingSessionForm, WorkoutTypeForm)
from .history import history_for, log_operation, notify, snapshot
from .models import (Booking, Favorite, Hall, HallCapacity, Membership, MembershipPlan, Notification,
                     OperationLog, Review, TrainingSession, WorkoutType)
from .selectors import clients_queryset, filter_sessions, sessions_queryset, trainers_with_rating

Action = OperationLog.Action


# ---------------------------------------------------------------------------
# Вспомогательные функции
# ---------------------------------------------------------------------------

def paginate(request, queryset, per_page=15):
    return Paginator(queryset, per_page).get_page(request.GET.get('page'))


def redirect_back(request, default):
    nxt = request.POST.get('next') or request.GET.get('next')
    if nxt and url_has_allowed_host_and_scheme(nxt, {request.get_host()}, request.is_secure()):
        return redirect(nxt)
    return redirect(default)


def run_action(request, func, *args, success='', default='/'):
    """Выполняет бизнес-операцию и показывает пользователю результат или текст ошибки."""
    try:
        func(*args)
    except ValidationError as exc:
        for msg in exc.messages:
            messages.error(request, msg)
    else:
        if success:
            messages.success(request, success)
    return redirect_back(request, default)


class LoggedFormMixin:
    """Пишет в журнал создание/изменение объекта через форму."""
    success_message = 'Сохранено.'

    def form_valid(self, form):
        is_new = form.instance.pk is None
        before = None if is_new else snapshot(type(form.instance).objects.get(pk=form.instance.pk))
        response = super().form_valid(form)
        log_operation(self.object, self.request.user, Action.CREATE if is_new else Action.UPDATE,
                      before=before)
        messages.success(self.request, self.success_message)
        return response


class SafeDeleteView(ManagerRequiredMixin, DeleteView):
    """Удаление с записью в журнал и понятным сообщением при наличии связанных данных."""
    template_name = 'club/confirm_delete.html'
    protected_message = 'Объект используется в других записях и не может быть удалён.'

    def form_valid(self, form):
        obj = self.get_object()
        try:
            with transaction.atomic():
                log_operation(obj, self.request.user, Action.DELETE)
                obj.delete()
        except ProtectedError:
            messages.error(self.request, self.protected_message)
            return redirect(self.get_success_url())
        messages.success(self.request, f'«{obj}» удалён.')
        return redirect(self.get_success_url())


# ---------------------------------------------------------------------------
# Главная
# ---------------------------------------------------------------------------

def home(request):
    now = timezone.now()
    upcoming = sessions_queryset().filter(
        status=TrainingSession.Status.SCHEDULED, start_at__gte=now).order_by('start_at')[:8]
    return render(request, 'club/home.html', {
        'upcoming': upcoming,
        'plans': MembershipPlan.objects.filter(is_active=True)[:6],
        'workouts': WorkoutType.objects.filter(is_active=True),
        'trainers_count': Trainer.objects.filter(is_active=True).count(),
    })


# ---------------------------------------------------------------------------
# Расписание
# ---------------------------------------------------------------------------

def schedule(request):
    form = ScheduleFilterForm(request.GET or None)
    data = form.cleaned_data if form.is_valid() else {}
    qs, date_from, date_to = filter_sessions(data, request.user)
    return render(request, 'club/schedule.html', {
        'form': form, 'page': paginate(request, qs, 20),
        'date_from': date_from, 'date_to': date_to,
    })


def session_detail(request, pk):
    session = get_object_or_404(sessions_queryset(), pk=pk)
    user = request.user
    ctx = {'session': session}
    if user.is_authenticated:
        ctx['can_manage'] = user.is_manager or (user.is_trainer and session.trainer.user_id == user.pk)
        if user.is_client:
            ctx['my_booking'] = session.bookings.filter(
                client=user, status__in=Booking.TAKEN_STATUSES).first()
        if ctx['can_manage']:
            ctx['roster'] = session.bookings.select_related('client', 'membership__plan').order_by(
                'status', 'client__last_name')
            ctx['cancel_form'] = ReasonForm()
        if user.is_manager:
            ctx['history'] = history_for(session)[:20]
    return render(request, 'club/session_detail.html', ctx)


class SessionCreate(ManagerRequiredMixin, LoggedFormMixin, CreateView):
    model = TrainingSession
    form_class = TrainingSessionForm
    template_name = 'club/form.html'
    extra_context = {'title': 'Новое занятие'}
    success_message = 'Занятие добавлено в расписание.'

    def form_valid(self, form):
        form.instance.created_by = self.request.user
        return super().form_valid(form)


class SessionUpdate(ManagerRequiredMixin, LoggedFormMixin, UpdateView):
    model = TrainingSession
    form_class = TrainingSessionForm
    template_name = 'club/form.html'
    extra_context = {'title': 'Изменение занятия'}

    def get_object(self, queryset=None):
        obj = super().get_object(queryset)
        if obj.status != TrainingSession.Status.SCHEDULED or obj.is_past:
            raise PermissionDenied('Прошедшие и отменённые занятия не редактируются.')
        return obj

    def form_valid(self, form):
        changed = bool({'trainer', 'hall', 'day', 'start_time', 'duration'} & set(form.changed_data))
        response = super().form_valid(form)
        if changed:
            for booking in self.object.bookings.filter(status=Booking.Status.BOOKED):
                notify(booking.client, f'Изменено занятие «{self.object}». Проверьте время и зал.',
                       self.object.get_absolute_url())
        return response


class SessionDelete(SafeDeleteView):
    model = TrainingSession
    success_url = reverse_lazy('club:schedule')

    def form_valid(self, form):
        if self.get_object().bookings.exists():
            messages.error(self.request, 'На занятие есть записи — его можно только отменить.')
            return redirect(self.get_object().get_absolute_url())
        return super().form_valid(form)


@require_POST
@login_required
def session_cancel(request, pk):
    session = get_object_or_404(TrainingSession, pk=pk)
    form = ReasonForm(request.POST)
    reason = form.cleaned_data['reason'] if form.is_valid() else ''
    return run_action(request, services.cancel_session, session, request.user, reason,
                      success='Занятие отменено, клиенты уведомлены.', default=session.get_absolute_url())


@require_POST
@login_required
def session_complete(request, pk):
    session = get_object_or_404(TrainingSession, pk=pk)
    return run_action(request, services.complete_session, session, request.user,
                      success='Занятие завершено.', default=session.get_absolute_url())


@require_POST
@role_required('client')
def session_book(request, pk):
    session = get_object_or_404(TrainingSession, pk=pk)
    return run_action(request, services.book_session, request.user, session,
                      success='Вы записаны на занятие.', default=session.get_absolute_url())


@require_POST
@login_required
def booking_cancel(request, pk):
    booking = get_object_or_404(Booking.objects.select_related('session'), pk=pk)
    return run_action(request, services.cancel_booking, booking, request.user,
                      request.POST.get('reason', '').strip()[:200],
                      success='Запись отменена.', default=booking.session.get_absolute_url())


@require_POST
@login_required
def booking_mark(request, pk):
    booking = get_object_or_404(Booking.objects.select_related('session__trainer'), pk=pk)
    return run_action(request, services.mark_attendance, booking, request.user,
                      request.POST.get('status'), default=booking.session.get_absolute_url())


# ---------------------------------------------------------------------------
# Тренеры и отзывы
# ---------------------------------------------------------------------------

def trainer_list(request):
    form = TrainerFilterForm(request.GET or None)
    qs = trainers_with_rating()
    if not (request.user.is_authenticated and request.user.is_manager):
        qs = qs.filter(is_active=True)
    order = 'name'
    if form.is_valid():
        q = form.cleaned_data['q']
        if q:
            qs = qs.filter(Q(user__last_name__icontains=q) | Q(user__first_name__icontains=q)
                           | Q(bio__icontains=q))
        if form.cleaned_data['workout_type']:
            qs = qs.filter(specializations=form.cleaned_data['workout_type'])
        order = form.cleaned_data['order'] or 'name'
    ordering = {
        'name': ['user__last_name', 'user__first_name'],
        '-rating': [F('rating').desc(nulls_last=True)],
        '-experience_years': ['-experience_years'],
    }[order]
    return render(request, 'club/trainer_list.html', {
        'form': form, 'page': paginate(request, qs.order_by(*ordering), 10)})


def trainer_detail(request, pk):
    trainer = get_object_or_404(trainers_with_rating(), pk=pk)
    user = request.user
    ctx = {
        'trainer': trainer,
        'upcoming': sessions_queryset().filter(trainer=trainer).upcoming()[:10],
        'reviews': paginate(request, trainer.reviews.select_related('client'), 10),
    }
    if user.is_authenticated and user.is_client:
        ctx['my_review'] = trainer.reviews.filter(client=user).first()
        if not ctx['my_review'] and services.can_review(user, trainer):
            ctx['review_form'] = ReviewForm()
    ctx['can_edit'] = user.is_authenticated and (
        user.is_manager or (user.is_trainer and trainer.user_id == user.pk))
    return render(request, 'club/trainer_detail.html', ctx)


@role_required('manager')
def trainer_create(request):
    form = TrainerCreateForm(request.POST or None, request.FILES or None)
    if request.method == 'POST' and form.is_valid():
        trainer = form.save()
        log_operation(trainer, request.user, Action.CREATE)
        messages.success(request, f'Тренер {trainer} добавлен. Логин: {trainer.user.username}.')
        return redirect(trainer)
    return render(request, 'club/form.html', {'form': form, 'title': 'Новый тренер'})


@login_required
def trainer_update(request, pk):
    trainer = get_object_or_404(Trainer, pk=pk)
    if request.user.is_manager:
        form_class = TrainerManagerForm
    elif request.user.is_trainer and trainer.user_id == request.user.pk:
        form_class = TrainerSelfForm
    else:
        raise PermissionDenied
    before = snapshot(trainer)
    form = form_class(request.POST or None, request.FILES or None, instance=trainer)
    if request.method == 'POST' and form.is_valid():
        form.save()
        log_operation(trainer, request.user, Action.UPDATE, before=before)
        messages.success(request, 'Анкета тренера сохранена.')
        return redirect(trainer)
    return render(request, 'club/form.html', {'form': form, 'title': f'Тренер: {trainer}'})


@require_POST
@role_required('client')
def review_create(request, trainer_pk):
    trainer = get_object_or_404(Trainer, pk=trainer_pk)
    if not services.can_review(request.user, trainer):
        messages.error(request, 'Отзыв можно оставить после посещения занятия у этого тренера.')
        return redirect(trainer)
    form = ReviewForm(request.POST)
    if form.is_valid():
        form.instance.client = request.user
        form.instance.trainer = trainer
        try:
            with transaction.atomic():
                form.save()
        except IntegrityError:
            messages.error(request, 'Вы уже оставили отзыв этому тренеру.')
        else:
            notify(trainer.user, f'Новый отзыв от {request.user}: {form.instance.rating}/5',
                   trainer.get_absolute_url())
            messages.success(request, 'Спасибо за отзыв!')
    else:
        for errors in form.errors.values():
            for e in errors:
                messages.error(request, e)
    return redirect(trainer)


@login_required
def review_update(request, pk):
    review = get_object_or_404(Review, pk=pk, client=request.user)
    form = ReviewForm(request.POST or None, instance=review)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Отзыв изменён.')
        return redirect(review.trainer)
    return render(request, 'club/form.html', {'form': form, 'title': f'Отзыв о тренере {review.trainer}'})


@require_POST
@login_required
def review_delete(request, pk):
    review = get_object_or_404(Review, pk=pk)
    if not (review.client_id == request.user.pk or request.user.is_manager):
        raise PermissionDenied
    review.delete()
    messages.success(request, 'Отзыв удалён.')
    return redirect(review.trainer)


# ---------------------------------------------------------------------------
# Виды тренировок и избранное
# ---------------------------------------------------------------------------

def workout_list(request):
    qs = WorkoutType.objects.annotate(
        upcoming_count=Count('sessions', filter=Q(sessions__start_at__gte=timezone.now(),
                                                  sessions__status=TrainingSession.Status.SCHEDULED)),
        trainers_count=Count('trainers', filter=Q(trainers__is_active=True), distinct=True),
    )
    if not (request.user.is_authenticated and request.user.is_manager):
        qs = qs.filter(is_active=True)
    q = request.GET.get('q', '').strip()
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(description__icontains=q))
    intensity = request.GET.get('intensity')
    if intensity in WorkoutType.Intensity.values:
        qs = qs.filter(intensity=intensity)
    favorites = set()
    if request.user.is_authenticated:
        favorites = set(request.user.favorites.values_list('workout_type_id', flat=True))
    return render(request, 'club/workout_list.html', {
        'workouts': qs, 'favorites': favorites, 'q': q, 'intensity': intensity,
        'intensities': WorkoutType.Intensity.choices})


def workout_detail(request, pk):
    workout = get_object_or_404(WorkoutType, pk=pk)
    return render(request, 'club/workout_detail.html', {
        'workout': workout,
        'upcoming': sessions_queryset().filter(workout_type=workout).upcoming()[:10],
        'plans': workout.plans.filter(is_active=True),
        'trainers': workout.trainers.filter(is_active=True).select_related('user'),
        'is_favorite': request.user.is_authenticated and
        request.user.favorites.filter(workout_type=workout).exists(),
    })


@require_POST
@role_required('client')
def favorite_toggle(request, pk):
    workout = get_object_or_404(WorkoutType, pk=pk)
    deleted, _ = Favorite.objects.filter(client=request.user, workout_type=workout).delete()
    if not deleted:
        Favorite.objects.create(client=request.user, workout_type=workout)
        messages.success(request, f'«{workout}» добавлено в избранное.')
    else:
        messages.success(request, f'«{workout}» удалено из избранного.')
    return redirect_back(request, workout.get_absolute_url())


class WorkoutCreate(ManagerRequiredMixin, LoggedFormMixin, CreateView):
    model = WorkoutType
    form_class = WorkoutTypeForm
    template_name = 'club/form.html'
    extra_context = {'title': 'Новый вид тренировки'}


class WorkoutUpdate(ManagerRequiredMixin, LoggedFormMixin, UpdateView):
    model = WorkoutType
    form_class = WorkoutTypeForm
    template_name = 'club/form.html'
    extra_context = {'title': 'Изменение вида тренировки'}


class WorkoutDelete(SafeDeleteView):
    model = WorkoutType
    success_url = reverse_lazy('club:workout_list')
    protected_message = 'По этому виду есть занятия в расписании — снимите отметку «Проводится».'


# ---------------------------------------------------------------------------
# Залы (только менеджер)
# ---------------------------------------------------------------------------

@role_required('manager')
def hall_list(request):
    halls = Hall.objects.annotate(
        upcoming=Count('sessions', filter=Q(sessions__start_at__gte=timezone.now(),
                                            sessions__status=TrainingSession.Status.SCHEDULED)))
    return render(request, 'club/hall_list.html', {
        'halls': halls, 'capacities': HallCapacity.objects.select_related('hall'),
    })


@role_required('manager')
def hall_capacity(request):
    return render(request, 'club/hall_capacity.html', {
        'capacities': HallCapacity.objects.select_related('hall'),
    })


class HallCreate(ManagerRequiredMixin, LoggedFormMixin, CreateView):
    model = Hall
    form_class = HallForm
    template_name = 'club/form.html'
    success_url = reverse_lazy('club:hall_list')
    extra_context = {'title': 'Новый зал'}


class HallUpdate(ManagerRequiredMixin, LoggedFormMixin, UpdateView):
    model = Hall
    form_class = HallForm
    template_name = 'club/form.html'
    success_url = reverse_lazy('club:hall_list')
    extra_context = {'title': 'Изменение зала'}


class HallDelete(SafeDeleteView):
    model = Hall
    success_url = reverse_lazy('club:hall_list')
    protected_message = 'В зале проводились или запланированы занятия — удалить нельзя.'


# ---------------------------------------------------------------------------
# Тарифы и абонементы
# ---------------------------------------------------------------------------

def plan_list(request):
    qs = MembershipPlan.objects.prefetch_related('workout_types')
    is_manager = request.user.is_authenticated and request.user.is_manager
    if is_manager:
        qs = qs.annotate(sold=Count('memberships', filter=~Q(memberships__status__in=[
            Membership.Status.PENDING, Membership.Status.CANCELLED])))
    else:
        qs = qs.filter(is_active=True)
    return render(request, 'club/plan_list.html', {'plans': qs})


def plan_detail(request, pk):
    plan = get_object_or_404(MembershipPlan.objects.prefetch_related('workout_types'), pk=pk)
    ctx = {'plan': plan}
    if request.user.is_authenticated and request.user.is_client:
        ctx['open_membership'] = request.user.memberships.open().first()
    if request.user.is_authenticated and request.user.is_manager:
        ctx['history'] = history_for(plan)[:20]
    return render(request, 'club/plan_detail.html', ctx)


@require_POST
@role_required('client')
def plan_buy(request, pk):
    plan = get_object_or_404(MembershipPlan, pk=pk)
    try:
        membership = services.request_membership(request.user, plan)
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
        return redirect(plan)
    messages.success(request, 'Заявка оформлена. Оплатите абонемент на ресепшене — менеджер его активирует.')
    return redirect(membership)


class PlanCreate(ManagerRequiredMixin, LoggedFormMixin, CreateView):
    model = MembershipPlan
    form_class = MembershipPlanForm
    template_name = 'club/form.html'
    extra_context = {'title': 'Новый тариф'}


class PlanUpdate(ManagerRequiredMixin, LoggedFormMixin, UpdateView):
    model = MembershipPlan
    form_class = MembershipPlanForm
    template_name = 'club/form.html'
    extra_context = {'title': 'Изменение тарифа'}


class PlanDelete(SafeDeleteView):
    model = MembershipPlan
    success_url = reverse_lazy('club:plan_list')
    protected_message = 'По тарифу уже оформлялись абонементы — снимите его с продажи.'


@role_required('manager')
def membership_list(request):
    form = MembershipFilterForm(request.GET or None)
    qs = Membership.objects.select_related('client', 'plan')
    if form.is_valid():
        q = form.cleaned_data['q']
        if q:
            qs = qs.filter(Q(client__last_name__icontains=q) | Q(client__first_name__icontains=q)
                           | Q(client__username__icontains=q) | Q(client__phone__icontains=q))
        if form.cleaned_data['status']:
            qs = qs.filter(status=form.cleaned_data['status'])
        if form.cleaned_data['plan']:
            qs = qs.filter(plan=form.cleaned_data['plan'])
    return render(request, 'club/membership_list.html', {'form': form, 'page': paginate(request, qs)})


@login_required
def membership_detail(request, pk):
    membership = get_object_or_404(Membership.objects.select_related('client', 'plan', 'activated_by'), pk=pk)
    if not (request.user.is_manager or membership.client_id == request.user.pk):
        raise PermissionDenied
    services.refresh_membership(membership)
    return render(request, 'club/membership_detail.html', {
        'm': membership,
        'bookings': membership.bookings.select_related('session__workout_type', 'session__trainer__user'),
        'history': history_for(membership),
        'activate_form': ActivateMembershipForm(),
    })


@require_POST
@role_required('manager')
def membership_activate(request, pk):
    membership = get_object_or_404(Membership, pk=pk)
    form = ActivateMembershipForm(request.POST)
    if not form.is_valid():
        messages.error(request, 'Укажите корректную дату начала.')
        return redirect(membership)
    return run_action(request, services.activate_membership, membership, request.user,
                      form.cleaned_data['start_date'], success='Абонемент активирован.',
                      default=membership.get_absolute_url())


@require_POST
@login_required
def membership_cancel(request, pk):
    membership = get_object_or_404(Membership, pk=pk)
    return run_action(request, services.cancel_membership, membership, request.user,
                      request.POST.get('reason', '').strip()[:200],
                      success='Абонемент отменён.', default=membership.get_absolute_url())


@require_POST
@login_required
def membership_freeze(request, pk):
    membership = get_object_or_404(Membership, pk=pk)
    return run_action(request, services.freeze_membership, membership, request.user,
                      success='Абонемент заморожен.', default=membership.get_absolute_url())


# ---------------------------------------------------------------------------
# Клиенты (менеджер)
# ---------------------------------------------------------------------------

@role_required('manager')
def client_list(request):
    form = ClientFilterForm(request.GET or None)
    qs = clients_queryset()
    if form.is_valid():
        q = form.cleaned_data['q']
        if q:
            qs = qs.filter(Q(last_name__icontains=q) | Q(first_name__icontains=q)
                           | Q(username__icontains=q) | Q(phone__icontains=q))
        flt = form.cleaned_data['membership']
        if flt == 'active':
            qs = qs.filter(has_active=True)
        elif flt == 'pending':
            qs = qs.filter(has_pending=True)
        elif flt == 'none':
            qs = qs.filter(has_active=False, has_pending=False)
    return render(request, 'club/client_list.html', {
        'form': form, 'page': paginate(request, qs.order_by('last_name', 'first_name'))})


@role_required('manager')
def client_detail(request, pk):
    client = get_object_or_404(clients_queryset(), pk=pk)
    bookings = client.bookings.select_related('session__workout_type', 'session__trainer__user')
    stats = bookings.aggregate(
        attended=Count('id', filter=Q(status=Booking.Status.ATTENDED)),
        missed=Count('id', filter=Q(status=Booking.Status.MISSED)),
        cancelled=Count('id', filter=Q(status=Booking.Status.CANCELLED)),
    )
    return render(request, 'club/client_detail.html', {
        'client': client, 'stats': stats,
        'memberships': client.memberships.select_related('plan'),
        'page': paginate(request, bookings, 15),
    })


# ---------------------------------------------------------------------------
# Журнал операций (менеджер)
# ---------------------------------------------------------------------------

@role_required('manager')
def log_list(request):
    form = LogFilterForm(request.GET or None)
    qs = OperationLog.objects.select_related('user', 'content_type')
    if form.is_valid():
        d = form.cleaned_data
        if d['model']:
            qs = qs.filter(content_type__model=d['model'])
        if d['action']:
            qs = qs.filter(action=d['action'])
        if d['user']:
            qs = qs.filter(Q(user__username__icontains=d['user']) | Q(user__last_name__icontains=d['user']))
        if d['date_from']:
            qs = qs.filter(created_at__date__gte=d['date_from'])
        if d['date_to']:
            qs = qs.filter(created_at__date__lte=d['date_to'])
    return render(request, 'club/log_list.html', {'form': form, 'page': paginate(request, qs, 25)})


@role_required('manager')
def log_detail(request, pk):
    entry = get_object_or_404(OperationLog.objects.select_related('user', 'content_type'), pk=pk)
    timeline = OperationLog.objects.filter(
        content_type=entry.content_type, object_id=entry.object_id).select_related('user')
    obj = entry.obj  # None, если объект удалён
    return render(request, 'club/log_detail.html', {
        'entry': entry, 'timeline': timeline, 'obj': obj,
        'obj_url': obj.get_absolute_url() if obj is not None and hasattr(obj, 'get_absolute_url') else '',
    })


# ---------------------------------------------------------------------------
# Уведомления
# ---------------------------------------------------------------------------

@login_required
def notification_list(request):
    if request.method == 'POST':
        request.user.notifications.filter(is_read=False).update(is_read=True)
        messages.success(request, 'Все уведомления отмечены прочитанными.')
        return redirect('club:notifications')
    return render(request, 'club/notifications.html', {
        'page': paginate(request, request.user.notifications.all(), 20)})


@login_required
def notification_open(request, pk):
    n = get_object_or_404(Notification, pk=pk, user=request.user)
    n.is_read = True
    n.save(update_fields=['is_read'])
    if n.url and url_has_allowed_host_and_scheme(n.url, {request.get_host()}):
        return redirect(n.url)
    return redirect('club:notifications')
