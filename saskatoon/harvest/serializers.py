from datetime import timedelta
from itertools import chain
from typing import Any, Mapping, Optional, TypeVar

from django.db.models import Value
from django.utils import timezone as tz
from django.utils.translation import gettext_lazy as _
from rest_framework import serializers
from rest_framework.utils.serializer_helpers import ReturnDict
from rest_framework_dataclasses.serializers import DataclassSerializer
from typeguard import typechecked

from harvest.models import (
    Comment,
    Equipment,
    EquipmentType,
    Harvest,
    HarvestYield,
    Property,
    PropertyImage,
    RequestForParticipation as RFP,
    TreeType,
)
from harvest.stats import (
    BeneficiaryStatsRow,
    FruitStatsRow,
    NeighborhoodStatsRow,
    PickerStatsRow,
    Stats,
    StatsHighlights,
    WeightStatsRow,
)
from harvest.utils import buffer_reservation_time, similar_properties
from member.models import Actor, Organization
from member.serializers import (
    CitySerializer,
    ContactPersonSerializer,
    CountrySerializer,
    NeighborhoodSerializer,
    OrganizationOwnerSerializer,
    OwnerPersonSerializer,
    PickerSerializer,
    PickLeaderPersonSerializer,
    PickLeaderSerializer,
    RequestForParticipationPersonSerializer,
    StateSerializer,
)
from member.utils import get_available_equipment_points
from saskatoon.settings import DEFAULT_RESERVATION_BUFFER
from sitebase.models import Email, EmailType
from sitebase.templatetags.harvest_status import (
    color,
    harvest_filter,
    make_icon,
)
from sitebase.templatetags.property import property_icon_shape, property_status, show_property


class TreeTypeSerializer(serializers.ModelSerializer[TreeType]):
    class Meta:
        model = TreeType
        fields: str | list[str] = '__all__'


class RequestForParticipationSerializer(serializers.ModelSerializer[RFP]):
    class Meta:
        model = RFP
        fields = '__all__'

    person = RequestForParticipationPersonSerializer(many=False)
    date_created = serializers.DateTimeField(format=r"%Y-%m-%d")
    time_created = serializers.DateTimeField(source='date_created', format=r"%I:%H %p")
    date_status_updated = serializers.DateTimeField(format=r"%Y-%m-%d")


class OwnerTypeSerializer(serializers.ModelSerializer[Actor]):
    class Meta:
        model = Actor
        fields = ['is_person', 'is_organization']


class PendingOwnerPropertySerializer(serializers.ModelSerializer[Property]):
    class Meta:
        model = Property
        fields = ['phone', 'email', 'name']

    phone = serializers.CharField(source='pending_contact_phone')
    email = serializers.CharField(source='pending_contact_email')
    name = serializers.CharField(source='pending_contact_name')


class PropertyHarvestSerializer(serializers.ModelSerializer[Harvest]):
    class Meta:
        model = Harvest
        fields = [
            'id',
            'status',
            'status_display',
            'start_date',
            'start_time',
            'end_date',
            'ended',
            'date_range',
            'pick_leader',
            'trees',
        ]

    status_display = serializers.ReadOnlyField(source='get_status_display')
    pick_leader = serializers.SerializerMethodField()
    trees = TreeTypeSerializer(many=True, read_only=True)
    start_date = serializers.DateTimeField(source='get_local_start', format=r"%Y-%m-%d")
    start_time = serializers.DateTimeField(source='get_local_start', format=r"%-I:%M %p")
    end_date = serializers.DateTimeField(source='get_local_end', format=r"%Y-%m-%d")
    date_range = serializers.ReadOnlyField(source='get_date_range')
    ended = serializers.ReadOnlyField(source='has_ended')

    def get_pick_leader(self, harvest):
        if harvest.pick_leader is None:
            return None

        return PickLeaderPersonSerializer(harvest.pick_leader.person).data


