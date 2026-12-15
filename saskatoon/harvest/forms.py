import json
from datetime import datetime
from logging import getLogger
from types import SimpleNamespace
from typing import Any, Optional

from dal import autocomplete
from django import forms
from django.contrib.auth.models import Group
from django.db.models import QuerySet
from django.utils.translation import gettext_lazy as _
from phone_field.forms import PhoneFormField
from postalcodes_ca import parse_postal_code
from typeguard import typechecked

from harvest.models import (
    Comment,
    Equipment,
    Harvest,
    HarvestYield,
    Property,
    PropertyImage,
    RequestForParticipation as RFP,
    TreeType,
)
from harvest.utils import resize_and_save_image
from member.forms import validate_email
from member.models import AuthUser, Neighborhood, Organization, Person
from member.utils import is_equipment_point_available
from sitebase.models import Email, EmailType
from sitebase.serializers import EmailRFPSerializer
from sitebase.utils import is_quill_html_empty

logger = getLogger('saskatoon')


class RFPForm(forms.ModelForm[RFP]):
    """Request For Participation form."""

    class Meta:
        model = RFP
        fields = [
            'first_name',
            'last_name',
            'email',
            'phone',
            'number_of_pickers',
            'comment',
        ]

        labels = {
            'number_of_pickers': _("How many people are you?"),
        }

    first_name = forms.CharField(label=_("First name"))
    last_name = forms.CharField(label=_("Last name"))
    email = forms.EmailField(label=_("Email"), help_text=_("Enter a valid email address, please."))
    phone = PhoneFormField(label=_("Phone number"), max_length=18)
    comment = forms.CharField(label=_("Comments"), required=False, widget=forms.widgets.Textarea())

    def __init__(self, *args, **kwargs):
        self.request_user = kwargs.pop('request_user', None)
        if 'harvest' in kwargs:
            self.harvest = kwargs.pop('harvest')
        super().__init__(*args, **kwargs)

    def clean_email(self):
        email = self.cleaned_data['email'].strip()

        target_user = AuthUser.objects.filter(email=email).first()

        if target_user is None:
            return email

        if target_user == self.harvest.pick_leader:
            raise forms.ValidationError(_("A pick leader cannot volunteer for their own harvest."))

        # check if a request with the same email already exists
        if RFP.objects.filter(person=target_user.person, harvest_id=self.harvest.id).exists():
            if self.request_user.is_authenticated and self.request_user.email != email:
                self.error_message = _(
                    "This person has already submitted a request for this pick."
                )
            else:
                self.error_message = _("You have already submitted a request for this pick.")

            # errors are sent to the redirect page
            raise forms.ValidationError(self.error_message)

        return email

    def save(self, commit: bool = True) -> RFP:
        instance = super().save(commit=False)
        instance.harvest = self.harvest
        if not commit:
            return instance

        # check if a user with the same email is already registered
        email = self.cleaned_data['email']
        person_data = {
            'first_name': self.cleaned_data['first_name'],
            'family_name': self.cleaned_data['last_name'],
            'phone': self.cleaned_data['phone'],
        }
        auth_user = AuthUser.objects.filter(email=email).first()
        if auth_user is None:
            person = Person.objects.create(**person_data)
            auth_user = AuthUser.objects.create(email=email, person=person)
        elif auth_user.person is None:
            person = Person.objects.create(**person_data)
            auth_user.person = person
            auth_user.save()
        else:
            person = auth_user.person

        instance.person = person

        group, __ = Group.objects.get_or_create(name='volunteer')
        auth_user.groups.add(group)
        instance.save()

        pick_leader = instance.harvest.pick_leader
        if pick_leader is not None and pick_leader.person is not None:
            Email(
                recipient=pick_leader.person,
                type=EmailType.NEW_HARVEST_RFP,
                harvest=instance.harvest,
            ).send(data=dict(EmailRFPSerializer(instance).data))
        else:
            logger.error(
                "RFP %s: no notification sent, harvest %s has %s",
                instance.pk,
                instance.harvest.pk,
                "no pick leader" if pick_leader is None else "a pick leader with no person",
            )

        return instance


