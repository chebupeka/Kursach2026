from django.contrib import admin, messages
from django.core.exceptions import ValidationError

from . import services
from .models import (Booking, Favorite, Hall, HallCapacity, Membership, MembershipPlan, Notification,
                     OperationLog, Review, TrainingSession, WorkoutType)


@admin.register(WorkoutType)
class WorkoutTypeAdmin(admin.ModelAdmin):
    list_display = ('name', 'intensity', 'duration_minutes', 'is_active')
    list_filter = ('intensity', 'is_active')
    search_fields = ('name',)


@admin.register(HallCapacity)
class HallCapacityAdmin(admin.ModelAdmin):
    list_display = ('hall_name', 'year', 'capacity')
    list_filter = ('year', 'hall')
    search_fields = ('hall__name',)
    list_select_related = ('hall',)

    @admin.display(description='Название зала', ordering='hall__name')
    def hall_name(self, obj):
        return obj.hall.name


class HallCapacityInline(admin.TabularInline):
    model = HallCapacity
    extra = 1


@admin.register(Hall)
class HallAdmin(admin.ModelAdmin):
    inlines = (HallCapacityInline,)
    list_display = ('name', 'capacity')
    search_fields = ('name',)


@admin.register(MembershipPlan)
class MembershipPlanAdmin(admin.ModelAdmin):
    list_display = ('name', 'price', 'duration_days', 'visits_limit', 'freeze_days', 'is_active')
    list_filter = ('is_active', 'workout_types')
    list_editable = ('is_active',)
    filter_horizontal = ('workout_types',)
    search_fields = ('name',)


class BookingInline(admin.TabularInline):
    model = Booking
    extra = 0
    fields = ('client', 'membership', 'status', 'marked_by', 'created_at')
    readonly_fields = ('client', 'membership', 'status', 'marked_by', 'created_at')
    can_delete = False
    show_change_link = True

    def has_add_permission(self, request, obj=None):
        return False  # записи создаются только через сайт (с проверкой правил)


@admin.register(TrainingSession)
class TrainingSessionAdmin(admin.ModelAdmin):
    list_display = ('workout_type', 'start_at', 'end_at', 'trainer', 'hall', 'capacity',
                    'booked', 'status')
    list_filter = ('status', 'workout_type', 'hall', 'trainer')
    date_hierarchy = 'start_at'
    search_fields = ('workout_type__name', 'trainer__user__last_name', 'note')
    autocomplete_fields = ('trainer',)
    inlines = [BookingInline]

    def get_queryset(self, request):
        return super().get_queryset(request).select_related(
            'workout_type', 'trainer__user', 'hall').with_load()

    @admin.display(description='Записано', ordering='booked_count')
    def booked(self, obj):
        return obj.booked_count


@admin.register(Membership)
class MembershipAdmin(admin.ModelAdmin):
    list_display = ('client', 'plan', 'status', 'start_date', 'end_date', 'visits_left', 'price',
                    'created_at')
    list_filter = ('status', 'plan')
    search_fields = ('client__last_name', 'client__username', 'client__phone')
    readonly_fields = ('status', 'activated_by', 'paid_at', 'created_at', 'freeze_used', 'frozen_until')
    autocomplete_fields = ('client',)
    actions = ['activate', 'refresh']

    @admin.action(description='Подтвердить оплату (активировать с сегодняшнего дня)')
    def activate(self, request, queryset):
        done = 0
        for m in queryset:
            try:
                services.activate_membership(m, request.user)
                done += 1
            except ValidationError as exc:
                self.message_user(request, f'{m}: {" ".join(exc.messages)}', messages.WARNING)
        self.message_user(request, f'Активировано абонементов: {done}.')

    @admin.action(description='Обновить статусы по датам')
    def refresh(self, request, queryset):
        for m in queryset:
            services.refresh_membership(m)
        self.message_user(request, 'Статусы обновлены.')


@admin.register(Booking)
class BookingAdmin(admin.ModelAdmin):
    list_display = ('client', 'session', 'status', 'membership', 'marked_by', 'created_at')
    list_filter = ('status', 'session__workout_type')
    search_fields = ('client__last_name', 'client__username')
    readonly_fields = ('client', 'session', 'membership', 'status', 'marked_by', 'created_at',
                       'updated_at')

    def has_add_permission(self, request):
        return False


@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin):
    list_display = ('trainer', 'client', 'rating', 'created_at')
    list_filter = ('rating', 'trainer')
    search_fields = ('text', 'client__last_name')


@admin.register(Favorite)
class FavoriteAdmin(admin.ModelAdmin):
    list_display = ('client', 'workout_type', 'created_at')


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ('user', 'text', 'is_read', 'created_at')
    list_filter = ('is_read',)
    search_fields = ('text', 'user__username')


@admin.register(OperationLog)
class OperationLogAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'user', 'action', 'content_type', 'object_repr',
                    'old_status', 'new_status')
    list_filter = ('action', 'content_type')
    search_fields = ('object_repr', 'comment', 'user__username')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False  # журнал только для чтения

    def has_delete_permission(self, request, obj=None):
        return False
