"""
WhatsApp Business API Service

Handles sending messages via WhatsApp Business API (Cloud API).
Supports template messages, media messages, and webhook handling for delivery status.

Requirements (FR114-FR117):
- FR114: Send WhatsApp notifications for critical events
- FR115: Template message support for standard notifications
- FR116: Media message support (images, documents, etc.)
- FR117: Delivery status tracking via webhooks

WhatsApp Business API Documentation:
https://developers.facebook.com/docs/whatsapp/cloud-api/
"""

import hmac
import logging
import requests
from typing import Dict, List, Optional, Any
from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)


class WhatsAppBusinessAPI:
    """
    WhatsApp Business Cloud API client wrapper

    Requires configuration in settings.py:
    - WHATSAPP_BUSINESS_ACCOUNT_ID
    - WHATSAPP_PHONE_NUMBER_ID
    - WHATSAPP_ACCESS_TOKEN
    - WHATSAPP_API_VERSION (default: v18.0)
    """

    def __init__(self):
        self.business_account_id = getattr(settings, 'WHATSAPP_BUSINESS_ACCOUNT_ID', '')
        self.phone_number_id = getattr(settings, 'WHATSAPP_PHONE_NUMBER_ID', '')
        self.access_token = getattr(settings, 'WHATSAPP_ACCESS_TOKEN', '')
        self.api_version = getattr(settings, 'WHATSAPP_API_VERSION', 'v18.0')
        self.base_url = f'https://graph.facebook.com/{self.api_version}'

        # Webhook verification token
        self.webhook_verify_token = getattr(settings, 'WHATSAPP_WEBHOOK_VERIFY_TOKEN', '')

        self.enabled = bool(
            self.business_account_id and
            self.phone_number_id and
            self.access_token
        )

    def is_available(self) -> bool:
        """Check if WhatsApp API is properly configured"""
        return self.enabled

    def _make_request(
        self,
        method: str,
        endpoint: str,
        data: Optional[Dict] = None
    ) -> Dict:
        """
        Make API request to WhatsApp Business API

        Args:
            method: HTTP method (GET, POST, etc.)
            endpoint: API endpoint path
            data: Request payload

        Returns:
            Response data dictionary
        """
        from tenants.demo import in_demo_context, DEMO_MESSAGE
        if in_demo_context():   # demo school: no real WhatsApp call
            return {'success': False, 'demo': True, 'error': DEMO_MESSAGE}

        url = f"{self.base_url}/{endpoint}"
        headers = {
            'Authorization': f'Bearer {self.access_token}',
            'Content-Type': 'application/json'
        }

        try:
            if method.upper() == 'GET':
                response = requests.get(url, headers=headers, params=data, timeout=30)
            elif method.upper() == 'POST':
                response = requests.post(url, headers=headers, json=data, timeout=30)
            elif method.upper() == 'DELETE':
                response = requests.delete(url, headers=headers, timeout=30)
            else:
                raise ValueError(f"Unsupported HTTP method: {method}")

            response.raise_for_status()
            return response.json()

        except requests.exceptions.RequestException as e:
            logger.error(f"WhatsApp API request failed: {e}")
            if hasattr(e, 'response') and e.response is not None:
                try:
                    error_data = e.response.json()
                    logger.error(f"WhatsApp API error response: {error_data}")
                    return {
                        'success': False,
                        'error': error_data.get('error', {}).get('message', str(e)),
                        'error_code': error_data.get('error', {}).get('code'),
                        'error_data': error_data
                    }
                except ValueError:  # response body was not JSON
                    logger.warning("WhatsApp API error response was not valid JSON")
            return {
                'success': False,
                'error': str(e)
            }

    def send_template_message(
        self,
        to: str,
        template_name: str,
        language_code: str = 'en',
        parameters: Optional[List[Dict]] = None,
        media_header: Optional[Dict] = None
    ) -> Dict:
        """
        Send a WhatsApp template message

        Template messages must be pre-approved by Meta.

        Args:
            to: Recipient phone number (with country code, no + sign)
            template_name: Name of the approved template
            language_code: Template language (default: 'en')
            parameters: List of parameter dictionaries for template variables
                        Example: [{"type": "text", "text": "John Doe"}]
            media_header: Optional media header for template
                         Example: {"type": "image", "image": {"link": "https://..."}}

        Returns:
            Response dictionary with message_id or error
        """
        if not self.is_available():
            logger.warning("WhatsApp API not configured")
            return {
                'success': False,
                'error': 'WhatsApp API not configured',
                'message_id': None
            }

        # Build components list
        components = []

        # Add header component if media provided
        if media_header:
            components.append({
                "type": "header",
                "parameters": [media_header]
            })

        # Add body component with parameters
        if parameters:
            components.append({
                "type": "body",
                "parameters": parameters
            })

        # Build message payload
        message_data = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to,
            "type": "template",
            "template": {
                "name": template_name,
                "language": {
                    "code": language_code
                }
            }
        }

        if components:
            message_data["template"]["components"] = components

        # Send request
        response = self._make_request(
            'POST',
            f'{self.phone_number_id}/messages',
            message_data
        )

        # Check if successful
        if 'messages' in response:
            message_id = response['messages'][0]['id']
            logger.info(f"WhatsApp template message sent: {message_id} to {to}")
            return {
                'success': True,
                'message_id': message_id,
                'error': None,
                'response': response
            }

        return {
            'success': False,
            'message_id': None,
            'error': response.get('error', 'Failed to send message'),
            'response': response
        }

    def send_text_message(
        self,
        to: str,
        message: str,
        preview_url: bool = False
    ) -> Dict:
        """
        Send a simple text message (session message only)

        Note: Can only send text messages within 24 hours of user-initiated conversation.
        For proactive notifications, use template messages instead.

        Args:
            to: Recipient phone number (with country code)
            message: Message text
            preview_url: Whether to show URL preview

        Returns:
            Response dictionary with message_id or error
        """
        if not self.is_available():
            return {
                'success': False,
                'error': 'WhatsApp API not configured',
                'message_id': None
            }

        message_data = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to,
            "type": "text",
            "text": {
                "preview_url": preview_url,
                "body": message
            }
        }

        response = self._make_request(
            'POST',
            f'{self.phone_number_id}/messages',
            message_data
        )

        if 'messages' in response:
            message_id = response['messages'][0]['id']
            logger.info(f"WhatsApp text message sent: {message_id} to {to}")
            return {
                'success': True,
                'message_id': message_id,
                'error': None,
                'response': response
            }

        return {
            'success': False,
            'message_id': None,
            'error': response.get('error', 'Failed to send message'),
            'response': response
        }

    def send_media_message(
        self,
        to: str,
        media_type: str,
        media_url: str = None,
        media_id: str = None,
        caption: str = None,
        filename: str = None
    ) -> Dict:
        """
        Send a media message (image, video, document, audio)

        Args:
            to: Recipient phone number
            media_type: Type of media (image, video, document, audio)
            media_url: URL of the media file (either media_url or media_id required)
            media_id: Media ID from WhatsApp (uploaded via Media API)
            caption: Optional caption for the media
            filename: Optional filename (for documents)

        Returns:
            Response dictionary with message_id or error
        """
        if not self.is_available():
            return {
                'success': False,
                'error': 'WhatsApp API not configured',
                'message_id': None
            }

        if not media_url and not media_id:
            return {
                'success': False,
                'error': 'Either media_url or media_id must be provided',
                'message_id': None
            }

        # Build media object
        media_object = {}
        if media_id:
            media_object['id'] = media_id
        elif media_url:
            media_object['link'] = media_url

        if caption:
            media_object['caption'] = caption

        if filename and media_type == 'document':
            media_object['filename'] = filename

        message_data = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to,
            "type": media_type,
            media_type: media_object
        }

        response = self._make_request(
            'POST',
            f'{self.phone_number_id}/messages',
            message_data
        )

        if 'messages' in response:
            message_id = response['messages'][0]['id']
            logger.info(f"WhatsApp {media_type} message sent: {message_id} to {to}")
            return {
                'success': True,
                'message_id': message_id,
                'error': None,
                'response': response
            }

        return {
            'success': False,
            'message_id': None,
            'error': response.get('error', 'Failed to send media message'),
            'response': response
        }

    def upload_media(
        self,
        file_path: str,
        media_type: str
    ) -> Dict:
        """
        Upload media to WhatsApp for later use

        Args:
            file_path: Path to the media file
            media_type: MIME type of the file

        Returns:
            Response with media_id or error
        """
        if not self.is_available():
            return {
                'success': False,
                'error': 'WhatsApp API not configured',
                'media_id': None
            }

        url = f"{self.base_url}/{self.phone_number_id}/media"
        headers = {
            'Authorization': f'Bearer {self.access_token}'
        }

        try:
            with open(file_path, 'rb') as file:
                files = {
                    'file': (file_path, file, media_type),
                    'messaging_product': (None, 'whatsapp')
                }
                response = requests.post(url, headers=headers, files=files, timeout=60)
                response.raise_for_status()
                data = response.json()

                if 'id' in data:
                    logger.info(f"Media uploaded: {data['id']}")
                    return {
                        'success': True,
                        'media_id': data['id'],
                        'error': None
                    }

                return {
                    'success': False,
                    'error': 'No media ID in response',
                    'media_id': None
                }

        except Exception as e:
            logger.error(f"Failed to upload media: {e}")
            return {
                'success': False,
                'error': str(e),
                'media_id': None
            }

    def get_media_url(self, media_id: str) -> Dict:
        """
        Get the download URL for a media ID

        Args:
            media_id: WhatsApp media ID

        Returns:
            Response with media URL or error
        """
        response = self._make_request('GET', media_id)

        if 'url' in response:
            return {
                'success': True,
                'url': response['url'],
                'mime_type': response.get('mime_type'),
                'sha256': response.get('sha256'),
                'file_size': response.get('file_size')
            }

        return {
            'success': False,
            'error': response.get('error', 'Failed to get media URL')
        }

    def mark_message_as_read(self, message_id: str) -> Dict:
        """
        Mark an incoming message as read

        Args:
            message_id: WhatsApp message ID

        Returns:
            Success status
        """
        message_data = {
            "messaging_product": "whatsapp",
            "status": "read",
            "message_id": message_id
        }

        response = self._make_request(
            'POST',
            f'{self.phone_number_id}/messages',
            message_data
        )

        return {
            'success': response.get('success', False),
            'error': response.get('error')
        }

    def verify_webhook(
        self,
        mode: str,
        token: str,
        challenge: str
    ) -> Optional[str]:
        """
        Verify webhook subscription request from WhatsApp

        Args:
            mode: Verification mode
            token: Verification token
            challenge: Challenge string to return

        Returns:
            Challenge string if valid, None otherwise
        """
        # Fail closed: an unset verify token must never match an empty/missing one.
        verify_token = getattr(settings, 'WHATSAPP_WEBHOOK_VERIFY_TOKEN', '')
        if (
            mode == 'subscribe'
            and verify_token
            and token
            and hmac.compare_digest(str(token), str(verify_token))
        ):
            logger.info("WhatsApp webhook verified successfully")
            return challenge

        logger.warning("WhatsApp webhook verification failed: mode=%s", mode)
        return None

    def parse_webhook_notification(self, payload: Dict) -> List[Dict]:
        """
        Parse incoming webhook notification from WhatsApp

        Extracts message status updates and incoming messages.

        Args:
            payload: Webhook payload from WhatsApp

        Returns:
            List of parsed notification events
        """
        events = []

        try:
            if 'entry' not in payload:
                return events

            for entry in payload.get('entry', []):
                for change in entry.get('changes', []):
                    value = change.get('value', {})

                    # Parse status updates
                    for status in value.get('statuses', []):
                        events.append({
                            'type': 'status',
                            'message_id': status.get('id'),
                            'status': status.get('status'),
                            'timestamp': status.get('timestamp'),
                            'recipient_id': status.get('recipient_id'),
                            'conversation': status.get('conversation'),
                            'pricing': status.get('pricing'),
                            'errors': status.get('errors', [])
                        })

                    # Parse incoming messages
                    for message in value.get('messages', []):
                        events.append({
                            'type': 'message',
                            'message_id': message.get('id'),
                            'from': message.get('from'),
                            'timestamp': message.get('timestamp'),
                            'message_type': message.get('type'),
                            'text': message.get('text', {}).get('body'),
                            'image': message.get('image'),
                            'video': message.get('video'),
                            'document': message.get('document'),
                            'audio': message.get('audio'),
                            'location': message.get('location'),
                            'contacts': message.get('contacts'),
                            'context': message.get('context')
                        })

        except Exception as e:
            logger.error(f"Failed to parse webhook notification: {e}")

        return events

    def send_bulk_template_messages(
        self,
        recipients: List[Dict],
        template_name: str,
        language_code: str = 'en'
    ) -> Dict:
        """
        Send template messages to multiple recipients

        Args:
            recipients: List of dicts with 'phone' and optional 'parameters'
            template_name: Template name
            language_code: Language code

        Returns:
            Summary of sent messages
        """
        results = []
        success_count = 0
        failed_count = 0

        for recipient in recipients:
            phone = recipient.get('phone')
            parameters = recipient.get('parameters', [])

            result = self.send_template_message(
                to=phone,
                template_name=template_name,
                language_code=language_code,
                parameters=parameters
            )

            results.append({
                'phone': phone,
                'success': result.get('success', False),
                'message_id': result.get('message_id'),
                'error': result.get('error')
            })

            if result.get('success'):
                success_count += 1
            else:
                failed_count += 1

        return {
            'total': len(recipients),
            'success_count': success_count,
            'failed_count': failed_count,
            'results': results
        }


# Singleton instance
whatsapp_service = WhatsAppBusinessAPI()