class PropertyMapHarvestSerializer(serializers.ModelSerializer[Harvest]):
    class Meta:
        model = Harvest
        fields = [
            'id',
            'status',
            'start_date',
            'start_time',
            'end_date',
            'date_range',
            'trees',
        ]

    trees = TreeTypeSerializer(many=True, read_only=True)
    start_date = serializers.DateTimeField(source='get_local_start', format=r"%Y-%m-%d")
    start_time = serializers.DateTimeField(source='get_local_start', format=r"%-I:%M %p")
    end_date = serializers.DateTimeField(source='get_local_end', format=r"%Y-%m-%d")
    date_range = serializers.ReadOnlyField(source='get_date_range')


class CommentSerializer(serializers.ModelSerializer[Comment]):
    class Meta:
        model = Comment
        fields = '__all__'

    author = PickLeaderSerializer(many=False, read_only=True)
    date_created = serializers.DateTimeField(format=r'%a %b %-d %Y %-I:%M %p')
    date_updated = serializers.SerializerMethodField()

    def get_date_updated(self, obj: Comment) -> Optional[str]:
        if not obj.edited or not obj.date_updated:
            return None
        return tz.localtime(obj.date_updated).strftime(r'%a %b %-d %Y %-I:%M %p')


class PropertyImageSerializer(serializers.ModelSerializer[PropertyImage]):
    class Meta:
        model = PropertyImage
        fields = ['id', 'image', 'description', 'date_uploaded', 'uploaded_by']


class PropertySerializer(serializers.ModelSerializer[Property]):
    class Meta:
        model = Property
        fields: str | list[str] = '__all__'

    # typed as a plain Field so other serializers can override it as StringRelatedField
    neighborhood: serializers.Field[Any, Any, Any, Any] = NeighborhoodSerializer(
        many=False, read_only=True
    )
    city = CitySerializer(many=False, read_only=True)
    state = StateSerializer(many=False, read_only=True)
    country = CountrySerializer(many=False, read_only=True)
    title = serializers.ReadOnlyField(source="__str__")
    comments = CommentSerializer(many=True, read_only=True)
    harvests = PropertyHarvestSerializer(many=True, read_only=True)
    last_succeeded_harvest = PropertyHarvestSerializer(many=False, read_only=True)
    address = serializers.ReadOnlyField(source="short_address")
    trees = TreeTypeSerializer(many=True, read_only=True)
    owner = serializers.SerializerMethodField()
    pending_contact_name = serializers.ReadOnlyField()
    owner_type = serializers.SerializerMethodField()
    similar_properties = serializers.SerializerMethodField()
    needs_orphan = serializers.ReadOnlyField()
    longitude = serializers.ReadOnlyField()
    latitude = serializers.ReadOnlyField()
    status = serializers.ReadOnlyField()
    auth_email_date = serializers.SerializerMethodField()
    images = PropertyImageSerializer(many=True, read_only=True)

    def get_owner(self, obj):
        if obj.owner:
            if obj.owner.is_person:
                return OwnerPersonSerializer(obj.owner.person).data
            elif obj.owner.is_organization:
                return OrganizationOwnerSerializer(obj.owner.organization).data

        return PendingOwnerPropertySerializer(obj).data

    def get_owner_type(self, obj):
        return OwnerTypeSerializer(obj.owner).data

    def get_similar_properties(self, obj):
        return similar_properties(obj)

    def get_auth_email_date(self, obj):
        recipient = obj.email_recipient
        if recipient is None:
            return None

        sent = Email.objects.filter(
            type=EmailType.SEASON_AUTHORIZATION,
            date_sent__year=tz.now().date().year,
            recipient=recipient,
            sent=True,
        )
        last = sent.last()
        if last is None or last.date_sent is None:
            return None

        return last.date_sent.strftime("%Y-%m-%d %-I:%M %p")


