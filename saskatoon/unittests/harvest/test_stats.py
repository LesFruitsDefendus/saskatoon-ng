"""Tests for StatsView (harvest/api.py) and its serialized output.

Where possible, tests check the stats against each other or against a change
made in the test, rather than against numbers worked out from the fixtures.
"""

import csv
import io
from unittest.mock import patch

import pytest
from django.core.cache import cache
from django.urls import reverse

from harvest.api import StatsExportView, StatsView
from harvest.models import Harvest, HarvestYield, RequestForParticipation as RFP
from harvest.stats import Stats
from member.models import Organization, Person

pytestmark = pytest.mark.django_db

TABLES = ["fruits", "neighborhoods", "beneficiaries", "pickers", "pickleaders"]


@pytest.fixture(autouse=True)
def clear_cache():
    """The stats cache outlives each test's database, so start every test empty"""
    cache.clear()


@pytest.fixture
def core_client(db_with_fixtures, client_core_user):
    """Core user client with the baselines loaded for this test only"""
    return client_core_user


def get_stats(client, **params):
    response = client.get(reverse("statistics"), {"format": "json", **params})
    assert response.status_code == 200
    return response.json()


def get_export(client, **params):
    response = client.get(reverse("statistics-export"), params)
    assert response.status_code == 200
    return response


def as_values(row):
    """Numbers compared by value, so "8.00" from the CSV equals 8.0 from the JSON"""
    values = []
    for cell in row:
        try:
            values.append(float(cell))
        except (TypeError, ValueError):
            values.append(cell)
    return values


def test_stats_all_seasons(core_client):
    data = get_stats(core_client)

    assert data["season"] is None
    assert data["highlights"]["total_pickers"] == len(data["pickers"])
    assert data["highlights"]["total_beneficiaries"] == len(data["beneficiaries"])


def test_stats_tables_match_highlights(core_client):
    data = get_stats(core_client)
    highlights = data["highlights"]

    total = pytest.approx(highlights["total_weight"])
    assert sum(row["weight"] for row in data["fruits"]) == total
    assert sum(row["weight"] for row in data["neighborhoods"]) == total


def test_stats_seasons_add_up(core_client):
    everything = get_stats(core_client)["highlights"]

    per_season = []
    for season, _ in Harvest.SEASON_CHOICES:
        data = get_stats(core_client, season=season)
        assert data["season"] == str(season)
        if "highlights" in data:
            per_season.append(data["highlights"])

    # total_pickers is left out: the same person can pick in several seasons
    assert sum(h["total_harvests"] for h in per_season) == everything["total_harvests"]
    assert sum(h["total_weight"] for h in per_season) == pytest.approx(everything["total_weight"])


def test_stats_empty_season(core_client):
    data = get_stats(core_client, season="2020")

    assert data == {
        "season": "2020",
        "seasons": [choice[0] for choice in Harvest.SEASON_CHOICES],
    }


def test_stats_page_renders(core_client):
    data = get_stats(core_client)
    response = core_client.get(reverse("statistics"))

    assert response.status_code == 200
    content = response.content.decode()
    assert f'<span class="count">{data["highlights"]["total_harvests"]}</span>' in content
    for table in data["tables"]:
        assert table["title"] in content
        assert table["rows"][0][0] in content


def existing_recipients():
    """Actors that already received fruit from a succeeded harvest"""
    return HarvestYield.objects.filter(harvest__status=Harvest.Status.SUCCEEDED).values(
        "recipient"
    )


def find_row(client, key, field, obj):
    return next(row for row in get_stats(client)[key] if row[field] == str(obj))


def add_yields(recipient, count, lbs):
    for _ in range(count):
        HarvestYield.objects.create(harvest_id=1, tree_id=9, total_in_lb=lbs, recipient=recipient)


def test_stats_beneficiary_rows(core_client):
    org = Organization.objects.filter(is_beneficiary=True, pk__in=existing_recipients()).first()
    assert org is not None, "fixtures need a beneficiary that received fruit"
    before = find_row(core_client, "beneficiaries", "beneficiary", org)

    add_yields(org, count=2, lbs=3)
    after = find_row(core_client, "beneficiaries", "beneficiary", org)

    # 2 yields on a harvest the org already received from: same harvest, no new count
    assert after["harvests"] == before["harvests"]
    assert after["weight"] - before["weight"] == pytest.approx(6)


def test_stats_picker_rows(core_client):
    person = Person.objects.filter(pk__in=existing_recipients()).first()
    assert person is not None, "fixtures need a person who received fruit"
    before = find_row(core_client, "pickers", "picker", person)

    add_yields(person, count=2, lbs=3)
    RFP.objects.create(harvest_id=1, person=person, status=RFP.Status.DECLINED)
    after = find_row(core_client, "pickers", "picker", person)

    # 2 yields from one new harvest: counted as 1 harvest, not 2
    assert after["as_recipient"] - before["as_recipient"] == 1
    assert after["weight"] - before["weight"] == pytest.approx(6)
    assert after["requests"] - before["requests"] == 1
    assert after["accepted"] == before["accepted"]