class RFPManageForm(forms.ModelForm[RFP]):
    """Pickleader RFP edit form."""

    class Meta:
        model = RFP
        fields = ['status', 'notes', 'send_email', 'email_body']
        widgets = {
            'status': forms.RadioSelect(),
            'notes': forms.widgets.Textarea(),
        }

    send_email = forms.BooleanField(
        label=_("Send confirmation email"),
        required=False,
        widget=forms.widgets.HiddenInput(),
    )

    email_body = forms.CharField(
        label=_("Message to requester"),
        required=False,
        widget=forms.widgets.HiddenInput(),
    )

    def __init__(self, *args, **kwargs):
        status = kwargs.pop('status')
        emailType = kwargs.pop('emailType')
        super().__init__(*args, **kwargs)

        if status in [s[0] for s in RFP.Status.choices]:
            self.fields['status'].widget = forms.widgets.HiddenInput()
            self.initial['status'] = status

        if emailType is not None:
            self.fields['send_email'].widget = forms.widgets.CheckboxInput()
            self.fields['email_body'].widget = forms.widgets.Textarea()
            harvest = self.instance.harvest
            self.email = Email(recipient=self.instance.person, type=emailType, harvest=harvest)
            self.initial['send_email'] = True
            self.initial['email_body'] = self.email.get_default_message(self.email.harvest_data)

    def clean(self):
        status = self.cleaned_data.get('status')
        if (
            status == RFP.Status.ACCEPTED
            and status != self.instance.status
            and self.instance.harvest.has_enough_pickers()
        ):
            raise forms.ValidationError(
                _(
                    "Enough pickers have already been accepted for this harvest. "
                    "To accept more, increase the number of required pickers first."
                )
            )

    def save(self, commit: bool = True) -> RFP:
        if commit and self.cleaned_data.get('send_email'):
            email_body = self.cleaned_data.get('email_body')
            self.email.send(email_body)

        return super().save(commit)


class CommentForm(forms.ModelForm[Comment]):
    class Meta:
        model = Comment
        fields = ['content']

    content = forms.CharField(
        label=_("Pickleader notes"),
        widget=forms.widgets.Textarea(
            attrs={
                'placeholder': _("Your comment here"),
                'maxlength': '500',
            }
        ),
        error_messages={
            'max_length': _(
                "Comments cannot be more than 500 characters long (it has %(show_value)s)."
            ),
        },
    )


class PropertyForm(forms.ModelForm[Property]):
    """Property base form."""

    class Meta:
        model = Property
        exclude = [
            'geom',
            'pending_contact_first_name',
            'pending_contact_family_name',
            'pending_contact_phone',
            'pending_contact_email',
            'pending_recurring',
            'pending_newsletter',
            'changed_by',
        ]
        widgets = {
            'owner': autocomplete.ModelSelect2('owner-autocomplete'),
            'trees': autocomplete.ModelSelect2Multiple('tree-autocomplete'),
            'neighborhood': autocomplete.ModelSelect2('neighborhood-autocomplete'),
            'additional_info': forms.Textarea(),
            'avg_nb_required_pickers': forms.NumberInput(),
        }

    approximative_maturity_date = forms.DateField(
        required=False,
    )

    field_order = ['pending', 'is_active', 'authorized', 'owner']

    def clean(self):
        super().clean()
        data = self.cleaned_data
        if 'owner' not in data:
            return data  # report 'owner' field error
        if not data.get('pending'):
            owner = data['owner']
            email = data.get('owner_email')  # may be provided in PropertyCreateForm

            if owner is None and email is None:
                raise forms.ValidationError(
                    _("Owner must be set before property can be marked as validated")
                )

            if owner is not None:
                if owner.is_person:
                    email = owner.person.email
                elif owner.is_organization:
                    email = owner.organization.email

            if email is None:
                raise forms.ValidationError(
                    _(
                        "Owner must have an email address before the property can be marked as validated"
                    )
                )

        return data