class PropertyMapSerializer(serializers.ModelSerializer[Property]):
    class Meta:
        model = Property
        fields = [
            'id',
            'address',
            'longitude',
            'latitude',
            'status',
            'icon',
            'icon_hover',
            'icon_color',
        ]

    address = serializers.ReadOnlyField(source="short_address")
    longitude = serializers.ReadOnlyField()
    latitude = serializers.ReadOnlyField()
    status = serializers.ReadOnlyField()
    icon = serializers.SerializerMethodField()
    icon_hover = serializers.SerializerMethodField()
    icon_color = serializers.SerializerMethodField()

    def icon_shape(self, property, size: str):
        if show_property(property.nb_harvests, property.status):
            return make_icon(property_icon_shape, size, 'stack')

        if property.next_harvest:
            return harvest_filter(property.next_harvest.status, size, 'stack')

        if property.last_harvest:
            return harvest_filter(property.last_harvest.status, size, 'stack')

        return make_icon(property_icon_shape, size, 'stack')

    def get_icon(self, obj):
        return self.icon_shape(obj, 'lg')

    def get_icon_hover(self, obj):
        return self.icon_shape(obj, 'xl')

    def get_icon_color(self, obj):
        if show_property(obj.nb_harvests, obj.status):
            return property_status(obj.status)

        if obj.next_harvest:
            return color(obj.next_harvest.status)

        if obj.last_harvest:
            return color(obj.last_harvest.status)


class PropertyTreeTypeSerializer(TreeTypeSerializer):
    class Meta(TreeTypeSerializer.Meta):
        fields = [
            'id',
            'name_en',
            'name_fr',
            'fruit_name_en',
            'fruit_name_fr',
            'fruit_icon',
        ]


class PropertyListSerializer(PropertySerializer):
    class Meta:
        model = Property
        fields = [
            'id',
            'title',
            'neighborhood',
            'trees',
            'ladder_available',
            'last_succeeded_harvest',
            'is_active',
            'authorized',
            'pending',
            'harvests',
            'longitude',
            'latitude',
            'status',
        ]

    neighborhood = serializers.StringRelatedField(many=False)
    harvests = PropertyHarvestSerializer(many=True, read_only=True)
    trees = TreeTypeSerializer(many=True, read_only=True)


class PropertyEquipmentSerializer(PropertyListSerializer):
    class Meta(PropertyListSerializer.Meta):
        fields = ['id', 'title', 'neighborhood', 'owner']


class HarvestYieldSerializer(serializers.ModelSerializer[HarvestYield]):
    class Meta:
        model = HarvestYield
        fields = '__all__'

    tree = TreeTypeSerializer(many=False, read_only=True)
    recipient: serializers.StringRelatedField[HarvestYield] = serializers.StringRelatedField(
        many=False
    )


class HarvestSerializer(serializers.ModelSerializer[Harvest]):
    class Meta:
        model = Harvest
        fields = '__all__'

    total_distribution = serializers.ReadOnlyField(source='get_total_distribution')
    volunteers_count = serializers.SerializerMethodField()
    is_open_to_requests = serializers.SerializerMethodField()
    is_open_to_public_requests = serializers.SerializerMethodField()
    start_date = serializers.DateTimeField(source='get_local_start', format=r"%a. %b. %-d, %Y")
    start_time = serializers.DateTimeField(source='get_local_start', format=r"%-I:%M %p")
    end_time = serializers.DateTimeField(source='get_local_end', format=r"%-I:%M %p")
    date_range = serializers.ReadOnlyField(source='get_date_range')
    status: serializers.StringRelatedField[Harvest] = serializers.StringRelatedField(many=False)
    status_display = serializers.ReadOnlyField(source='get_status_display')
    pick_leader = PickLeaderSerializer(many=False, read_only=True)
    trees = TreeTypeSerializer(many=True, read_only=True)
    property = PropertySerializer(many=False, read_only=True)
    requests = RequestForParticipationSerializer(many=True, read_only=True)
    yields = HarvestYieldSerializer(many=True, read_only=True)
    comment = CommentSerializer(many=True, read_only=True)
    pickers = serializers.SerializerMethodField()
    organizations = serializers.SerializerMethodField()

    def get_volunteers_count(self, obj):
        return obj.get_volunteers_count(status=RFP.Status.ACCEPTED)

    def get_is_open_to_requests(self, obj):
        return obj.is_open_to_requests(False)

    def get_is_open_to_public_requests(self, obj):
        return obj.is_open_to_requests(True)

    def get_pickers(self, obj):
        # used for the Fruit Distribution recipient list (includes pick_leader)
        rfps = obj.requests.filter(status=RFP.Status.ACCEPTED).select_related('person')
        pickers = [rfp.person for rfp in rfps]
        if obj.pick_leader is not None:
            pickers += [obj.pick_leader.person]
        return PickerSerializer(pickers, many=True).data

    def get_organizations(self, obj):
        organizations = Organization.objects.filter(is_beneficiary=True)
        return OrganizationSerializer(organizations, many=True).data


