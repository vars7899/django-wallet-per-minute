from django.conf import settings
from django.utils import timezone
from rest_framework import serializers

from accounts.models import User

from .models import ConsultationSession, SessionCharge, SessionEvent

providers = User.objects.filter(role=User.Role.PROVIDER, is_active=True)


class EventSerializer(serializers.ModelSerializer):
    class Meta:
        model = SessionEvent
        fields = ["from_status", "to_status", "actor", "note", "at"]


class ChargeSerializer(serializers.ModelSerializer):
    class Meta:
        model = SessionCharge
        fields = ["minute", "amount", "charged_at"]


class SessionSerializer(serializers.ModelSerializer):
    user = serializers.CharField(source="user.username", read_only=True)
    provider = serializers.CharField(source="provider.username", read_only=True, default=None)
    provider_id = serializers.IntegerField(read_only=True)
    quoted_rate = serializers.SerializerMethodField()
    end_reason_display = serializers.CharField(source="get_end_reason_display", read_only=True)
    next_statuses = serializers.ListField(read_only=True)
    server_time = serializers.SerializerMethodField()
    billing_minute_seconds = serializers.SerializerMethodField()
    events = EventSerializer(many=True, read_only=True)
    charges = ChargeSerializer(many=True, read_only=True)

    class Meta:
        model = ConsultationSession
        fields = [
            "id", "user", "provider", "provider_id", "status", "next_statuses",
            "rate_per_minute", "quoted_rate", "billed_minutes", "amount_billed", "talk_seconds",
            "ended_by", "end_reason", "end_reason_display",
            "created_at", "started_at", "ended_at", "server_time", "billing_minute_seconds",
            "events", "charges",
        ]  # fmt: skip
        read_only_fields = fields

    def get_quoted_rate(self, s):
        """The rate the session will lock in when it starts (the provider's current rate)."""
        return s.rate_per_minute if s.rate_per_minute is not None else getattr(s.provider, "rate_per_minute", None)

    def get_server_time(self, s):
        return timezone.now()

    def get_billing_minute_seconds(self, s):
        return settings.BILLING_MINUTE_SECONDS


class CreateSessionSerializer(serializers.Serializer):
    provider = serializers.PrimaryKeyRelatedField(queryset=providers, required=False, allow_null=True)


class AssignSerializer(serializers.Serializer):
    provider = serializers.PrimaryKeyRelatedField(queryset=providers)
