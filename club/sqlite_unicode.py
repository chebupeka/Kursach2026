"""Регистронезависимый поиск по кириллице в SQLite.

Встроенный оператор LIKE в SQLite сравнивает без учёта регистра только латинские буквы,
поэтому запрос icontains('пушкин') не находит «Пушкин». При открытии соединения
регистрируем свою функцию like(), которая приводит обе строки к одному регистру
средствами Python (str.casefold) и работает для любого алфавита.
"""
import re
from functools import lru_cache

from django.db.backends.signals import connection_created


@lru_cache(maxsize=512)
def _pattern_to_regex(pattern, escape):
    parts, i = [], 0
    while i < len(pattern):
        ch = pattern[i]
        if escape and ch == escape and i + 1 < len(pattern):
            parts.append(re.escape(pattern[i + 1]))
            i += 2
            continue
        parts.append('.*' if ch == '%' else '.' if ch == '_' else re.escape(ch))
        i += 1
    return re.compile(''.join(parts), re.DOTALL)


def unicode_like(pattern, value, escape=None):
    if pattern is None or value is None:
        return None
    regex = _pattern_to_regex(str(pattern).casefold(), escape)
    return regex.fullmatch(str(value).casefold()) is not None


def register(sender, connection, **kwargs):
    if connection.vendor == 'sqlite':
        connection.connection.create_function('like', 2, unicode_like, deterministic=True)
        connection.connection.create_function('like', 3, unicode_like, deterministic=True)


def setup():
    connection_created.connect(register, dispatch_uid='sqlite_unicode_like')