class HarvestMapPropertySerializer(serializers.ModelSerializer[Property]):
    class Meta:
        model = Property
        fields = ['id', 'address', 'longitude', 'latitude']

    address = serializers.ReadOnlyField(source="short_address")
    longitude = serializers.ReadOnlyField()
    latitude = serializers.ReadOnlyField()


class HarvestMapSerializer(serializers.ModelSerializer[Harvest]):
    class Meta:
        model = Harvest
        fields = [
            'id',
            'icon',
            'icon_hover',
            'icon_color',
            'property',
        ]

    property = HarvestMapPropertySerializer(many=False, read_only=True)
    icon = serializers.SerializerMethodField()
    icon_hover = serializers.SerializerMethodField()
    icon_color = serializers.SerializerMethodField()

    def icon_shape(self, harvest, size: str):
        return harvest_filter(harvest.status, size, 'stack')

    def get_icon(self, obj):
        return self.icon_shape(obj, 'lg')

    def get_icon_hover(self, obj):
        return self.icon_shape(obj, 'xl')

    def get_icon_color(self, obj):
        return color(obj.status)


class HarvestBeneficiarySerializer(serializers.ModelSerializer[Organization]):
    class Meta:
        model = Organization
        fields = ['actor_id', 'civil_name']


class ReservationHarvestSerializer(serializers.ModelSerializer[Harvest]):
    class Meta:
        model = Harvest
        fields = ['id', 'pick_leader', 'start_date', 'start_time', 'end_time']

    pick_leader = PickLeaderSerializer(many=False, read_only=True)
    start_date = serializers.DateTimeField(source='get_local_start', format=r"%Y-%m-%d")
    start_time = serializers.SerializerMethodField()
    end_time = serializers.SerializerMethodField()

    buffer = timedelta(hours=DEFAULT_RESERVATION_BUFFER)

    def get_start_time(self, harvest):
        return buffer_reservation_time(
            harvest.start_date, timedelta(hours=-DEFAULT_RESERVATION_BUFFER)
        )

    def get_end_time(self, harvest):
        return buffer_reservation_time(harvest.end_date)


class EquipmentTypeSerializer(serializers.ModelSerializer[EquipmentType]):
    class Meta:
        model = EquipmentType
        fields = ['name', 'name_fr', 'name_en']

    name = serializers.SerializerMethodField()

    def get_name(self, type):
        return type.name_fr


class HarvestDetailPropertySerializer(PropertySerializer):
    class Meta(PropertySerializer.Meta):
        fields = ['id', 'title', 'address', 'owner', 'neighborhood', 'longitude', 'latitude']

    neighborhood = serializers.StringRelatedField(many=False)


class HarvestListPropertySerializer(PropertySerializer):
    class Meta(PropertySerializer.Meta):
        fields = ['id', 'title', 'ladder_available', 'neighborhood']

    neighborhood = serializers.StringRelatedField(many=False)


class HarvestListSerializer(HarvestSerializer):
    class Meta:
        model = Harvest
        fields = [
            'id',
            'start_date',
            'start_time',
            'end_time',
            'date_range',
            'status',
            'status_display',
            'pick_leader',
            'trees',
            'property',
            'volunteers',
            'equipment_point',
        ]

    status_display = serializers.ReadOnlyField(source='get_status_display')
    property = HarvestListPropertySerializer(many=False, read_only=True)
    trees = PropertyTreeTypeSerializer(many=True, read_only=True)
    volunteers = serializers.SerializerMethodField()
    equipment_point = serializers.SerializerMethodField()

    def get_volunteers(self, harvest):
        return dict([(s, harvest.get_volunteers_count(s)) for s in RFP.Status])

    def get_equipment_point(self, obj: Harvest):
        point = obj.get_equipment_point()
        if point is None:
            return None

        return OrganizationSerializer(point, many=False, read_only=True).data


