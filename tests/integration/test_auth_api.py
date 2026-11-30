"""
Integration tests for authentication API endpoints.
"""

import pytest
from django.urls import reverse
from rest_framework import status

from tests.factories import UserFactory


@pytest.mark.django_db
@pytest.mark.integration
class TestAuthenticationAPI:
    """Test cases for authentication endpoints."""

    def test_login_success(self, api_client):
        """Test successful login returns JWT tokens."""
        user = UserFactory(password='testpass123')

        response = api_client.post('/auth/login/', {
            'username': user.username,
            'password': 'testpass123'
        })

        assert response.status_code == status.HTTP_200_OK
        assert 'access' in response.data or 'key' in response.data

    def test_login_invalid_credentials(self, api_client):
        """Test login with invalid credentials returns error."""
        user = UserFactory(password='testpass123')

        response = api_client.post('/auth/login/', {
            'username': user.username,
            'password': 'wrongpassword'
        })

        assert response.status_code in [status.HTTP_400_BAD_REQUEST, status.HTTP_401_UNAUTHORIZED]

    def test_login_nonexistent_user(self, api_client):
        """Test login with non-existent user returns error."""
        response = api_client.post('/auth/login/', {
            'username': 'nonexistent',
            'password': 'anypassword'
        })

        assert response.status_code in [status.HTTP_400_BAD_REQUEST, status.HTTP_401_UNAUTHORIZED]

    def test_logout_authenticated_user(self, authenticated_client, user):
        """Logout revokes the refresh token (token_blacklist is installed, so
        the refresh token must be sent in the body)."""
        from rest_framework_simplejwt.tokens import RefreshToken
        response = authenticated_client.post('/auth/logout/', {'refresh': str(RefreshToken.for_user(user))})

        assert response.status_code == status.HTTP_200_OK

    def test_token_refresh(self, api_client):
        """Test token refresh endpoint."""
        user = UserFactory(password='testpass123')

        # First login to get tokens
        login_response = api_client.post('/auth/login/', {
            'username': user.username,
            'password': 'testpass123'
        })

        # Check if we have refresh token in response
        if 'refresh' in login_response.data:
            refresh_token = login_response.data['refresh']

            # Try to refresh
            refresh_response = api_client.post('/auth/token/refresh/', {
                'refresh': refresh_token
            })

            assert refresh_response.status_code == status.HTTP_200_OK
            assert 'access' in refresh_response.data


@pytest.mark.django_db
@pytest.mark.integration
class TestUserRegistrationAPI:
    """Test cases for user registration endpoints."""

    def test_registration_success(self, api_client):
        """Test successful user registration."""
        data = {
            'username': 'newuser',
            'email': 'newuser@example.com',
            'password1': 'TestPass123!',
            'password2': 'TestPass123!'
        }

        response = api_client.post('/auth/registration/', data)

        # Registration should return 201 Created or 200 OK
        assert response.status_code in [status.HTTP_200_OK, status.HTTP_201_CREATED]

    def test_registration_password_mismatch(self, api_client):
        """Test registration fails with mismatched passwords."""
        data = {
            'username': 'newuser',
            'email': 'newuser@example.com',
            'password1': 'TestPass123!',
            'password2': 'DifferentPass!'
        }

        response = api_client.post('/auth/registration/', data)

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    def test_registration_duplicate_username(self, api_client):
        """Test registration fails with duplicate username."""
        existing_user = UserFactory(username='existinguser')

        data = {
            'username': 'existinguser',
            'email': 'newemail@example.com',
            'password1': 'TestPass123!',
            'password2': 'TestPass123!'
        }

        response = api_client.post('/auth/registration/', data)

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    def test_registration_weak_password(self, api_client):
        """Test registration fails with weak password."""
        data = {
            'username': 'newuser',
            'email': 'newuser@example.com',
            'password1': '123',
            'password2': '123'
        }

        response = api_client.post('/auth/registration/', data)

        assert response.status_code == status.HTTP_400_BAD_REQUEST


