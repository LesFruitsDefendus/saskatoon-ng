from dataclasses import dataclass, field
from typing import Any

from django.db.models import Count, F, Q, QuerySet, Sum
from django.utils.translation import gettext_lazy as _
from django_stubs_ext import StrOrPromise

from harvest.models import (
    Harvest,
    HarvestYield,
    RequestForParticipation as RFP,
    TreeType,
)
from member.models import Organization, Person

WEIGHT = Sum("total_in_lb")


def label(text: StrOrPromise) -> dict[str, Any]:
    "Field metadata picked up by DataclassSerializer as the field label"
    return {"serializer_kwargs": {"label": text}}


@dataclass(frozen=True, kw_only=True)
class StatsHighlights:
    total_harvests: int
    total_pickers: int
    total_beneficiaries: int
    total_weight: float


@dataclass(frozen=True, kw_only=True)
class FruitStatsRow:
    fruit_name: str = field(metadata=label(_("Fruit")))
    harvests: int = field(metadata=label(_("Harvests")))
    weight: float = field(metadata=label(_("Weight (lbs)")))


@dataclass(frozen=True, kw_only=True)
class NeighborhoodStatsRow:
    borough: str = field(metadata=label(_("Borough")))
    harvests: int = field(metadata=label(_("Harvests")))
    weight: float = field(metadata=label(_("Weight (lbs)")))


@dataclass(frozen=True, kw_only=True)
class BeneficiaryStatsRow:
    beneficiary: str = field(metadata=label(_("Beneficiary")))
    harvests: int = field(metadata=label(_("Harvests")))
    weight: float = field(metadata=label(_("Weight (lbs)")))


@dataclass(frozen=True, kw_only=True)
class PickerStatsRow:
    picker: str = field(metadata=label(_("Picker")))
    as_leader: int = field(metadata=label(_("Leader")))
    requests: int = field(metadata=label(_("Request")))
    accepted: int = field(metadata=label(_("Accepted")))
    as_recipient: int = field(metadata=label(_("Recipient")))
    weight: float = field(metadata=label(_("Weight (lbs)")))


class Stats:
    def __init__(self, harvests: QuerySet[Harvest], lang: str = "fr", season: str | None = None):
        self.harvests = harvests
        self.yields = HarvestYield.objects.filter(harvest__in=harvests)
        self.lang = lang
        self.season = season

    @property
    def filename(self) -> str:
        return f"stats_{self.season or 'all'}_{self.lang}"

    @property
    def highlights(self) -> StatsHighlights:
        return StatsHighlights(
            total_harvests=self.harvests.count(),
            total_weight=self.yields.aggregate(w=WEIGHT)["w"] or 0.0,
            total_pickers=self.yields.values("recipient").distinct().count(),
            total_beneficiaries=Organization.objects.filter(
                pk__in=self.yields.values("recipient")
            ).count(),
        )

    @property
    def fruits(self) -> list[FruitStatsRow]:
        weights = {
            r["tree"]: r["weight"]
            for r in self.yields.values("tree").annotate(weight=WEIGHT).order_by()
        }
        # harvests whose trees include the fruit, yielded or not
        counts = dict(self.harvests.values_list("trees").annotate(n=Count("id")).order_by())
        return [
            FruitStatsRow(
                fruit_name=tree.get_fruit_name(self.lang),
                harvests=counts.get(tree.pk, 0),
                weight=weights[tree.pk],
            )
            for tree in TreeType.objects.filter(pk__in=list(weights))
        ]

    @property
    def neighborhoods(self) -> list[NeighborhoodStatsRow]:
        rows = (
            self.yields.filter(harvest__property__neighborhood__isnull=False)
            .values(borough=F("harvest__property__neighborhood__name"))
            .annotate(weight=WEIGHT)
            .order_by("borough")
        )
        # every succeeded harvest in the neighborhood, with or without yields
        counts = dict(
            self.harvests.values_list("property__neighborhood__name")
            .annotate(n=Count("id"))
            .order_by()
        )
        return [
            NeighborhoodStatsRow(
                borough=r["borough"],
                harvests=counts.get(r["borough"], 0),
                weight=r["weight"],
            )
            for r in rows
        ]

    @property
    def beneficiaries(self) -> list[BeneficiaryStatsRow]:
        rows = {
            r["recipient"]: r
            for r in self.yields.filter(recipient__organization__is_beneficiary=True)
            .values("recipient")
            # BUG: counts yield rows, not harvests
            .annotate(weight=WEIGHT, harvests=Count("id"))
            .order_by()
        }
        return [
            BeneficiaryStatsRow(
                beneficiary=str(org),
                harvests=rows[org.pk]["harvests"],
                weight=rows[org.pk]["weight"],
            )
            for org in Organization.objects.filter(pk__in=list(rows))
        ]

    @property
    def pickers(self) -> list[PickerStatsRow]:
        received = {
            r["recipient"]: r
            for r in self.yields.filter(recipient__person__isnull=False)
            .values("recipient")
            .annotate(weight=WEIGHT, as_recipient=Count("id"))
            .order_by()
        }
        ids = list(received)
        led = dict(
            self.harvests.filter(pick_leader__person__in=ids)
            .values_list("pick_leader__person")
            .annotate(n=Count("id"))
            .order_by()
        )
        rfps = {
            r["person"]: r
            for r in RFP.objects.filter(person__in=ids)
            .values("person")
            .annotate(
                requests=Count("id"),
                accepted=Count("id", filter=Q(status=RFP.Status.ACCEPTED)),
            )
            .order_by()
        }
        return [
            PickerStatsRow(
                picker=str(p),
                as_leader=led.get(p.pk, 0),
                requests=rfps.get(p.pk, {}).get("requests", 0),
                accepted=rfps.get(p.pk, {}).get("accepted", 0),
                as_recipient=received[p.pk]["as_recipient"],
                weight=received[p.pk]["weight"],
            )
            for p in Person.objects.filter(pk__in=ids).order_by("first_name")
        ]