class EquipmentSerializer(serializers.ModelSerializer[Equipment]):
    class Meta:
        model = Equipment
        fields = '__all__'

    property = PropertyEquipmentSerializer(many=False, read_only=True)
    type = EquipmentTypeSerializer(many=False, read_only=True)


class OrganizationMapSerializer(serializers.ModelSerializer[Organization]):
    class Meta:
        model = Organization
        fields = [
            'actor_id',
            'civil_name',
            'is_beneficiary',
            'is_equipment_point',
            'latitude',
            'longitude',
        ]


class OrganizationSerializer(serializers.ModelSerializer[Organization]):
    class Meta:
        model = Organization
        fields = [
            'actor_id',
            'civil_name',
            'contact_person',
            'phone',
            'short_address',
            'address',
            'neighborhood',
            'description',
            'is_beneficiary',
            'beneficiary_description',
            'is_equipment_point',
            'equipment_description',
            'equipment',
            'inventory',
            'upcoming_reservations',
            'latitude',
            'longitude',
        ]

    contact_person = ContactPersonSerializer(many=False, read_only=True)
    neighborhood = NeighborhoodSerializer(many=False, read_only=True)
    equipment = EquipmentSerializer(many=True, read_only=True)
    inventory = serializers.SerializerMethodField()
    upcoming_reservations = ReservationHarvestSerializer(many=True, read_only=True)
    description = serializers.CharField(read_only=True)
    beneficiary_description = serializers.CharField(read_only=True)
    equipment_description = serializers.CharField(read_only=True)

    def get_inventory(self, org):
        return dict(
            [
                (lang, "&;".join([e.inventory(lang) for e in org.equipment.all()]))
                for lang in ['fr', 'en']
            ]
        )


class HarvestDetailOrganizationSerializer(OrganizationSerializer):
    class Meta:
        model = Organization
        fields = [
            'actor_id',
            'civil_name',
            'contact_person',
            'phone',
            'short_address',
            'address',
            'neighborhood',
            'description',
            'is_beneficiary',
            'beneficiary_description',
            'is_equipment_point',
            'equipment_description',
            'equipment',
            'inventory',
            'latitude',
            'longitude',
            'status',
        ]

    status = serializers.ReadOnlyField()
    description = serializers.CharField(read_only=True)
    beneficiary_description = serializers.CharField(read_only=True)
    equipment_description = serializers.CharField(read_only=True)


@typechecked
class HarvestDetailSerializer(HarvestSerializer):
    class Meta:
        model = Harvest
        exclude = [
            'owner_present',
            'owner_help',
            'owner_fruit',
            'publication_date',
            'date_created',
            'changed_by',
            'end_date',
            'equipment_reserved',
        ]

    trees = PropertyTreeTypeSerializer(many=True, read_only=True)
    property = HarvestDetailPropertySerializer(many=False, read_only=True)
    comments = CommentSerializer(many=True, read_only=True)
    about = serializers.SerializerMethodField()
    status_choices = serializers.SerializerMethodField()
    equipment_point = serializers.SerializerMethodField()
    reservation_start = serializers.SerializerMethodField()
    reservation_end = serializers.SerializerMethodField()
    equipment_points = serializers.SerializerMethodField()

    def __init__(self, *args, **kwargs):
        super(HarvestDetailSerializer, self).__init__(*args, **kwargs)
        self.unserialized_equipment_point = (
            self.instance.get_equipment_point() if self.instance is not None else None
        )

    def get_about(self, obj):
        return obj.about.html

    def get_status_choices(self, _obj):
        return Harvest.get_status_choices()

    def get_equipment_point(
        self, obj: Harvest
    ) -> Optional[ReturnDict[Mapping[str, Any], OrganizationSerializer]]:
        if self.unserialized_equipment_point is None:
            return None

        return OrganizationSerializer(
            self.unserialized_equipment_point, many=False, read_only=True
        ).data

    def get_reservation_start(self, obj: Harvest) -> Optional[str]:
        if self.unserialized_equipment_point is None:
            return None

        return buffer_reservation_time(
            obj.start_date, timedelta(hours=-DEFAULT_RESERVATION_BUFFER)
        )

    def get_reservation_end(self, obj: Harvest) -> Optional[str]:
        if self.unserialized_equipment_point is None:
            return None

        return buffer_reservation_time(obj.end_date)

    def get_equipment_points(self, obj: Harvest):
        reserved = Organization.objects.none()
        if self.unserialized_equipment_point:
            reserved = Organization.objects.filter(
                actor_id=self.unserialized_equipment_point.actor_id
            ).annotate(status=Value(Organization.EquipmentPointStatus.RESERVED))

        available = Organization.objects.none()
        if obj.start_date and obj.end_date and obj.status in Harvest.CAN_MAKE_RESERVATION_STATUSES:
            available = get_available_equipment_points(obj.start_date, obj.end_date).annotate(
                status=Value(Organization.EquipmentPointStatus.AVAILABLE)
            )

        not_available = (
            Organization.objects.filter(is_equipment_point=True)
            .exclude(actor_id__in=(available | reserved))
            .annotate(status=Value(Organization.EquipmentPointStatus.UNAVAILABLE))
        )

        return HarvestDetailOrganizationSerializer(
            list(chain(available, not_available, reserved)), many=True, read_only=True
        ).data


