from datetime import timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import Trainer, User
from club import services
from club.models import (Booking, Hall, Membership, MembershipPlan, OperationLog, TrainingSession,
                         WorkoutType)


class ClubTestCase(TestCase):
    """Общие данные: тренер, зал, два вида тренировок, тариф на 2 посещения, клиент."""

    @classmethod
    def setUpTestData(cls):
        cls.manager = User.objects.create_user('m', password='x', role=User.Role.MANAGER)
        cls.client_user = User.objects.create_user('c', password='x', role=User.Role.CLIENT)
        cls.other_client = User.objects.create_user('c2', password='x', role=User.Role.CLIENT)
        tuser = User.objects.create_user('t', password='x', role=User.Role.TRAINER)
        cls.yoga = WorkoutType.objects.create(name='Йога', duration_minutes=60)
        cls.box = WorkoutType.objects.create(name='Бокс', duration_minutes=60)
        cls.trainer = Trainer.objects.create(user=tuser)
        cls.trainer.specializations.set([cls.yoga])
        cls.hall = Hall.objects.create(name='Зал', capacity=10)
        cls.plan = MembershipPlan.objects.create(name='2 занятия', price=1000, duration_days=30,
                                                 visits_limit=2, freeze_days=7)
        cls.plan.workout_types.set([cls.yoga])

    def make_session(self, hours=24, capacity=5, workout=None, trainer=None):
        start = timezone.now() + timedelta(hours=hours)
        return TrainingSession.objects.create(
            workout_type=workout or self.yoga, trainer=trainer or self.trainer, hall=self.hall,
            start_at=start, end_at=start + timedelta(hours=1), capacity=capacity)

    def active_membership(self, client=None):
        m = services.request_membership(client or self.client_user, self.plan)
        return services.activate_membership(m, self.manager)


class MembershipTests(ClubTestCase):
    def test_request_and_activate(self):
        m = services.request_membership(self.client_user, self.plan)
        self.assertEqual(m.status, Membership.Status.PENDING)
        self.assertEqual(m.price, self.plan.price)
        services.activate_membership(m, self.manager)
        m.refresh_from_db()
        self.assertEqual(m.status, Membership.Status.ACTIVE)
        self.assertEqual(m.visits_left, 2)
        self.assertEqual((m.end_date - m.start_date).days, 29)
        self.assertEqual(OperationLog.objects.filter(object_id=m.pk).count(), 2)

    def test_second_open_membership_forbidden(self):
        services.request_membership(self.client_user, self.plan)
        with self.assertRaises(ValidationError):
            services.request_membership(self.client_user, self.plan)

    def test_only_manager_activates(self):
        m = services.request_membership(self.client_user, self.plan)
        with self.assertRaises(PermissionDenied):
            services.activate_membership(m, self.client_user)

    def test_client_cannot_cancel_paid_membership(self):
        m = self.active_membership()
        with self.assertRaises(ValidationError):
            services.cancel_membership(m, self.client_user)

    def test_expired_by_date(self):
        m = self.active_membership()
        today = timezone.localdate()
        Membership.objects.filter(pk=m.pk).update(start_date=today - timedelta(days=30),
                                                  end_date=today - timedelta(days=1))
        m.refresh_from_db()
        services.refresh_membership(m)
        self.assertEqual(m.status, Membership.Status.EXPIRED)

    def test_freeze_extends_end_date_once(self):
        m = self.active_membership()
        end = m.end_date
        services.freeze_membership(m, self.client_user)
        self.assertEqual(m.status, Membership.Status.FROZEN)
        self.assertEqual(m.end_date, end + timedelta(days=7))
        with self.assertRaises(ValidationError):
            services.freeze_membership(m, self.client_user)


class BookingTests(ClubTestCase):
    def test_booking_requires_membership(self):
        with self.assertRaisesMessage(ValidationError, 'Нет действующего абонемента'):
            services.book_session(self.client_user, self.make_session())

    def test_booking_ok_and_no_duplicates(self):
        self.active_membership()
        s = self.make_session()
        services.book_session(self.client_user, s)
        with self.assertRaises(ValidationError):
            services.book_session(self.client_user, s)

    def test_plan_must_cover_workout(self):
        self.trainer.specializations.add(self.box)
        self.active_membership()
        with self.assertRaisesMessage(ValidationError, 'не включает'):
            services.book_session(self.client_user, self.make_session(workout=self.box))

    def test_no_free_places(self):
        self.active_membership()
        self.active_membership(self.other_client)
        s = self.make_session(capacity=1)
        services.book_session(self.other_client, s)
        with self.assertRaisesMessage(ValidationError, 'Свободных мест нет'):
            services.book_session(self.client_user, s)

    def test_visits_limit_counts_reserved(self):
        self.active_membership()
        services.book_session(self.client_user, self.make_session(hours=24))
        services.book_session(self.client_user, self.make_session(hours=48))
        with self.assertRaisesMessage(ValidationError, 'израсходованы'):
            services.book_session(self.client_user, self.make_session(hours=72))

    def test_cancel_too_late(self):
        self.active_membership()
        b = services.book_session(self.client_user, self.make_session(hours=1))
        with self.assertRaises(ValidationError):
            services.cancel_booking(b, self.client_user)
        services.cancel_booking(b, self.manager)  # менеджер может
        self.assertEqual(b.status, Booking.Status.CANCELLED)

    def test_attendance_decrements_visits_and_expires(self):
        m = self.active_membership()
        b1 = services.book_session(self.client_user, self.make_session(hours=24))
        b2 = services.book_session(self.client_user, self.make_session(hours=48))
        past = timezone.now() - timedelta(hours=2)
        TrainingSession.objects.filter(pk__in=[b1.session_id, b2.session_id]).update(
            start_at=past, end_at=past + timedelta(hours=1))
        b1.refresh_from_db()
        b2.refresh_from_db()
        services.mark_attendance(b1, self.trainer.user, Booking.Status.ATTENDED)
        m.refresh_from_db()
        self.assertEqual(m.visits_left, 1)
        services.mark_attendance(b2, self.trainer.user, Booking.Status.MISSED)
        m.refresh_from_db()
        self.assertEqual(m.visits_left, 0)
        self.assertEqual(m.status, Membership.Status.EXPIRED)

    def test_only_own_trainer_marks(self):
        other = Trainer.objects.create(user=User.objects.create_user('t2', password='x', role='trainer'))
        self.active_membership()
        b = services.book_session(self.client_user, self.make_session())
        with self.assertRaises(PermissionDenied):
            services.mark_attendance(b, other.user, Booking.Status.ATTENDED)

    def test_cancel_session_cancels_bookings(self):
        self.active_membership()
        s = self.make_session()
        b = services.book_session(self.client_user, s)
        services.cancel_session(s, self.manager, 'Ремонт')
        b.refresh_from_db()
        self.assertEqual(b.status, Booking.Status.CANCELLED)
        self.assertTrue(self.client_user.notifications.exists())


