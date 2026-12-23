from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed

from .models import Company


class APIKeyAuthentication(BaseAuthentication):
    """Authenticate requests carrying an X-API-Key header."""

    keyword = 'X-API-Key'

    def authenticate(self, request):
        raw_key = request.headers.get(self.keyword)
        if raw_key is None:
            return None

        api_key = raw_key.strip()
        if not api_key:
            raise AuthenticationFailed('Invalid API key.')

        company = Company.objects.select_related('user').filter(api_key=api_key).first()
        if company is None or not company.user.is_active:
            raise AuthenticationFailed('Invalid API key.')

        return (company.user, company)

    def authenticate_header(self, request):
        return self.keyword
