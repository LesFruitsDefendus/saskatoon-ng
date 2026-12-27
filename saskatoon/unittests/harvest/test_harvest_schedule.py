import json
from datetime import datetime, timedelta

import pytest
from django.contrib.auth import SESSION_KEY
from django.urls import reverse
from django.utils import timezone

from harvest.forms import HarvestForm
from harvest.models import Harvest, Property, TreeType
from unittests.member.fixtures import location  # noqa: F401


@pytest.fixture
def booking(location, client_core_user):  # noqa: F811
    orchard = Property.objects.create(**location)
    tree = TreeType.objects.create(name_en="Apple", name_fr="Pomme")
    orchard.trees.add(tree)
    start = timezone.make_aware(datetime(2026, 9, 12, 10))
    return Harvest.objects.create(
        property=orchard,
        pick_leader_id=client_core_user.session[SESSION_KEY],
        status=Harvest.Status.SCHEDULED,
        start_date=start,
        end_date=start + timedelta(hours=2),
    )


def harvest_form(booking, start, end, instance=None):
    return HarvestForm(
        instance=instance,
        data={
            'property': booking.property_id,
            'trees': list(booking.property.trees.values_list('pk', flat=True)),
            'pick_leader': booking.pick_leader_id,
            'status': Harvest.Status.SCHEDULED.value,
            'start_date': start,
            'end_date': end,
            'nb_required_pickers': 3,
            'about': json.dumps({'html': 'Apple harvest', 'delta': ''}),
        },
    )


@pytest.mark.parametrize('start,end', [(10, 12), (9, 11), (11, 13), (9, 13), (10, 11)])
def test_reject_overlapping_visits(booking, start, end):
    form = harvest_form(
        booking, booking.start_date.replace(hour=start), booking.end_date.replace(hour=end)
    )
    assert not form.is_valid()
    assert form.has_error('__all__', 'overlapping_harvest')


def test_rescheduling_another_visit_cannot_take_the_time_slot(booking):
    other = Harvest.objects.create(
        property=booking.property,
        status=Harvest.Status.READY,
        start_date=booking.start_date + timedelta(days=1),
        end_date=booking.end_date + timedelta(days=1),
    )
    form = harvest_form(booking, booking.start_date, booking.end_date, instance=other)
    assert not form.is_valid()
    assert form.has_error('__all__', 'overlapping_harvest')


def test_allow_adjacent_visits_and_editing_the_same_harvest(booking):
    for start, end in [(8, 10), (12, 14)]:
        form = harvest_form(
            booking, booking.start_date.replace(hour=start), booking.end_date.replace(hour=end)
        )
        assert form.is_valid(), form.errors
    form = harvest_form(booking, booking.start_date, booking.end_date, instance=booking)
    assert form.is_valid(), form.errors


@pytest.mark.parametrize(
    'status', [Harvest.Status.ORPHAN, Harvest.Status.ADOPTED, Harvest.Status.CANCELLED]
)
def test_estimates_and_cancellations_do_not_reserve_a_time(booking, status):
    booking.status = status
    booking.save()
    form = harvest_form(booking, booking.start_date, booking.end_date)
    assert form.is_valid(), form.errors


def test_same_time_on_a_different_property_is_fine(booking, location):  # noqa: F811
    form = harvest_form(booking, booking.start_date, booking.end_date)
    other = Property.objects.create(**location)
    other.trees.set(booking.property.trees.all())
    form.data['property'] = other.pk
    assert form.is_valid(), form.errors


def test_status_menu_cannot_reinstate_an_overlapping_harvest(booking, client_core_user):
    other = Harvest.objects.create(
        property=booking.property,
        pick_leader=booking.pick_leader,
        status=Harvest.Status.CANCELLED,
        start_date=booking.start_date,
        end_date=booking.end_date,
        about=json.dumps({'html': 'Apple harvest', 'delta': ''}),
    )
    client_core_user.get(
        reverse('harvest-status-change', args=[other.pk]),
        {'status': Harvest.Status.SCHEDULED.value},
        HTTP_REFERER='/',
    )
    other.refresh_from_db()
    assert other.status == Harvest.Status.CANCELLED

    booking.status = Harvest.Status.CANCELLED
    booking.save()
    client_core_user.get(
        reverse('harvest-status-change', args=[other.pk]),
        {'status': Harvest.Status.SCHEDULED.value},
        HTTP_REFERER='/',
    )
    other.refresh_from_db()
    assert other.status == Harvest.Status.SCHEDULED
