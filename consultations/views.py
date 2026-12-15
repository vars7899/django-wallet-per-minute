from django.db.models import Q
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from . import services
from .models import ConsultationSession
from .serializers import AssignSerializer, CreateSessionSerializer, SessionSerializer


class SessionViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """Sessions you are part of, as the user or as the provider.

    Every state change is a POST to /api/sessions/{id}/<action>/. Rules (who may act,
    which transitions exist) live in consultations/services.py.
    """

    serializer_class = SessionSerializer

    base_queryset = ConsultationSession.objects.select_related("user", "provider").prefetch_related("events", "charges")

    def get_queryset(self):
        me = self.request.user
        return self.base_queryset.filter(Q(user=me) | Q(provider=me))

    def _reply(self, session, http_status=status.HTTP_200_OK):
        # Not get_queryset(): after a decline the provider is no longer on the session.
        return Response(SessionSerializer(self.base_queryset.get(pk=session.pk)).data, status=http_status)

    def create(self, request):
        """POST {provider?}: book a session. With a provider it is assigned straight away."""
        s = CreateSessionSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        return self._reply(
            services.create_session(request.user, s.validated_data.get("provider")), status.HTTP_201_CREATED
        )

    @action(detail=True, methods=["post"])
    def assign(self, request, pk=None):
        s = AssignSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        return self._reply(services.assign(self.get_object().pk, request.user, s.validated_data["provider"]))

    @action(detail=True, methods=["post"])
    def accept(self, request, pk=None):
        return self._reply(services.accept(self.get_object().pk, request.user))

    @action(detail=True, methods=["post"])
    def decline(self, request, pk=None):
        return self._reply(services.decline(self.get_object().pk, request.user))

    @action(detail=True, methods=["post"])
    def start(self, request, pk=None):
        return self._reply(services.start(self.get_object().pk, request.user))

    @action(detail=True, methods=["post"])
    def end(self, request, pk=None):
        return self._reply(services.end(self.get_object().pk, request.user))

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        return self._reply(services.cancel(self.get_object().pk, request.user))

    @action(detail=True, methods=["post"])
    def bill(self, request, pk=None):
        """Billing tick. Clients (or a scheduler) call it periodically while the session runs."""
        return self._reply(services.bill(self.get_object().pk))