class PropertyCreateForm(PropertyForm):
    """Property create form."""

    create_new_owner = forms.BooleanField(label=_("Register new owner"), required=False)
    owner_first_name = forms.CharField(
        label=_("First Name"), help_text=_("This field is required"), required=False
    )

    owner_last_name = forms.CharField(label=_("Last Name"), required=False)

    owner_phone = PhoneFormField(label=_("Phone"), max_length=18, required=False)

    owner_email = forms.EmailField(
        label=_("Email"), help_text=_("This field is required"), required=False
    )

    owner_same_address = forms.BooleanField(
        label=_("Same address as property"), initial=True, required=False
    )

    owner_street_number = forms.CharField(label=_("Number"), max_length=10, required=False)

    owner_street = forms.CharField(label=_("Street"), max_length=50, required=False)

    owner_complement = forms.CharField(label=_("Complement"), max_length=150, required=False)

    owner_postal_code = forms.CharField(label=_("Postal code"), max_length=10, required=False)

    owner_neighborhood = forms.ModelChoiceField(
        queryset=Neighborhood.objects.all(), label=_("Borough"), required=False
    )

    def clean(self):
        data = super().clean()
        if 'owner' not in data or 'owner_email' in self.errors:
            return data  # report field errors
        if not data['owner']:
            if data['owner_email'] and data.get('owner_first_name'):
                validate_email(data['owner_email'])
            else:
                raise forms.ValidationError(
                    _(
                        "You must either select an Owner or create "
                        "a new one and provide their personal information"
                    )
                )
            if not data.get('owner_same_address') and not data.get('owner_neighborhood'):
                self.add_error('owner_neighborhood', _("This field is required"))
        return data

    def save(self, commit: bool = True) -> Property:
        instance = super().save(commit)
        if commit and not self.cleaned_data['owner']:
            if self.cleaned_data['owner_same_address']:
                address = {
                    'street_number': instance.street_number,
                    'street': instance.street,
                    'complement': instance.complement,
                    'postal_code': instance.postal_code,
                    'neighborhood': instance.neighborhood,
                }
            else:
                address = {
                    'street_number': self.cleaned_data['owner_street_number'],
                    'street': self.cleaned_data['owner_street'],
                    'complement': self.cleaned_data['owner_complement'],
                    'postal_code': self.cleaned_data['owner_postal_code'],
                    'neighborhood': self.cleaned_data['owner_neighborhood'],
                }

            person = Person.objects.create(
                first_name=self.cleaned_data['owner_first_name'],
                family_name=self.cleaned_data['owner_last_name'],
                phone=self.cleaned_data['owner_phone'],
                **address,
            )
            auth_user = AuthUser.objects.create(
                email=self.cleaned_data['owner_email'], person=person
            )
            auth_user.set_roles(['owner'])

            instance.owner = person
            instance.save()

        return instance


