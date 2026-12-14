from django.db.models import Count, F, Q, QuerySet, Sum

from harvest.models import (
    Harvest,
    HarvestYield,
    RequestForParticipation as RFP,
    TreeType,
)
from member.models import Organization, Person

WEIGHT = Sum("total_in_lb")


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
    def highlights(self):
        return {
            "total_harvests": self.harvests.count(),
            "total_weight": self.yields.aggregate(w=WEIGHT)["w"] or 0,
            "total_pickers": self.yields.filter(recipient__person__isnull=False)
            .values("recipient")
            .distinct()
            .count(),
            "total_beneficiaries": Organization.objects.filter(
                pk__in=self.yields.values("recipient")
            ).count(),
        }

    @property
    def fruits(self):
        weights = {
            r["tree"]: r["weight"]
            for r in self.yields.values("tree").annotate(weight=WEIGHT).order_by()
        }
        # harvests whose trees include the fruit, yielded or not
        counts = dict(self.harvests.values_list("trees").annotate(n=Count("id")).order_by())
        return [
            {
                "fruit_name": tree.get_fruit_name(self.lang),
                "harvests": counts.get(tree.pk, 0),
                "weight": weights[tree.pk],
            }
            for tree in TreeType.objects.filter(pk__in=list(weights))
        ]

    @property
    def neighborhoods(self):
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
        return [{**r, "harvests": counts.get(r["borough"], 0)} for r in rows]

    @property
    def beneficiaries(self):
        rows = {
            r["recipient"]: r
            for r in self.yields.filter(recipient__organization__is_beneficiary=True)
            .values("recipient")
            .annotate(weight=WEIGHT, harvests=Count("harvest", distinct=True))
            .order_by()
        }
        return [
            {
                "beneficiary": org,
                "harvests": rows[org.pk]["harvests"],
                "weight": rows[org.pk]["weight"],
            }
            for org in Organization.objects.filter(pk__in=list(rows))
        ]

    @property
    def pickers(self):
        received = {
            r["recipient"]: r
            for r in self.yields.filter(recipient__person__isnull=False)
            .values("recipient")
            .annotate(weight=WEIGHT, as_recipient=Count("harvest", distinct=True))
            .order_by()
        }
        ids = list(received)
        rfps = {
            r["person"]: r
            for r in RFP.objects.filter(person__in=ids, harvest__in=self.harvests)
            .values("person")
            .annotate(
                requests=Count("id"),
                accepted=Count("id", filter=Q(status=RFP.Status.ACCEPTED)),
            )
            .order_by()
        }
        return [
            {
                "picker": p,
                "requests": rfps.get(p.pk, {}).get("requests", 0),
                "accepted": rfps.get(p.pk, {}).get("accepted", 0),
                "as_recipient": received[p.pk]["as_recipient"],
                "weight": received[p.pk]["weight"],
            }
            for p in Person.objects.filter(pk__in=ids).order_by("first_name")
        ]

    @property
    def pickleaders(self):
        led = {
            r["pick_leader__person"]: r
            for r in self.harvests.filter(pick_leader__person__isnull=False)
            .values("pick_leader__person")
            .annotate(
                as_leader=Count("id"),
                num_boroughs=Count("property__neighborhood", distinct=True),
            )
            .order_by()
        }
        yields = {
            r["harvest__pick_leader__person"]: r
            for r in self.yields.filter(harvest__pick_leader__person__isnull=False)
            .values("harvest__pick_leader__person")
            .annotate(
                weight_total=WEIGHT,
                fruits_picked=Count("tree", distinct=True),
                num_pickers=Count(
                    "recipient",
                    distinct=True,
                    filter=Q(recipient__person__isnull=False)
                    & ~Q(recipient__person=F("harvest__pick_leader__person")),
                ),
            )
            .order_by()
        }
        received = {
            r["recipient"]: r
            for r in self.yields.filter(recipient__person__isnull=False)
            .values("recipient")
            .annotate(
                weight=WEIGHT,
                as_picker=Count(
                    "harvest",
                    distinct=True,
                    filter=~Q(harvest__pick_leader__person=F("recipient__person")),
                ),
            )
            .order_by()
        }
        return [
            {
                "pickleader": p,
                "as_leader": led[p.pk]["as_leader"],
                "as_picker": received.get(p.pk, {}).get("as_picker", 0),
                "total_harvests": led[p.pk]["as_leader"]
                + received.get(p.pk, {}).get("as_picker", 0),
                "num_boroughs": led[p.pk]["num_boroughs"],
                "num_pickers": yields.get(p.pk, {}).get("num_pickers", 0),
                "fruits_picked": yields.get(p.pk, {}).get("fruits_picked", 0),
                "weight_total": yields.get(p.pk, {}).get("weight_total", 0),
            }
            for p in Person.objects.filter(pk__in=list(led)).order_by("first_name")
        ]
