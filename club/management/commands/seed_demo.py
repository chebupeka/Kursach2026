"""Заполнение базы демонстрационными данными.

python manage.py seed_demo          — заполнить пустую базу
python manage.py seed_demo --flush  — удалить данные клуба и заполнить заново
"""
import random
from datetime import datetime, time, timedelta

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from accounts.models import Trainer, User
from club import services
from club.history import log_operation, notify
from club.models import (Booking, Favorite, Hall, Membership, MembershipPlan, Notification,
                         OperationLog, Review, TrainingSession, WorkoutType)

PASSWORD = 'sport12345'
PAST_DAYS = 45
FUTURE_DAYS = 14

WORKOUTS = [
    ('Йога', 'low', 60, 'Хатха-йога для любого уровня подготовки: асаны, дыхание, расслабление.'),
    ('Пилатес', 'low', 55, 'Укрепление мышц кора, осанка, контроль движений.'),
    ('Стретчинг', 'low', 45, 'Растяжка всех групп мышц, улучшение подвижности суставов.'),
    ('Функциональный тренинг', 'medium', 60, 'Упражнения с собственным весом и инвентарём.'),
    ('Кроссфит', 'high', 60, 'Высокоинтенсивные круговые тренировки.'),
    ('Бокс', 'high', 90, 'Техника ударов, работа на мешках и в парах.'),
]

HALLS = [('Большой зал', 20, 'Зал для функциональных тренировок'),
         ('Малый зал', 12, 'Зал с ковриками, для йоги и растяжки'),
         ('Ринг', 10, 'Боксёрский ринг и мешки')]

TRAINERS = [
    ('smirnova', 'Смирнова', 'Анна', 'Сергеевна', '1990-04-12', 8, ['Йога', 'Пилатес', 'Стретчинг'],
     'Сертифицированный инструктор по йоге и пилатесу.'),
    ('kozlov', 'Козлов', 'Дмитрий', 'Игоревич', '1987-09-03', 12, ['Функциональный тренинг', 'Кроссфит'],
     'Мастер спорта по тяжёлой атлетике, тренер по кроссфиту.'),
    ('volkov', 'Волков', 'Артём', 'Олегович', '1993-01-25', 6, ['Бокс', 'Функциональный тренинг'],
     'КМС по боксу, работает со взрослыми и подростками.'),
    ('morozova', 'Морозова', 'Елена', 'Викторовна', '1995-07-19', 4, ['Стретчинг', 'Пилатес', 'Йога'],
     'Инструктор групповых программ, специалист по растяжке.'),
]

# (час, минута, вид тренировки, логин тренера, зал, только будни)
DAY_SLOTS = [
    (8, 0, 'Йога', 'smirnova', 'Малый зал', False),
    (10, 0, 'Пилатес', 'morozova', 'Малый зал', False),
    (12, 0, 'Стретчинг', 'morozova', 'Малый зал', True),
    (18, 0, 'Функциональный тренинг', 'kozlov', 'Большой зал', True),
    (18, 30, 'Бокс', 'volkov', 'Ринг', False),
    (19, 0, 'Йога', 'morozova', 'Малый зал', True),
    (19, 30, 'Кроссфит', 'kozlov', 'Большой зал', False),
    (20, 0, 'Стретчинг', 'smirnova', 'Малый зал', True),
]

PLANS = [
    ('Разовое посещение', 700, 7, 1, 0, None, 'Одно занятие любого вида в течение недели.'),
    ('8 занятий', 3200, 30, 8, 7, None, 'Восемь групповых занятий в течение месяца.'),
    ('Безлимит на месяц', 5500, 30, None, 14, None, 'Любые занятия без ограничений, 30 дней.'),
    ('Безлимит на 3 месяца', 14000, 90, None, 30, None, 'Самый выгодный вариант для регулярных тренировок.'),
    ('Единоборства', 4000, 30, 12, 7, ['Бокс', 'Функциональный тренинг'], 'Бокс и ОФП, 12 занятий.'),
    ('Мягкий фитнес', 3000, 30, 10, 7, ['Йога', 'Пилатес', 'Стретчинг'], 'Йога, пилатес и растяжка.'),
]

CLIENTS = [
    ('ivanov', 'Иванов', 'Сергей', 'Петрович'), ('petrova', 'Петрова', 'Мария', 'Андреевна'),
    ('sidorov', 'Сидоров', 'Алексей', 'Николаевич'), ('kuznetsova', 'Кузнецова', 'Ольга', 'Ивановна'),
    ('popov', 'Попов', 'Никита', 'Сергеевич'), ('vasileva', 'Васильева', 'Дарья', 'Олеговна'),
    ('sokolov', 'Соколов', 'Иван', 'Дмитриевич'), ('mikhailova', 'Михайлова', 'Анастасия', 'Павловна'),
    ('novikov', 'Новиков', 'Егор', 'Александрович'), ('fedorova', 'Фёдорова', 'Екатерина', 'Юрьевна'),
    ('egorov', 'Егоров', 'Павел', 'Викторович'), ('nikitina', 'Никитина', 'Полина', 'Сергеевна'),
]