class PublicPropertyForm(forms.ModelForm[Property]):
    class Meta:
        model = Property
        fields = (
            'pending',
            'pending_contact_first_name',
            'pending_contact_family_name',
            'pending_contact_email',
            'pending_contact_phone',
            'pending_recurring',
            'authorized',
            'trees',
            'number_of_trees',
            'approximative_maturity_date',
            'trees_location',
            'trees_accessibility',
            'neighbor_access',
            'compost_bin',
            'ladder_available',
            'ladder_available_for_outside_picks',
            'harvest_every_year',
            'avg_nb_required_pickers',
            'fruits_height',
            'street_number',
            'street',
            'complement',
            'postal_code',
            'neighborhood',
            'city',
            'state',
            'country',
            'additional_info',
            'pending_newsletter',
        )
        labels = {
            'pending_contact_phone': _("Phone number"),
            'pending_contact_family_name': _("Last name"),
        }

        widgets = {
            'pending': forms.HiddenInput(),
            'trees': autocomplete.ModelSelect2Multiple('tree-autocomplete'),
            'neighborhood': autocomplete.ModelSelect2('neighborhood-autocomplete'),
            'avg_nb_required_pickers': forms.NumberInput(),
        }

    pending_contact_first_name = forms.CharField(
        label=_("First Name"),
        required=True,
    )

    pending_contact_email = forms.EmailField(
        label=_("Email"),
        required=True,
    )

    neighbor_access = forms.BooleanField(
        label=_("Volunteers have permission to go on the neighbours property to access fruits"),
        required=False,
    )

    compost_bin = forms.BooleanField(
        label=_("I have a compost bin where you can leave rotten fruit"),
        required=False,
    )

    ladder_available = forms.BooleanField(
        label=_("I have a ladder that can be used during the harvest"),
        required=False,
    )

    ladder_available_for_outside_picks = forms.BooleanField(
        label=_("I would lend my ladder for another harvest nearby"),
        required=False,
    )

    harvest_every_year = forms.BooleanField(
        label=_("My tree(s)/vine(s) produce fruit every year"),
        help_text=_(
            "if not, please include info about frequency in additional comments at the bottom"
        ),
        required=False,
    )

    pending_recurring = forms.ChoiceField(
        label=_("Have you already registered your property in the past?"),
        choices=[(True, _('Yes')), (False, _('No'))],
        widget=forms.RadioSelect,
    )

    authorized = forms.ChoiceField(
        label=_("Do you give us permission to harvest your tree(s) and/or vine(s) this season?"),
        choices=[
            (True, _("Yes")),
            (False, _("Not this year, but maybe in future seasons")),
        ],
        widget=forms.RadioSelect(),
        required=True,
    )

    approximative_maturity_date = forms.DateField(
        required=False,
    )

    trees_location = forms.CharField(
        label=_("Location of tree(s) or vine(s)"),
        help_text=_("Location on the property (e.g. Front yard, back yard, etc.)"),
        required=False,
    )

    trees_accessibility = forms.CharField(
        label=_('Access to tree(s) or vine(s)'),
        help_text=_(
            "Any info on how to access the tree(s) or vine(s)"
            "(e.g. locked gate in back, publicly accessible from sidewalk, etc.)"
        ),
        required=False,
    )

    avg_nb_required_pickers = forms.DecimalField(
        label=_("Number of pickers"),
        help_text=_("Approximate number of pickers needed for a two-hour harvesting period."),
        required=False,
    )

    fruits_height = forms.DecimalField(label=_("Height of lowest fruits (meters)"), required=False)

    street_number = forms.DecimalField(label=_("Address number"), required=True)

    number_of_trees = forms.DecimalField(
        label=_("Total number of trees/vines on this property"), required=True
    )

    street = forms.CharField(label=_("Street name"), required=True)

    complement = forms.DecimalField(label=_("Apartment # (if applicable)"), required=False)

    postal_code = forms.CharField(required=True)

    pending_newsletter = forms.BooleanField(
        label=_(
            "I would like to receive emails from "
            "Les Fruits Défendus such as newsletters and updates"
        ),
        required=False,
    )

    additional_info = forms.CharField(
        help_text=_(
            "Any additional information that we should be aware of "
            "(e.g. details about how often tree produces fruit, "
            "fruit description if not already in the list, etc.)"
        ),
        widget=forms.widgets.Textarea(),
        required=False,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.initial['pending'] = True
        self.fields['avg_nb_required_pickers'].widget.attrs['min'] = 1
        self.fields['number_of_trees'].widget.attrs['min'] = 1
        self.fields['fruits_height'].widget.attrs['min'] = 1
        self.fields['street_number'].widget.attrs['min'] = 0.0
        self.fields['complement'].widget.attrs['min'] = 0.0

    def clean(self):
        super().clean()
        cleaned_data = self.cleaned_data
        logger.info("Pending property form submitted by %s", cleaned_data['pending_contact_email'])

        postal_code = cleaned_data['postal_code'].replace(" ", "")
        try:
            cleaned_data['postal_code'] = parse_postal_code(postal_code)
        except ValueError as invalid_postal_code:
            raise forms.ValidationError(str(invalid_postal_code))

        return cleaned_data

    def save(self, commit: bool = True) -> Property:
        pending_property = super().save(commit)
        if commit:
            logger.info("Pending property successfully saved: %s", pending_property)

        return pending_property


@typechecked
class HarvestForm(forms.ModelForm[Harvest]):
    class Meta:
        model = Harvest
        fields = (
            'status',
            'property',
            'trees',
            'owner_present',
            'owner_help',
            'owner_fruit',
            'pick_leader',
            'start_date',
            'end_date',
            'publication_date',
            'nb_required_pickers',
            'about',
        )
        widgets = {
            'property': autocomplete.ModelSelect2('property-autocomplete'),
            'trees': autocomplete.ModelSelect2Multiple(
                url='tree-autocomplete', forward=['property']
            ),
            'pick_leader': autocomplete.ModelSelect2('pickleader-autocomplete'),
            'nb_required_pickers': forms.NumberInput(),
        }

    id = forms.IntegerField(widget=forms.HiddenInput(), required=False)

    status = forms.ChoiceField(choices=Harvest.get_status_choices())

    start_date = forms.DateTimeField(label=_('Start date/time'), required=True)

    end_date = forms.DateTimeField(label=_('End date/time'), required=True)

    publication_date = forms.DateTimeField(
        label=_("Publication date (optional)"),
        help_text=_("Leave this field empty to publish harvest as soon as possible"),
        required=False,
    )

    equipment_point = forms.ModelChoiceField(
        queryset=Organization.objects.all(),
        widget=autocomplete.ModelSelect2(
            url='equipmentpoint-autocomplete',
            forward=['id', 'start_date', 'end_date'],
        ),
        label=_("Equipment Point"),
        help_text=Harvest.CANNOT_MAKE_RESERVATION_MESSAGE,
        required=False,
    )

    def __init__(self, *args, **kwargs) -> None:
        if "yields" in kwargs:
            self.yields = kwargs.pop('yields')
        super().__init__(*args, **kwargs)

        instance = kwargs.get('instance', SimpleNamespace())

        # we need the id for autocompletion
        self.initial['id'] = getattr(instance, 'id', None)
        self.initial['equipment_point'] = (
            instance.get_equipment_point() if isinstance(instance, Harvest) else None
        )

    def clean_end_date(self) -> datetime:
        """Derive end date from start date"""
        start = self.cleaned_data['start_date']
        end = self.cleaned_data['end_date']
        status = self.cleaned_data['status']

        if start.date() != end.date() and status not in [
            Harvest.Status.ORPHAN,
            Harvest.Status.ADOPTED,
            Harvest.Status.CANCELLED,
        ]:
            raise forms.ValidationError(
                _(
                    "Harvests cannot be scheduled over multiple days: "
                    "start and end dates must match."
                )
            )

        if end <= start:
            raise forms.ValidationError(_("End time must be after start time"))

        return end

    def clean_trees(self) -> QuerySet[TreeType]:
        """Make sure selected trees are registered on property"""
        property = self.cleaned_data['property']
        selected_trees = self.cleaned_data['trees']
        invalid_trees = []
        for tree in selected_trees:
            if tree not in property.trees.all():
                invalid_trees.append(f"{tree.name_fr} ({tree.name_en})")
        if invalid_trees:
            raise forms.ValidationError(
                _("Selected tree(s) <{}> not registered on the selected property.").format(
                    "; ".join(invalid_trees)
                )
            )

        return selected_trees

    def clean_about(self):
        """Make sure announcement is filled before publishing"""
        status = self.cleaned_data['status']
        about = self.cleaned_data['about']
        if status not in [
            Harvest.Status.ORPHAN,
            Harvest.Status.ADOPTED,
            Harvest.Status.PENDING,
            Harvest.Status.CANCELLED,
        ] and (not about or is_quill_html_empty(json.loads(about).get('html'))):
            raise forms.ValidationError(
                _("Please fill in the public announcement to be published on the calendar.")
            )

        return about

    def clean_equipment_point(self) -> Optional[Organization]:
        """Clear equipment point if no longer available or harvest status is incompatible"""
        equipment_point = self.cleaned_data['equipment_point']
        if equipment_point is None:
            return None

        status = self.cleaned_data['status']
        is_new_reservation = equipment_point != self.initial.get('equipment_point')
        if status not in Harvest.CAN_HAVE_RESERVATION_STATUSES or (
            is_new_reservation and status not in Harvest.CAN_MAKE_RESERVATION_STATUSES
        ):
            raise forms.ValidationError(Harvest.CANNOT_MAKE_RESERVATION_MESSAGE)

        try:
            harvest_id = self.cleaned_data['id']
            harvest = Harvest.objects.get(pk=harvest_id)
        except (Harvest.DoesNotExist, ValueError):
            harvest = None

        start = self.cleaned_data.get('start_date', None)
        end = self.cleaned_data.get('end_date', None)

        if not is_equipment_point_available(equipment_point, start, end, harvest):
            raise forms.ValidationError(
                _("The {} equipment point is no longer available.").format(
                    equipment_point.civil_name
                )
            )

        return equipment_point

    def clean(self) -> dict[str, Any]:
        """Make sure pick_leader and status fields are compatible"""
        data = super().clean() or {}

        if data['status'] == Harvest.Status.ORPHAN:
            if data['pick_leader'] is not None:
                data['status'] = Harvest.Status.ADOPTED

            if self.instance.pk:
                unresolved_requests = self.instance.requests.filter(
                    status__in=[RFP.Status.PENDING, RFP.Status.ACCEPTED]
                )
                if unresolved_requests.exists():
                    raise forms.ValidationError(
                        _("This harvest cannot be left orphan, please resolve requests first.")
                    )

        if data['pick_leader'] is None and data['status'] not in [
            Harvest.Status.ORPHAN,
            Harvest.Status.PENDING,
            Harvest.Status.CANCELLED,
        ]:
            raise forms.ValidationError(
                _("You must choose a pick leader or change harvest status")
            )

        return data

    def save(self, commit: bool = False) -> Harvest:
        """
        Convert list of autocomplete equipment points into all equipment
        owned by said equipment points. i.e. Reserving an equipment point
        will reserve all its equipment for the duration of the harvest.
        """
        # Instance must have an id before we can assign ManyToMany relationships
        instance = super().save(commit=True)

        equipment_point = self.cleaned_data['equipment_point']
        if equipment_point is not None:
            # To keep things simple, pick leaders must reserve entire equipment points.
            # But in the interest of allowing a more granular system in the future,
            # the harvest model still has a list of reserved equipment. This means that
            # any equipment reservation for a harvest will make that entire equipment
            # point reserved, even if part of it's equipment has not been added to the harvest
            instance.equipment_reserved.set(Equipment.objects.filter(owner=equipment_point))
            instance.save()

        return instance


class HarvestYieldForm(forms.ModelForm[HarvestYield]):
    class Meta:
        model = HarvestYield
        fields = '__all__'
        widgets = {
            'recipient': autocomplete.ModelSelect2('actor-autocomplete'),
            'tree': autocomplete.ModelSelect2('tree-autocomplete'),
        }


class EquipmentForm(forms.ModelForm[Equipment]):
    """Equipment form."""

    class Meta:
        model = Equipment
        fields = ['owner', 'type', 'description', 'count']
        widgets = {
            'owner': autocomplete.ModelSelect2(
                'equipmentpoint-autocomplete',
            ),
        }
        labels = {
            'owner': _('Equipment Point'),
        }


class PropertyImageForm(forms.ModelForm[PropertyImage]):
    """Property image form"""

    class Meta:
        model = PropertyImage
        fields = ['image', 'description']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

    def clean_image(self):
        image = self.cleaned_data['image']
        for validator in self._meta.model._meta.get_field('image').validators:
            validator(image)
        if image.size > 25 * 1024 * 1024:
            raise forms.ValidationError(_("Image is too large (maximum 25MB)."))

        try:
            resized = resize_and_save_image(image, image.name)
        except Exception as e:
            logger.exception("Could not process uploaded image %s: %s", image.name, e)
            raise forms.ValidationError(
                _("Could not process the uploaded image. Please ensure it is a valid image file.")
            ) from e
        return resized
