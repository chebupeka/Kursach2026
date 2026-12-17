from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import Trainer, User


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    list_display = ('username', 'last_name', 'first_name', 'role', 'phone', 'email', 'is_active')
    list_filter = ('role', 'is_active', 'is_staff')
    search_fields = ('username', 'last_name', 'first_name', 'phone', 'email')
    fieldsets = BaseUserAdmin.fieldsets + (
        ('Данные клуба', {'fields': ('role', 'patronymic', 'phone', 'birth_date', 'avatar')}),
    )
    add_fieldsets = BaseUserAdmin.add_fieldsets + (
        ('Данные клуба', {'fields': ('role', 'last_name', 'first_name', 'phone')}),
    )


@admin.register(Trainer)
class TrainerAdmin(admin.ModelAdmin):
    list_display = ('user', 'experience_years', 'is_active', 'specialization_list')
    list_filter = ('is_active', 'specializations')
    search_fields = ('user__last_name', 'user__first_name')
    filter_horizontal = ('specializations',)
    autocomplete_fields = ('user',)

    @admin.display(description='Специализации')
    def specialization_list(self, obj):
        return ', '.join(s.name for s in obj.specializations.all())

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('user').prefetch_related('specializations')
