from django.urls import path

from . import views

app_name = 'club'

urlpatterns = [
    path('', views.home, name='home'),

    # расписание и записи
    path('schedule/', views.schedule, name='schedule'),
    path('schedule/add/', views.SessionCreate.as_view(), name='session_add'),
    path('schedule/<int:pk>/', views.session_detail, name='session_detail'),
    path('schedule/<int:pk>/edit/', views.SessionUpdate.as_view(), name='session_edit'),
    path('schedule/<int:pk>/delete/', views.SessionDelete.as_view(), name='session_delete'),
    path('schedule/<int:pk>/cancel/', views.session_cancel, name='session_cancel'),
    path('schedule/<int:pk>/complete/', views.session_complete, name='session_complete'),
    path('schedule/<int:pk>/book/', views.session_book, name='session_book'),
    path('bookings/<int:pk>/cancel/', views.booking_cancel, name='booking_cancel'),
    path('bookings/<int:pk>/mark/', views.booking_mark, name='booking_mark'),

    # тренеры и отзывы
    path('trainers/', views.trainer_list, name='trainer_list'),
    path('trainers/add/', views.trainer_create, name='trainer_add'),
    path('trainers/<int:pk>/', views.trainer_detail, name='trainer_detail'),
    path('trainers/<int:pk>/edit/', views.trainer_update, name='trainer_edit'),
    path('trainers/<int:trainer_pk>/review/', views.review_create, name='review_add'),
    path('reviews/<int:pk>/edit/', views.review_update, name='review_edit'),
    path('reviews/<int:pk>/delete/', views.review_delete, name='review_delete'),

    # виды тренировок
    path('workouts/', views.workout_list, name='workout_list'),
    path('workouts/add/', views.WorkoutCreate.as_view(), name='workout_add'),
    path('workouts/<int:pk>/', views.workout_detail, name='workout_detail'),
    path('workouts/<int:pk>/edit/', views.WorkoutUpdate.as_view(), name='workout_edit'),
    path('workouts/<int:pk>/delete/', views.WorkoutDelete.as_view(), name='workout_delete'),
    path('workouts/<int:pk>/favorite/', views.favorite_toggle, name='favorite_toggle'),

    # залы
    path('halls/', views.hall_list, name='hall_list'),
    path('halls/capacity/', views.hall_capacity, name='hall_capacity'),
    path('halls/add/', views.HallCreate.as_view(), name='hall_add'),
    path('halls/<int:pk>/edit/', views.HallUpdate.as_view(), name='hall_edit'),
    path('halls/<int:pk>/delete/', views.HallDelete.as_view(), name='hall_delete'),

    # тарифы и абонементы
    path('plans/', views.plan_list, name='plan_list'),
    path('plans/add/', views.PlanCreate.as_view(), name='plan_add'),
    path('plans/<int:pk>/', views.plan_detail, name='plan_detail'),
    path('plans/<int:pk>/edit/', views.PlanUpdate.as_view(), name='plan_edit'),
    path('plans/<int:pk>/delete/', views.PlanDelete.as_view(), name='plan_delete'),
    path('plans/<int:pk>/buy/', views.plan_buy, name='plan_buy'),
    path('memberships/', views.membership_list, name='membership_list'),
    path('memberships/<int:pk>/', views.membership_detail, name='membership_detail'),
    path('memberships/<int:pk>/activate/', views.membership_activate, name='membership_activate'),
    path('memberships/<int:pk>/cancel/', views.membership_cancel, name='membership_cancel'),
    path('memberships/<int:pk>/freeze/', views.membership_freeze, name='membership_freeze'),

    # клиенты, журнал, уведомления
    path('clients/', views.client_list, name='client_list'),
    path('clients/<int:pk>/', views.client_detail, name='client_detail'),
    path('log/', views.log_list, name='log_list'),
    path('log/<int:pk>/', views.log_detail, name='log_detail'),
    path('notifications/', views.notification_list, name='notifications'),
    path('notifications/<int:pk>/', views.notification_open, name='notification_open'),
]