REVIEW_TEXTS = [
    'Отличный тренер, всё понятно объясняет и следит за техникой.',
    'Занятия проходят интересно, нагрузка подобрана хорошо.',
    'Хорошая тренировка, но иногда в зале слишком много людей.',
    'Очень внимательный тренер, помог разобраться с упражнениями.',
    'Нравится атмосфера на занятиях, хожу регулярно.',
]


def aware(day, hour, minute=0):
    return timezone.make_aware(datetime.combine(day, time(hour, minute)))


class Command(BaseCommand):
    help = 'Заполняет базу демонстрационными данными спортивного клуба'

    def add_arguments(self, parser):
        parser.add_argument('--flush', action='store_true', help='удалить существующие данные клуба')

    @transaction.atomic
    def handle(self, *args, **options):
        if options['flush']:
            for model in (OperationLog, Notification, Review, Favorite, Booking, Membership,
                          TrainingSession, MembershipPlan, Trainer, Hall, WorkoutType):
                model.objects.all().delete()
            User.objects.exclude(is_superuser=True).delete()
            User.objects.filter(username='admin').delete()
        elif WorkoutType.objects.exists():
            self.stdout.write(self.style.WARNING('Данные уже есть. Используйте --flush для пересоздания.'))
            return

        random.seed(12)
        self.today = timezone.localdate()
        self.create_users_and_refs()
        self.create_schedule()
        self.create_memberships_and_visits()
        self.create_future_bookings()
        self.create_extras()
        self.stdout.write(self.style.SUCCESS(
            f'Готово. Пароль всех демо-пользователей: {PASSWORD}. '
            f'Логины: admin, manager, {", ".join(t[0] for t in TRAINERS)}, {", ".join(c[0] for c in CLIENTS)}'))

    # -----------------------------------------------------------------
    def create_users_and_refs(self):
        admin = User.objects.create_superuser('admin', 'admin@club.local', PASSWORD,
                                              role=User.Role.MANAGER, last_name='Администратор',
                                              first_name='Системный')
        self.manager = User.objects.create_user(
            'manager', 'manager@club.local', PASSWORD, role=User.Role.MANAGER,
            last_name='Орлова', first_name='Наталья', patronymic='Михайловна', phone='+79001000001')
        self.admin = admin

        self.workouts = {}
        for name, intensity, minutes, descr in WORKOUTS:
            self.workouts[name] = WorkoutType.objects.create(
                name=name, intensity=intensity, duration_minutes=minutes, description=descr)
        self.halls = {name: Hall.objects.create(name=name, capacity=cap, description=d)
                      for name, cap, d in HALLS}

        self.trainers = {}
        for i, (login, last, first, patr, birth, exp, specs, bio) in enumerate(TRAINERS):
            user = User.objects.create_user(
                login, f'{login}@club.local', PASSWORD, role=User.Role.TRAINER,
                last_name=last, first_name=first, patronymic=patr, birth_date=birth,
                phone=f'+7900200000{i}')
            trainer = Trainer.objects.create(user=user, bio=bio, experience_years=exp)
            trainer.specializations.set([self.workouts[s] for s in specs])
            self.trainers[login] = trainer

        self.plans = []
        for name, price, days, visits, freeze, types, descr in PLANS:
            plan = MembershipPlan.objects.create(
                name=name, price=price, duration_days=days, visits_limit=visits,
                freeze_days=freeze, description=descr)
            plan.workout_types.set([self.workouts[t] for t in types] if types else self.workouts.values())
            self.plans.append(plan)

        self.clients = []
        for i, (login, last, first, patr) in enumerate(CLIENTS):
            self.clients.append(User.objects.create_user(
                login, f'{login}@mail.local', PASSWORD, role=User.Role.CLIENT,
                last_name=last, first_name=first, patronymic=patr,
                birth_date=f'{random.randint(1975, 2005)}-0{random.randint(1, 9)}-1{random.randint(0, 9)}',
                phone=f'+7910{3000000 + i:07d}'))

    def create_schedule(self):
        self.sessions = []
        for offset in range(-PAST_DAYS, FUTURE_DAYS + 1):
            day = self.today + timedelta(days=offset)
            weekend = day.isoweekday() >= 6
            for hour, minute, wname, tlogin, hname, weekdays_only in DAY_SLOTS:
                if weekend and weekdays_only:
                    continue
                workout, hall = self.workouts[wname], self.halls[hname]
                start = aware(day, hour, minute)
                s = TrainingSession(
                    workout_type=workout, trainer=self.trainers[tlogin], hall=hall,
                    start_at=start, end_at=start + timedelta(minutes=workout.duration_minutes),
                    capacity=hall.capacity if hall.capacity <= 12 else 16, created_by=self.manager)
                s.full_clean()  # проверка пересечений и квалификации тренера
                s.save()
                self.sessions.append(s)
        # одно будущее занятие отменено тренером
        future = [s for s in self.sessions if s.start_at > timezone.now() + timedelta(days=3)]
        services.cancel_session(future[0], future[0].trainer.user, 'Тренер на соревнованиях')

    def _activate(self, client, plan, start):
        m = Membership.objects.create(client=client, plan=plan, price=plan.price)
        log_operation(m, client, OperationLog.Action.CREATE, new_status=m.get_status_display(),
                      comment='Заявка клиента')
        m.status = Membership.Status.ACTIVE
        m.start_date = start
        m.end_date = start + timedelta(days=plan.duration_days - 1)
        m.visits_left = plan.visits_limit
        m.activated_by = self.manager
        m.paid_at = aware(start, 9)
        m.save()
        log_operation(m, self.manager, OperationLog.Action.STATUS, old_status='Ожидает оплаты',
                      new_status='Действует', comment='Оплата подтверждена')
        OperationLog.objects.filter(object_id=m.pk, content_type__model='membership').update(
            created_at=m.paid_at)
        return m

    def create_memberships_and_visits(self):
        p = {plan.name: plan for plan in self.plans}
        # (клиент, [(тариф, день начала относительно сегодня)])
        plan_map = [
            (0, [('Безлимит на месяц', -45), ('Безлимит на месяц', -15)]),
            (1, [('8 занятий', -44), ('Мягкий фитнес', -12)]),
            (2, [('Единоборства', -40), ('Единоборства', -10)]),
            (3, [('Безлимит на 3 месяца', -42)]),
            (4, [('8 занятий', -38), ('Безлимит на месяц', -8)]),
            (5, [('Мягкий фитнес', -35), ('Мягкий фитнес', -5)]),
            (6, [('Единоборства', -20)]),
            (7, [('Безлимит на месяц', -18)]),
            (8, [('8 занятий', -14)]),
            (9, [('Разовое посещение', -30)]),
        ]
        now = timezone.now()
        past_sessions = [s for s in self.sessions if s.start_at < now and s.status == 'scheduled']
        for idx, items in plan_map:
            client = self.clients[idx]
            for plan_name, offset in items:
                m = self._activate(client, p[plan_name], self.today + timedelta(days=offset))
                allowed = set(m.plan.workout_types.values_list('pk', flat=True))
                candidates = [s for s in past_sessions
                              if m.start_date <= timezone.localtime(s.start_at).date() <= m.end_date
                              and s.workout_type_id in allowed]
                random.shuffle(candidates)
                want = len(candidates) // 14 + 1
                used_days = set()
                for s in candidates:
                    if want == 0 or (m.visits_left is not None and m.visits_left == 0):
                        break
                    day = timezone.localtime(s.start_at).date()
                    if day in used_days or s.bookings.count() >= s.capacity:
                        continue
                    used_days.add(day)
                    is_today = day == self.today
                    roll = random.random()
                    if is_today:
                        status = Booking.Status.BOOKED   # сегодняшние — тренер ещё не отметил
                    elif roll < 0.85:
                        status = Booking.Status.ATTENDED
                    elif roll < 0.95:
                        status = Booking.Status.MISSED
                    else:
                        status = Booking.Status.CANCELLED
                    Booking.objects.create(
                        client=client, session=s, membership=m, status=status,
                        marked_by=s.trainer.user if status in ('attended', 'missed') else None,
                        cancel_reason='Отменена клиентом' if status == 'cancelled' else '')
                    if status in ('attended', 'missed') and m.visits_left is not None:
                        m.visits_left -= 1
                    want -= 1
                m.save()
                services.refresh_membership(m)

        # прошедшие дни — занятия проведены; сегодняшние остаются неотмеченными
        TrainingSession.objects.filter(start_at__date__lt=self.today,
                                       status=TrainingSession.Status.SCHEDULED).update(
            status=TrainingSession.Status.COMPLETED)

        # заявки, ожидающие оплаты
        services.request_membership(self.clients[10], p['8 занятий'])
        services.request_membership(self.clients[11], p['Безлимит на месяц'])

    def create_future_bookings(self):
        future = list(TrainingSession.objects.filter(
            start_at__gt=timezone.now() + timedelta(hours=3), status='scheduled',
            start_at__lt=timezone.now() + timedelta(days=7)))
        for client in self.clients[:9]:
            random.shuffle(future)
            made = 0
            for s in future:
                if made >= 3:
                    break
                try:
                    services.book_session(client, s)
                    made += 1
                except ValidationError:
                    continue
        # клиент заморозил абонемент
        m = self.clients[8].memberships.filter(status='active').first()
        if m:
            services.freeze_membership(m, self.clients[8])

    def create_extras(self):
        for client in self.clients:
            attended_trainers = Trainer.objects.filter(
                sessions__bookings__client=client, sessions__bookings__status='attended').distinct()
            for trainer in attended_trainers:
                if random.random() < 0.5:
                    Review.objects.create(client=client, trainer=trainer, rating=random.choice([3, 4, 4, 5, 5, 5]),
                                          text=random.choice(REVIEW_TEXTS))
            for w in random.sample(list(self.workouts.values()), 2):
                Favorite.objects.create(client=client, workout_type=w)
        notify(self.clients[0], 'Добро пожаловать в клуб! Расписание обновляется каждую неделю.', '/schedule/')
