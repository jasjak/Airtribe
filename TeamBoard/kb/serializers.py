from django.contrib.auth.models import User
from rest_framework import serializers

from .models import KBEntry


class RegisterSerializer(serializers.Serializer):
    username = serializers.CharField(max_length=150)
    password = serializers.CharField(write_only=True, min_length=6, trim_whitespace=False)
    company_name = serializers.CharField(max_length=255)
    email = serializers.EmailField()

    def validate_username(self, value: str) -> str:
        username = value.strip()
        if not username:
            raise serializers.ValidationError('Username cannot be blank.')
        if User.objects.filter(username__iexact=username).exists():
            raise serializers.ValidationError('A user with that username already exists.')
        return username

    def validate_password(self, value: str) -> str:
        if not value or not value.strip():
            raise serializers.ValidationError('Password cannot be blank.')
        return value

    def validate_company_name(self, value: str) -> str:
        company_name = value.strip()
        if not company_name:
            raise serializers.ValidationError('Company name cannot be blank.')
        return company_name


class LoginSerializer(serializers.Serializer):
    username = serializers.CharField()
    password = serializers.CharField(write_only=True, trim_whitespace=False)

    def validate_username(self, value: str) -> str:
        username = value.strip()
        if not username:
            raise serializers.ValidationError('Username cannot be blank.')
        return username

    def validate_password(self, value: str) -> str:
        if not value or not value.strip():
            raise serializers.ValidationError('Password cannot be blank.')
        return value


class KBQuerySerializer(serializers.Serializer):
    search = serializers.CharField(max_length=255, trim_whitespace=True)

    def validate_search(self, value: str) -> str:
        raw_value = self.initial_data.get('search')
        if not isinstance(raw_value, str):
            raise serializers.ValidationError('Search must be a string.')
        search_term = raw_value.strip()
        if not search_term:
            raise serializers.ValidationError('Search term cannot be blank.')
        if len(search_term) > 255:
            raise serializers.ValidationError('Search term cannot exceed 255 characters.')
        return search_term


class KBEntryResultSerializer(serializers.ModelSerializer):
    id = serializers.CharField(read_only=True)

    class Meta:
        model = KBEntry
        fields = ('id', 'question', 'answer', 'category')
