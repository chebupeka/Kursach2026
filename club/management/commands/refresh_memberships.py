from django.core.management.base import BaseCommand

from club.services import refresh_all_memberships


class Command(BaseCommand):
    help = 'Обновляет статусы абонементов (окончание срока, конец заморозки). Запускать раз в сутки.'

    def handle(self, *args, **options):
        changed = refresh_all_memberships()
        self.stdout.write(self.style.SUCCESS(f'Изменено абонементов: {changed}'))
