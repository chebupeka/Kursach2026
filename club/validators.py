from django.conf import settings
from django.core.exceptions import ValidationError


def validate_image_size(file):
    """Запрещает загрузку изображений больше MAX_IMAGE_SIZE."""
    limit = getattr(settings, 'MAX_IMAGE_SIZE', 2 * 1024 * 1024)
    if file and file.size > limit:
        raise ValidationError(f'Размер файла не должен превышать {limit // (1024 * 1024)} МБ.')
