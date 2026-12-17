from django.apps import AppConfig


class ClubConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'club'
    verbose_name = 'Спортивный клуб'

    def ready(self):
        from . import sqlite_unicode
        sqlite_unicode.setup()
