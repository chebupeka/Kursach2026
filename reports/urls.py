from django.urls import path

from . import views

app_name = 'reports'

urlpatterns = [
    path('', views.dashboard, name='dashboard'),
    path('trainers.csv', views.export_trainers_csv, name='trainers_csv'),
]
