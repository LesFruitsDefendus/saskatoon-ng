from django.urls import path, re_path
from django.views.generic.base import RedirectView
from rest_framework.routers import DefaultRouter

from harvest import api, autocomplete, views

# REST FRAMEWORK VIEWS
router = DefaultRouter()
router.register('harvest', api.HarvestViewset, 'harvest')
router.register('property', api.PropertyViewset, 'property')
router.register('equipment', api.EquipmentViewset, 'equipment')
router.register('participation', api.RFPViewset, 'participation')

urlpatterns = [
    # MAP VIEWS
    path(
        r'property/map',
        api.PropertyViewset.as_view({'get': 'map'}),
        name='property-map',
    ),
    path(
        r'property/map/<int:pk>',
        api.PropertyViewset.as_view({'get': 'map_marker_info'}),
        name='property-map-marker',
    ),
    path(
        r'harvest/map',
        api.HarvestViewset.as_view({'get': 'map'}),
        name='harvest-map',
    ),
    path(
        r'harvest/map/<int:pk>',
        api.HarvestViewset.as_view({'get': 'map_marker_info'}),
        name='harvest-map-marker',
    ),
    # CREATE VIEWS
    path(
        r'equipment/create/',
        views.EquipmentCreateView.as_view(),
        name='equipment-create',
    ),
    path(r'property/create/', views.PropertyCreateView.as_view(), name='property-create'),
    path(
        r'property/create_public/',
        views.PropertyCreatePublicView.as_view(),
        name='property-create-public',
    ),
    path(
        r'property/<int:id>/create_orphans/',
        views.property_create_orphans,
        name='property-create-orphans',
    ),
    path(
        r'harvest/properties/create_pending/',
        RedirectView.as_view(url='/property/create_public/'),
    ),  # backward compatibility with saskatoon-og
    path(r'harvest/create/', views.HarvestCreateView.as_view(), name='harvest-create'),
    path(r'harvest/adopt/<int:id>/', views.harvest_adopt, name='harvest-adopt'),
    path(
        r'harvest/status-change/<int:id>/',
        views.harvest_status_change,
        name='harvest-status-change',
    ),
    path(
        r'participation/create/<int:hid>/',
        views.RequestForParticipationCreateView.as_view(),
        name='rfp-create',
    ),
    path(
        r'harvest/comment/create/<int:hid>/',
        views.CommentCreateView.as_view(),
        name='harvest-comment-create',
    ),
    path(
        r'property/comment/create/<int:pid>/',
        views.CommentCreateView.as_view(),
        name='property-comment-create',
    ),
    path(r'yield/create/', views.harvest_yield_create, name='harvest-yield-create'),
    path(
        'property/image/create/<int:pid>/',
        views.PropertyImageCreateView.as_view(),
        name='property-image-create',
    ),
    # DELETE VIEWS
    path(
        r'yield/delete/<int:id>/',
        views.harvest_yield_delete,
        name='harvest-yield-delete',
    ),
    re_path(
        r'^comment/delete/(?P<id>\d+)/$',
        views.CommentDeleteView.as_view(),
        name='comment-delete',
    ),
    re_path(
        r'^property/image/delete/(?P<pk>\d+)/$',
        views.PropertyImageDeleteView.as_view(),
        name='property-image-delete',
    ),
    # UPDATE VIEWS
    re_path(
        r'^property/update/(?P<pk>\d+)/$',
        views.PropertyUpdateView.as_view(),
        name='property-update',
    ),
    re_path(
        r'^participation/update/(?P<pk>\d+)/((?P<action>(accept|decline))/)?$',
        views.RequestForParticipationUpdateView.as_view(),
        name='participation-update',
    ),
    re_path(
        r'^harvest/update/(?P<pk>\d+)/$',
        views.HarvestUpdateView.as_view(),
        name='harvest-update',
    ),
    re_path(
        r'^equipment/update/(?P<pk>\d+)/$',
        views.EquipmentUpdateView.as_view(),
        name='equipment-update',
    ),
    re_path(
        r'^comment/update/(?P<id>\d+)/$',
        views.CommentUpdateView.as_view(),
        name='comment-update',
    ),
    path(
        'property/image/update/<int:pk>/',
        views.PropertyImageUpdateView.as_view(),
        name='property-image-update',
    ),
    # AUTO-COMPLETE VIEWS
    re_path(
        r'^property-autocomplete/$',
        autocomplete.PropertyAutocomplete.as_view(),
        name='property-autocomplete',
    ),
    re_path(
        r'^tree-autocomplete/$',
        autocomplete.TreeAutocomplete.as_view(),
        name='tree-autocomplete',
    ),
    # MISC
    path(
        r'property/thanks/',
        views.PropertyThanksView.as_view(template_name='app/property_thanks.html'),
        name='property-thanks',
    ),
    path('stats/', api.StatsView.as_view(), name='statistics'),
    path('statistics/export/', api.StatsExportView.as_view(), name='statistics-export'),
    path('set-weight-unit/<str:unit>/', views.set_weight_unit, name='set-weight-unit'),
] + router.urls
