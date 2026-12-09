from typing import Any, List

from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.utils.decorators import method_decorator
from django.views.generic import TemplateView, View

from harvest.models import Harvest
from member.permissions import is_pickleader_or_core_or_admin
from saskatoon.settings import VOLUNTEER_WAIVER_PDF_PATH
from sitebase.models import FAQList, PageContent


class Index(TemplateView):
    """Home page."""

    template_name = 'app/index.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        content_types: List[PageContent.Type] = (
            [
                PageContent.Type.GUIDES_INTRO,
                PageContent.Type.GUIDES_ADOPT,
                PageContent.Type.GUIDES_PUBLISH,
                PageContent.Type.GUIDES_PICKERS,
                PageContent.Type.GUIDES_DISTRIBUTION,
                PageContent.Type.GUIDES_RESOURCES,
            ]
            if self.request.user.is_authenticated
            else [
                PageContent.Type.HOME_INTRO,
                PageContent.Type.HOME_VOLUNTEER,
                PageContent.Type.HOME_OWNER,
                PageContent.Type.HOME_BENEFICIARY,
                PageContent.Type.HOME_PICKLEADER,
                PageContent.Type.FAQ,
            ]
        )

        for content_type in content_types:
            context[content_type.value] = PageContent.get(
                type=content_type, lang=self.request.LANGUAGE_CODE
            )

        return context

    def dispatch(self, request, *args, **kwargs):
        """Redirect users based on AuthUser checks."""

        user = self.request.user

        if user.is_authenticated:
            if not user.agreed_terms:
                return redirect('terms_conditions')

            if user.is_onboarding and user.person is not None:
                return redirect('onboarding-person-update', user.person.pk)

            if user.has_temporary_password:
                return redirect('change-password')

        return super().dispatch(request, *args, **kwargs)


class FAQView(TemplateView):
    """Frequently Asked Questions page."""

    template_name = 'app/faq.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        lang = self.request.LANGUAGE_CODE

        context['content'] = PageContent.get(type=PageContent.Type.FAQ, lang=lang)

        faqs = FAQList.objects.filter(is_active=True)
        if faqs.exists():
            context['FAQs'] = [
                {
                    'title': getattr(faq, f"title_{lang}"),
                    'items': [item.dict(lang) for item in faq.items.all()],
                }
                for faq in faqs
            ]

        return context


class AboutView(TemplateView):
    """About Us page."""

    template_name = 'app/about.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        lang = self.request.LANGUAGE_CODE

        context['about'] = PageContent.get(type=PageContent.Type.ABOUT_US, lang=lang)
        context['values'] = PageContent.get(type=PageContent.Type.ABOUT_VALUES, lang=lang)
        context['roles'] = PageContent.get(type=PageContent.Type.ABOUT_ROLES, lang=lang)

        return context


class TermsConditionsView(LoginRequiredMixin, TemplateView):
    """
    Show terms and conditions with option to agree, updating AuthUser.
    """

    template_name = 'app/terms_conditions.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['content'] = PageContent.get(
            type=PageContent.Type.TERMS_CONDITIONS, lang=self.request.LANGUAGE_CODE
        )

        return context

    def post(self, *args, **kwargs):
        user = self.request.user
        if user.is_authenticated:
            user.agreed_terms = True
            user.save()
        return redirect('home')


class PrivacyPolicyView(TemplateView):
    template_name = 'app/privacy_policy.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['content'] = PageContent.get(
            type=PageContent.Type.PRIVACY_POLICY, lang=self.request.LANGUAGE_CODE
        )
        return context


@method_decorator(login_required, name='dispatch')
class RestrictedPDFView(View):
    """Serve PDF file for specific user groups"""

    ALLOWED_GROUPS = ['admin', 'core', 'pickleader']
    PDF_PATH = ""  # absolute path

    def get(self, request, *args, **kwargs):
        if request.user.groups.filter(name__in=self.ALLOWED_GROUPS).exists():
            try:
                with open(self.PDF_PATH, 'rb') as pdf:
                    return HttpResponse(pdf, content_type='application/pdf')
            except FileNotFoundError:
                return handler404(request, FileNotFoundError)
        else:
            return handler403(request, PermissionDenied)


