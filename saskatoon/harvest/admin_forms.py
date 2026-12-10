from dal import autocomplete
from django import forms
from django.contrib import admin
from django.utils.translation import gettext_lazy as _

from harvest.forms import HarvestYieldForm
from harvest.models import (
    Equipment,
    HarvestImage,
    HarvestYield,
    RequestForParticipation as RFP,
)
from member.models import Organization


class RFPPersonInline(admin.TabularInline[RFP, RFP]):
    model = RFP
    extra = 1


class HarvestYieldInline(admin.TabularInline[HarvestYield, HarvestYield]):
    model = HarvestYield
    form = HarvestYieldForm
    extra = 1


class HarvestImageInline(admin.TabularInline[HarvestImage, HarvestImage]):
    model = HarvestImage
    extra = 1


class EquipmentAdminForm(forms.ModelForm[Equipment]):
    def clean(self):
        cleaned_data = super(EquipmentAdminForm, self).clean()
        owner = self.cleaned_data.get('owner')
        if not owner:
            raise forms.ValidationError(_('An owner is required.'))
        if not Organization.objects.filter(pk=owner.pk, is_equipment_point=True).exists():
            raise forms.ValidationError(_('The owner must be an equipment point.'))
        return cleaned_data

    class Meta:
        model = Equipment
        exclude = ['property']
        widgets = {
            'owner': autocomplete.ModelSelect2('equipmentpoint-autocomplete'),
        }
        labels = {
            'owner': 'Equipment Point',
        }