class SearchTests(ClubTestCase):
    def test_cyrillic_search_ignores_case(self):
        """Поиск «йога» находит занятия «Йога» (LIKE в SQLite по умолчанию учитывает регистр кириллицы)."""
        from club.selectors import filter_sessions
        s = self.make_session()
        qs, _, _ = filter_sessions({'q': 'йога'}, self.manager)
        self.assertEqual(list(qs), [s])


class ScheduleRulesTests(ClubTestCase):
    def test_trainer_overlap(self):
        self.make_session(hours=24)
        s = TrainingSession(workout_type=self.yoga, trainer=self.trainer,
                            hall=Hall.objects.create(name='Зал 2', capacity=10),
                            start_at=timezone.now() + timedelta(hours=24, minutes=30),
                            end_at=timezone.now() + timedelta(hours=25, minutes=30), capacity=5)
        with self.assertRaises(ValidationError) as ctx:
            s.full_clean()
        self.assertIn('trainer', ctx.exception.message_dict)

    def test_trainer_must_be_qualified(self):
        start = timezone.now() + timedelta(days=2)
        s = TrainingSession(workout_type=self.box, trainer=self.trainer, hall=self.hall,
                            start_at=start, end_at=start + timedelta(hours=1), capacity=5)
        with self.assertRaises(ValidationError):
            s.full_clean()

    def test_capacity_not_more_than_hall(self):
        start = timezone.now() + timedelta(days=2)
        s = TrainingSession(workout_type=self.yoga, trainer=self.trainer, hall=self.hall,
                            start_at=start, end_at=start + timedelta(hours=1), capacity=50)
        with self.assertRaises(ValidationError):
            s.full_clean()


class AccessTests(ClubTestCase):
    def test_guest_redirected_from_cabinet(self):
        r = self.client.get(reverse('accounts:cabinet'))
        self.assertEqual(r.status_code, 302)

    def test_client_has_no_manager_pages(self):
        self.client.force_login(self.client_user)
        for name in ('club:client_list', 'club:membership_list', 'club:log_list', 'reports:dashboard',
                     'club:session_add'):
            self.assertEqual(self.client.get(reverse(name)).status_code, 403, name)

    def test_client_cannot_see_foreign_membership(self):
        m = services.request_membership(self.other_client, self.plan)
        self.client.force_login(self.client_user)
        self.assertEqual(self.client.get(m.get_absolute_url()).status_code, 403)

    def test_manager_pages_open(self):
        self.client.force_login(self.manager)
        for name in ('club:client_list', 'club:membership_list', 'club:log_list', 'reports:dashboard',
                     'club:session_add', 'club:hall_list', 'accounts:cabinet'):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)

    def test_public_pages_open(self):
        self.make_session()
        for name in ('club:home', 'club:schedule', 'club:trainer_list', 'club:workout_list',
                     'club:plan_list', 'accounts:register', 'accounts:login'):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)

    def test_register_creates_client(self):
        r = self.client.post(reverse('accounts:register'), {
            'username': 'newuser', 'last_name': 'Тестов', 'first_name': 'Тест', 'email': 'n@x.ru',
            'phone': '+79990001122', 'birth_date': '2000-01-01',
            'password1': 'Strong-pass-123', 'password2': 'Strong-pass-123'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(User.objects.get(username='newuser').role, User.Role.CLIENT)

    def test_register_rejects_bad_data(self):
        r = self.client.post(reverse('accounts:register'), {
            'username': 'kid', 'last_name': 'А', 'first_name': 'Б', 'email': 'bad',
            'phone': '123', 'birth_date': (timezone.localdate() - timedelta(days=365 * 5)).isoformat(),
            'password1': '1', 'password2': '2'})
        self.assertEqual(r.status_code, 200)
        form = r.context['form']
        for field in ('email', 'phone', 'birth_date', 'password2'):
            self.assertIn(field, form.errors)