def test_stats_keeps_fractional_pounds(core_client):
    before = get_stats(core_client)["highlights"]["total_weight"]
    HarvestYield.objects.create(harvest_id=1, tree_id=9, total_in_lb=2.5, recipient_id=1)
    after = get_stats(core_client)["highlights"]["total_weight"]

    assert after - before == pytest.approx(2.5)


def test_stats_empty_season_shows_message(core_client):
    response = core_client.get(reverse("statistics"), {"season": "2020"})

    assert response.status_code == 200
    assert b"No harvests found" in response.content


def test_stats_includes_seasons(core_client):
    seasons = [choice[0] for choice in Harvest.SEASON_CHOICES]

    assert get_stats(core_client)["seasons"] == seasons
    assert str(seasons[0]) in core_client.get(reverse("statistics")).content.decode()


def test_stats_export_matches_page(core_client):
    data = get_stats(core_client)
    response = get_export(core_client)

    assert response["Content-Type"] == "text/csv; charset=utf-8"
    rows = [
        as_values(row) for row in csv.reader(io.StringIO(response.content.decode("utf-8-sig")))
    ]

    expected = []
    for table in data["tables"]:
        expected.append([table["title"]])
        expected.append(table["headers"])
        expected.extend(as_values(row) for row in table["rows"])
        expected.append([])
    assert rows == expected


def test_stats_export_filename(core_client):
    harvest = Harvest.objects.filter(
        status=Harvest.Status.SUCCEEDED, start_date__isnull=False
    ).first()
    assert harvest is not None and harvest.start_date is not None
    year = harvest.start_date.year

    assert 'filename="stats_all_' in get_export(core_client)["Content-Disposition"]
    assert (
        f'filename="stats_{year}_' in get_export(core_client, season=year)["Content-Disposition"]
    )


def test_stats_export_reuses_page_data(core_client):
    get_stats(core_client)
    with patch.object(StatsExportView, "get_stats") as compute:
        get_export(core_client)

    compute.assert_not_called()


def test_stats_export_computes_without_page_load(core_client):
    with patch.object(
        StatsExportView, "get_stats", autospec=True, side_effect=StatsView.get_stats
    ) as compute:
        get_export(core_client)

    compute.assert_called_once()


def test_picker_requests_only_count_selected_harvests(db_with_fixtures):
    # a picker who received fruit on some harvest
    picker_yield = (
        HarvestYield.objects.filter(recipient__person__isnull=False)
        .select_related("harvest", "recipient__person")
        .first()
    )
    assert picker_yield is not None
    person = picker_yield.recipient.person
    selected = picker_yield.harvest
    other = Harvest.objects.exclude(pk=selected.pk).first()
    assert other is not None

    # control exactly which requests this picker has
    RFP.objects.filter(person=person).delete()
    RFP.objects.create(person=person, harvest=selected, status=RFP.Status.ACCEPTED)
    RFP.objects.create(person=person, harvest=other, status=RFP.Status.ACCEPTED)

    stats = Stats(Harvest.objects.filter(pk=selected.pk))
    row = next(r for r in stats.pickers if r["picker"] == person)

    assert row["requests"] == 1
    assert row["accepted"] == 1


def test_stats_pickleader_totals(core_client):
    data = get_stats(core_client)
    rows = data["pickleaders"]
    assert rows

    for row in rows:
        assert row["total_harvests"] == row["as_leader"] + row["as_picker"]
    # every succeeded harvest in the fixtures has a leader
    assert sum(r["as_leader"] for r in rows) == data["highlights"]["total_harvests"]
    assert sum(r["weight_total"] for r in rows) == pytest.approx(
        data["highlights"]["total_weight"]
    )


def test_stats_pickleader_own_harvest(core_client):
    harvest = (
        Harvest.objects.filter(status=Harvest.Status.SUCCEEDED, pick_leader__person__isnull=False)
        .select_related("pick_leader__person")
        .first()
    )
    assert harvest is not None, "fixtures need a succeeded harvest with a leader"
    assert harvest.pick_leader is not None
    leader = harvest.pick_leader.person
    before = find_row(core_client, "pickleaders", "pickleader", leader)
    assert leader is not None

    HarvestYield.objects.create(harvest=harvest, tree_id=9, total_in_lb=4, recipient=leader)
    after = find_row(core_client, "pickleaders", "pickleader", leader)

    # A leader receiving fruit from a harvest they led doesn't count as picking
    # on it, and doesn't add them to their own pickers. Both weights still go up.
    assert after["as_picker"] == before["as_picker"]
    assert after["num_pickers"] == before["num_pickers"]

    assert after["weight_total"] - before["weight_total"] == pytest.approx(4)
