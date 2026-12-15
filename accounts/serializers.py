from rest_framework import serializers

from .models import User


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "username", "role", "rate_per_minute"]


class ProviderSerializer(serializers.ModelSerializer):
    min_balance_to_start = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)

    class Meta:
        model = User
        fields = ["id", "username", "rate_per_minute", "min_balance_to_start"]


class RateSerializer(serializers.ModelSerializer):
    rate_per_minute = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=1, max_value=100000)

    class Meta:
        model = User
        fields = ["rate_per_minute"]


class LoginSerializer(serializers.Serializer):
    username = serializers.CharField()
    password = serializers.CharField(trim_whitespace=False)


class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=8)
    rate_per_minute = serializers.DecimalField(
        max_digits=10, decimal_places=2, min_value=1, max_value=100000, required=False, allow_null=True
    )

    class Meta:
        model = User
        fields = ["id", "username", "password", "role", "rate_per_minute"]

    def validate(self, data):
        if data.get("role") == User.Role.PROVIDER:
            if not data.get("rate_per_minute"):
                raise serializers.ValidationError({"rate_per_minute": "Providers must set a per-minute rate."})
        else:
            data["rate_per_minute"] = None
        return data

    def create(self, data):
        return User.objects.create_user(**data)
