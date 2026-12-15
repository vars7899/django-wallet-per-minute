from django.contrib.auth import authenticate
from rest_framework import generics, status
from rest_framework.authtoken.models import Token
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from wallet.services import wallet_for

from .models import User
from .serializers import LoginSerializer, ProviderSerializer, RateSerializer, RegisterSerializer, UserSerializer


def _token_response(user, http_status=status.HTTP_200_OK):
    token, _ = Token.objects.get_or_create(user=user)
    return Response({"token": token.key, "user": UserSerializer(user).data}, status=http_status)


@api_view(["POST"])
@permission_classes([AllowAny])
def register(request):
    s = RegisterSerializer(data=request.data)
    s.is_valid(raise_exception=True)
    user = s.save()
    wallet_for(user)
    return _token_response(user, status.HTTP_201_CREATED)


@api_view(["POST"])
@permission_classes([AllowAny])
def login(request):
    s = LoginSerializer(data=request.data)
    s.is_valid(raise_exception=True)
    user = authenticate(**s.validated_data)
    if user is None:
        raise AuthenticationFailed("Wrong username or password.")
    return _token_response(user)


@api_view(["GET", "PATCH"])
def me(request):
    """GET: the signed-in user. PATCH {rate_per_minute}: a provider changes their rate.

    A new rate applies to sessions that start later. A running session keeps the
    rate it copied when it started.
    """
    if request.method == "PATCH":
        if not request.user.is_provider:
            raise PermissionDenied("Only providers have a per-minute rate.")
        s = RateSerializer(request.user, data=request.data)
        s.is_valid(raise_exception=True)
        s.save()
    return Response(UserSerializer(request.user).data)


class ProviderList(generics.ListAPIView):
    """Public directory of providers, so users can compare rates before signing in."""

    permission_classes = [AllowAny]
    serializer_class = ProviderSerializer
    queryset = User.objects.filter(role=User.Role.PROVIDER, is_active=True).order_by("rate_per_minute", "id")