W = TypeVar("W", bound=WeightStatsRow)


def weight_field() -> serializers.DecimalField:
    return serializers.DecimalField(coerce_to_string=False, max_digits=10, decimal_places=2)


class StatsHighlightsSerializer(DataclassSerializer[StatsHighlights]):
    total_weight = weight_field()

    class Meta:
        dataclass = StatsHighlights


class WeightStatsRowSerializer(DataclassSerializer[W]):
    weight = weight_field()


class FruitStatsRowSerializer(WeightStatsRowSerializer[FruitStatsRow]):
    class Meta:
        dataclass = FruitStatsRow


class NeighborhoodStatsRowSerializer(WeightStatsRowSerializer[NeighborhoodStatsRow]):
    class Meta:
        dataclass = NeighborhoodStatsRow


class BeneficiaryStatsRowSerializer(WeightStatsRowSerializer[BeneficiaryStatsRow]):
    class Meta:
        dataclass = BeneficiaryStatsRow


class PickerStatsRowSerializer(DataclassSerializer[PickerStatsRow]):
    weight = weight_field()

    class Meta:
        dataclass = PickerStatsRow


STATS_TABLES = [
    (
        "fruit",
        _("Total per Fruit"),
        "fruits",
        [(_("Fruit"), "fruit_name"), (_("Harvests"), "harvests"), (_("Weight (lbs)"), "weight")],
    ),
    (
        "neighborhood",
        _("Total per Borough"),
        "neighborhoods",
        [(_("Borough"), "borough"), (_("Harvests"), "harvests"), (_("Weight (lbs)"), "weight")],
    ),
    (
        "beneficiary",
        _("Total per Beneficiary"),
        "beneficiaries",
        [
            (_("Beneficiary"), "beneficiary"),
            (_("Harvests"), "harvests"),
            (_("Weight (lbs)"), "weight"),
        ],
    ),
    (
        "picker",
        _("Total per Picker"),
        "pickers",
        [
            (_("Picker"), "picker"),
            (_("Leader"), "as_leader"),
            (_("Request"), "requests"),
            (_("Accepted"), "accepted"),
            (_("Recipient"), "as_recipient"),
            (_("Weight (lbs)"), "weight"),
        ],
    ),
]


class StatsSerializer(serializers.Serializer[Dict[str, Any]]):
    season = serializers.CharField(allow_null=True)
    highlights = HighlightsSerializer()
    fruits = FruitRowSerializer(many=True)
    neighborhoods = NeighborhoodRowSerializer(many=True)
    beneficiaries = BeneficiaryRowSerializer(many=True)
    pickers = PickerRowSerializer(many=True)

    def to_representation(self, instance: Dict[str, Any]) -> Dict[str, Any]:
        data = super().to_representation(instance)
        data["tables"] = [
            {
                "key": key,
                "title": str(title),
                "headers": [str(label) for label, _field in columns],
                "rows": [[row[field] for _label, field in columns] for row in data.pop(source)],
            }
            for key, title, source, columns in STATS_TABLES
        ]
        return data