class VolunteerWaiverPDFView(RestrictedPDFView):
    PDF_PATH = VOLUNTEER_WAIVER_PDF_PATH


class Calendar(TemplateView):
    """Calendar wrapper view"""

    template_name = 'app/calendar/view.html'

    def dispatch(self, request, *args, **kwargs):
        return super(Calendar, self).dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super(Calendar, self).get_context_data(**kwargs)
        context['view'] = "calendar"
        return context


class JsonCalendar(View):
    """Calendar events"""

    def get(self, request, *args, **kwargs):
        start_date = request.GET.get('start')
        end_date = request.GET.get('end')
        harvests = Harvest.objects.filter(
            start_date__isnull=False,
            end_date__isnull=False,
        )

        if request.user.is_authenticated:
            q1 = Q(start_date__gte=start_date, end_date__lte=end_date)
            q2 = Q(status__in=[Harvest.Status.ORPHAN, Harvest.Status.ADOPTED])
            harvests = harvests.filter(q1 | q2).distinct()
        else:
            harvests = harvests.filter(start_date__gte=start_date, end_date__lte=end_date)

        user = self.request.user
        events = []
        for harvest in harvests:
            if (
                user.is_authenticated and is_pickleader_or_core_or_admin(user)
            ) or harvest.is_publishable():
                # https://fullcalendar.io/docs/event-object
                event: dict[str, Any] = dict()

                event['url'] = reverse_lazy('rfp-create', kwargs={'hid': harvest.id})
                colors: dict[str, str] = {
                    Harvest.Status.SCHEDULED: "#e8ad2bcc",  # btn-warning
                    Harvest.Status.READY: "#2da4f0cc",  # btn-info
                    Harvest.Status.SUCCEEDED: "#8bc34acc",  # btn-success
                    Harvest.Status.CANCELLED: "#ff2079cc",  # btn-danger
                    Harvest.Status.ADOPTED: "#440bd466",  # btn-primary
                    Harvest.Status.ORPHAN: "#cccccccc",
                }
                event['display'] = "block"
                event['backgroundColor'] = colors.get(harvest.status, "#d4c7f9")
                event['borderColor'] = event['backgroundColor']
                event['textColor'] = "#000"
                event['title'] = harvest.get_public_title()

                # http://fullcalendar.io/docs/timezone/timezone/
                event['allday'] = "false"
                event['start'] = harvest.get_local_start()
                event['end'] = harvest.get_local_end()

                event['extendedProps'] = {
                    'start_date': event['start'].strftime("%a. %b. %-d, %Y"),
                    'start_time': event['start'].strftime("%-I:%M %p"),
                    'end_date': event['end'].strftime("%a. %b. %-d, %Y"),
                    'end_time': event['end'].strftime("%-I:%M %p"),
                    'harvest_id': harvest.id,
                    'description': harvest.about.html,
                    'status': harvest.status,
                    'nb_required_pickers': harvest.nb_required_pickers,
                    'nb_requests': harvest.get_volunteers_count(None),
                    'trees': harvest.get_fruits(),
                    'total_harvested': harvest.get_total_distribution(),
                }

                events.append(event)
                del event

        return JsonResponse(events, safe=False)


def handler400(request, exception):
    return render(request, 'app/errors/400.html')


def handler403(request, exception):
    return render(request, 'app/errors/403.html', status=403)


def handler404(request, exception):
    return render(request, 'app/errors/404.html')


def handler500(request):
    return render(request, 'app/errors/500.html')


def handler403_csrf_failue(request, reason=""):
    return render(request, 'app/errors/403_csrf.html', status=403)
