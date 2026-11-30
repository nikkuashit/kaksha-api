# WhatsApp Business API Integration Guide

Complete implementation of WhatsApp Business API integration for school notifications (FR114-FR117).

## Table of Contents

1. [Overview](#overview)
2. [Features Implemented](#features-implemented)
3. [Backend Architecture](#backend-architecture)
4. [Frontend Components](#frontend-components)
5. [Setup Instructions](#setup-instructions)
6. [API Endpoints](#api-endpoints)
7. [Usage Examples](#usage-examples)
8. [Integration Points](#integration-points)
9. [Testing](#testing)
10. [Troubleshooting](#troubleshooting)

---

## Overview

This integration enables sending WhatsApp notifications via the WhatsApp Business Cloud API (Graph API). It supports:

- **Template messages** for standardized notifications (pre-approved by Meta)
- **Media messages** (images, videos, documents, audio)
- **Delivery status tracking** via webhooks
- **Bulk messaging** for announcements
- **Message logging** and analytics

## Features Implemented

### FR114: Send WhatsApp Notifications
- Send notifications for critical school events
- Template-based messaging system
- Manual and automated sending

### FR115: Template Message Support
- Manage WhatsApp message templates
- Variable substitution for dynamic content
- Template approval workflow (via Meta)

### FR116: Media Message Support
- Send images (max 5MB)
- Send videos (max 16MB)
- Send documents (max 100MB)
- Send audio files (max 16MB)

### FR117: Delivery Status Tracking
- Real-time delivery status updates via webhooks
- Message status: pending → sent → delivered → read
- Error tracking and retry logic
- Comprehensive message logs

---

## Backend Architecture

### File Structure

```
kaksha-api/
└── notifications/
    ├── whatsapp.py              # WhatsApp Business API client
    ├── whatsapp_views.py        # API views and endpoints
    ├── whatsapp_serializers.py  # DRF serializers
    ├── models.py                # WhatsAppTemplate, WhatsAppMessage models
    ├── urls.py                  # URL routing (updated)
    └── admin.py                 # Django admin config (needs update)
```

### Models

#### 1. WhatsAppTemplate

Stores WhatsApp message templates (must be approved by Meta).

**Fields:**
- `name` - Template name (unique, lowercase, underscores only)
- `template_id` - WhatsApp template ID from Meta
- `category` - marketing | utility | authentication
- `language_code` - e.g., 'en', 'hi', 'es'
- `header`, `body`, `footer` - Template content
- `variables` - List of variable names
- `buttons` - Button configurations (JSON)
- `status` - pending | approved | rejected
- `is_active` - Active status

**Example:**
```json
{
  "name": "fee_reminder",
  "category": "utility",
  "language_code": "en",
  "body": "Dear {{1}}, your fee payment of {{2}} is due on {{3}}. Please pay on time to avoid late fees.",
  "variables": ["student_name", "amount", "due_date"],
  "status": "approved"
}
```

#### 2. WhatsAppMessage

Logs all sent messages with delivery status.

**Fields:**
- `recipient_phone` - Phone with country code
- `recipient_name` - Name for reference
- `message_type` - template | text | image | video | document | audio
- `template` - FK to WhatsAppTemplate
- `status` - pending | sent | delivered | read | failed
- `whatsapp_message_id` - Message ID from WhatsApp
- `sent_at`, `delivered_at`, `read_at`, `failed_at` - Timestamps
- `error_message`, `error_code` - Error details
- `api_response` - Full API response (JSON)
- `event_type` - Event that triggered message

### API Client (`whatsapp.py`)

The `WhatsAppBusinessAPI` class wraps the WhatsApp Cloud API:

**Key Methods:**
- `send_template_message()` - Send pre-approved template
- `send_text_message()` - Send text (session messages only)
- `send_media_message()` - Send image/video/document/audio
- `upload_media()` - Upload media to WhatsApp
- `verify_webhook()` - Verify webhook subscription
- `parse_webhook_notification()` - Parse delivery status updates

### Views (`whatsapp_views.py`)

**ViewSets:**
- `WhatsAppTemplateViewSet` - CRUD for templates
- `WhatsAppMessageViewSet` - Read-only message logs
- `WhatsAppSendViewSet` - Send messages (template, media, bulk)
- `WhatsAppWebhookView` - Webhook handler (GET/POST)

---

## Frontend Components

### File Structure

```
kaksha-web/
└── src/
    ├── services/api/
    │   └── whatsappApi.ts           # API service
    └── components/admin/whatsapp/
        ├── WhatsAppTemplateList.tsx  # Template management
        ├── SendWhatsAppModal.tsx     # Send message modal
        ├── WhatsAppMessageLog.tsx    # Message history
        └── index.ts                  # Exports
```

### Components

#### 1. WhatsAppTemplateList
- List all templates with filters
- View template details
- Edit/delete templates
- Create new templates

#### 2. SendWhatsAppModal
- Send template messages with variable substitution
- Send media messages
- Phone number validation
- Template preview

#### 3. WhatsAppMessageLog
- View all sent messages
- Filter by status, type, date
- Real-time delivery status
- Statistics dashboard

---

## Setup Instructions

### 1. WhatsApp Business Setup

1. **Create Meta Business Account**
   - Go to https://business.facebook.com
   - Create a business account

2. **Set Up WhatsApp Business API**
   - Go to Meta Developer Console: https://developers.facebook.com
   - Create an app → Business → WhatsApp
   - Add WhatsApp product to your app

3. **Get Credentials**
   - Business Account ID
   - Phone Number ID
   - Access Token (temporary or permanent)

4. **Create Templates**
   - Go to WhatsApp Manager → Message Templates
   - Create and submit templates for approval
   - Approval takes 1-3 business days

### 2. Backend Configuration

Add to `/Users/ashitrai/Development/study/personal/school-website/kaksha-api/.env`:

```bash
# WhatsApp Business API Configuration
WHATSAPP_BUSINESS_ACCOUNT_ID=your_business_account_id
WHATSAPP_PHONE_NUMBER_ID=your_phone_number_id
WHATSAPP_ACCESS_TOKEN=your_access_token
WHATSAPP_API_VERSION=v18.0
WHATSAPP_WEBHOOK_VERIFY_TOKEN=your_random_secret_token
```

**Security Notes:**
- Never commit `.env` to git
- Use permanent access tokens in production
- Keep webhook verify token secret

### 3. Database Migration

```bash
cd /Users/ashitrai/Development/study/personal/school-website/kaksha-api

# Create migrations
pipenv run python manage.py makemigrations

# Apply migrations
pipenv run python manage.py migrate

# Optional: Create superuser to access admin
pipenv run python manage.py createsuperuser
```

### 4. Register Models in Django Admin

Edit `/notifications/admin.py`:

```python
from django.contrib import admin
from .models import WhatsAppTemplate, WhatsAppMessage

@admin.register(WhatsAppTemplate)
class WhatsAppTemplateAdmin(admin.ModelAdmin):
    list_display = ['name', 'category', 'language_code', 'status', 'is_active', 'message_count']
    list_filter = ['category', 'status', 'is_active']
    search_fields = ['name', 'body', 'description']

@admin.register(WhatsAppMessage)
class WhatsAppMessageAdmin(admin.ModelAdmin):
    list_display = ['recipient_phone', 'message_type', 'status', 'sent_at', 'event_type']
    list_filter = ['status', 'message_type', 'event_type']
    search_fields = ['recipient_phone', 'recipient_name', 'whatsapp_message_id']
    readonly_fields = ['whatsapp_message_id', 'api_response']
```

### 5. Configure Webhook

1. **Expose Local Server (Development)**
   ```bash
   # Using ngrok
   ngrok http 8000

   # Note the HTTPS URL: https://abc123.ngrok.io
   ```

2. **Configure Webhook in Meta**
   - Go to App Dashboard → WhatsApp → Configuration
   - Callback URL: `https://your-domain.com/api/notifications/whatsapp/webhook/`
   - Verify Token: (same as `WHATSAPP_WEBHOOK_VERIFY_TOKEN`)
   - Subscribe to: messages, message_status

3. **Production Setup**
   - Use actual domain (HTTPS required)
   - Configure reverse proxy (nginx/Apache)
   - Example: `https://school.example.com/api/notifications/whatsapp/webhook/`

### 6. Frontend Integration

The components are ready to use. Add routes to your admin panel:

```typescript
// In your admin routing file
import { WhatsAppTemplateList, SendWhatsAppModal, WhatsAppMessageLog } from '@/components/admin/whatsapp';

// Add routes
{
  path: '/admin/communications/whatsapp/templates',
  component: WhatsAppTemplateList,
},
{
  path: '/admin/communications/whatsapp/messages',
  component: WhatsAppMessageLog,
}
```

---

## API Endpoints

Base URL: `/api/notifications/whatsapp`

### Templates

```
GET    /templates/               # List all templates
GET    /templates/approved/      # List approved templates only
GET    /templates/{id}/          # Get template details
POST   /templates/               # Create template
PUT    /templates/{id}/          # Update template
PATCH  /templates/{id}/          # Partial update
DELETE /templates/{id}/          # Delete template
```

### Messages

```
GET    /messages/                # List all messages
GET    /messages/{id}/           # Get message details
GET    /messages/stats/          # Get statistics
```

### Send Messages

```
POST   /send/template/           # Send template message
POST   /send/media/              # Send media message
POST   /send/bulk/               # Send bulk messages
```

### Webhook

```
GET    /webhook/                 # Webhook verification
POST   /webhook/                 # Receive status updates
```

---

## Usage Examples

### 1. Send Template Message (API)

```python
# Using whatsapp_views helper function
from notifications.whatsapp_views import send_fee_reminder_whatsapp

# Send fee reminder
success = send_fee_reminder_whatsapp(
    student=student_obj,
    parent_phone='919876543210',
    amount='5000',
    due_date=datetime.date(2025, 12, 31)
)
```

```bash
# Using curl
curl -X POST http://localhost:8000/api/notifications/whatsapp/send/template/ \
  -H "Authorization: Bearer YOUR_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "template_id": "uuid-here",
    "recipient_phone": "919876543210",
    "recipient_name": "John Doe",
    "parameters": ["Student Name", "5000", "2025-12-31"]
  }'
```

### 2. Send Media Message

```bash
curl -X POST http://localhost:8000/api/notifications/whatsapp/send/media/ \
  -H "Authorization: Bearer YOUR_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "recipient_phone": "919876543210",
    "media_type": "image",
    "media_url": "https://example.com/report-card.jpg",
    "caption": "Your report card for Q1 2025"
  }'
```

### 3. Send Bulk Messages

```bash
curl -X POST http://localhost:8000/api/notifications/whatsapp/send/bulk/ \
  -H "Authorization: Bearer YOUR_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "template_id": "uuid-here",
    "recipients": [
      {
        "phone": "919876543210",
        "name": "Parent 1",
        "parameters": ["Student 1", "5000", "2025-12-31"]
      },
      {
        "phone": "919876543211",
        "name": "Parent 2",
        "parameters": ["Student 2", "3000", "2025-12-31"]
      }
    ],
    "event_type": "fee_reminder"
  }'
```

---

## Integration Points

### Fee Reminders

In `fees/views.py` or signals:

```python
from notifications.whatsapp_views import send_fee_reminder_whatsapp

def send_fee_reminders():
    overdue_fees = FeePayment.objects.filter(
        status='pending',
        due_date__lte=timezone.now().date()
    )

    for fee in overdue_fees:
        # Send WhatsApp reminder
        send_fee_reminder_whatsapp(
            student=fee.student,
            parent_phone=fee.student.parent_phone,
            amount=str(fee.amount),
            due_date=fee.due_date
        )
```

### Attendance Alerts

In `academics/signals.py`:

```python
from notifications.whatsapp_views import send_attendance_alert_whatsapp
from django.db.models.signals import post_save

@receiver(post_save, sender=Attendance)
def send_absence_alert(sender, instance, created, **kwargs):
    if created and instance.status == 'absent':
        # Send WhatsApp alert
        send_attendance_alert_whatsapp(
            student=instance.student,
            parent_phone=instance.student.parent_phone,
            date=instance.date
        )
```

### Exam Results

```python
def notify_exam_results(student, exam):
    template = WhatsAppTemplate.objects.get(
        name='exam_result_published',
        status='approved'
    )

    message = WhatsAppMessage.objects.create(
        recipient_phone=student.parent_phone,
        message_type='template',
        template=template,
        status='pending',
        event_type='exam_result'
    )

    result = whatsapp_service.send_template_message(
        to=student.parent_phone,
        template_name=template.name,
        parameters=[
            {"type": "text", "text": student.get_full_name()},
            {"type": "text", "text": exam.name}
        ]
    )

    if result['success']:
        message.mark_as_sent(result['message_id'])
```

---

## Testing

### 1. Test WhatsApp API Connection

```python
# In Django shell
pipenv run python manage.py shell

from notifications.whatsapp import whatsapp_service

# Check if configured
print(whatsapp_service.is_available())  # Should be True

# Test send (replace with test phone number)
result = whatsapp_service.send_text_message(
    to='YOUR_TEST_PHONE',
    message='Test message from school system'
)
print(result)
```

### 2. Test Template Message

```python
# Create a test template first in Django admin or WhatsApp Manager

result = whatsapp_service.send_template_message(
    to='YOUR_TEST_PHONE',
    template_name='hello_world',  # Default Meta test template
    language_code='en'
)
print(result)
```

### 3. Test Webhook Locally

```bash
# Start ngrok
ngrok http 8000

# Configure webhook URL in Meta console
# Webhook URL: https://abc123.ngrok.io/api/notifications/whatsapp/webhook/

# Test verification
curl "https://abc123.ngrok.io/api/notifications/whatsapp/webhook/?hub.mode=subscribe&hub.verify_token=YOUR_TOKEN&hub.challenge=test123"
```

---

## Troubleshooting

### 1. "WhatsApp API not configured" Error

**Cause:** Missing environment variables

**Solution:**
- Check `.env` file has all required variables
- Restart Django server after updating `.env`
- Verify: `whatsapp_service.is_available()` returns `True`

### 2. Template Message Fails

**Possible Causes:**
- Template not approved by Meta
- Template name mismatch
- Wrong parameter count
- Invalid phone number format

**Solution:**
```python
# Check template status
template = WhatsAppTemplate.objects.get(name='your_template')
print(template.status)  # Should be 'approved'

# Check parameter count
print(len(template.variables))  # Should match parameters sent
```

### 3. Webhook Not Receiving Updates

**Possible Causes:**
- Webhook URL not reachable (HTTPS required)
- Wrong verify token
- Not subscribed to correct events

**Solution:**
- Test webhook URL in browser (should show 403 for POST)
- Check Meta webhook logs in App Dashboard
- Resubscribe to webhook events in Meta console

### 4. Phone Number Format Issues

**Correct Format:** Country code + number (no + or spaces)
- ✅ Correct: `919876543210` (India)
- ✅ Correct: `14155552671` (USA)
- ❌ Wrong: `+91 9876543210`
- ❌ Wrong: `9876543210` (missing country code)

### 5. Media Upload Failures

**Size Limits:**
- Image: 5MB
- Video: 16MB
- Document: 100MB
- Audio: 16MB

**Supported Formats:**
- Image: JPG, PNG
- Video: MP4, 3GPP
- Document: PDF, DOC, DOCX, XLS, XLSX, PPT, PPTX
- Audio: MP3, AAC, AMR, OGG

---

## Best Practices

1. **Rate Limiting**
   - WhatsApp has rate limits (varies by tier)
   - Start: 1,000 conversations/day
   - Implement queuing for bulk sends

2. **Template Management**
   - Keep templates generic
   - Submit for approval early
   - Have fallback templates

3. **Error Handling**
   - Log all API responses
   - Implement retry logic for failures
   - Monitor delivery rates

4. **Privacy & Compliance**
   - Get user consent before sending
   - Provide opt-out mechanism
   - Follow WhatsApp Business Policy

5. **Testing**
   - Test with WhatsApp test numbers
   - Use test templates before production
   - Monitor webhook logs

---

## Next Steps

1. **Create Templates** in WhatsApp Manager for:
   - Fee reminders
   - Attendance alerts
   - Exam result notifications
   - General announcements

2. **Set Up Webhook** in production environment

3. **Register Models** in Django admin for easy management

4. **Add Navigation** in frontend admin panel

5. **Integrate** with existing notification systems:
   - Fee payment reminders
   - Attendance tracking
   - Exam results
   - Leave approvals

6. **Monitor & Optimize**:
   - Track delivery rates
   - Optimize templates
   - Gather user feedback

---

## Support & Resources

- **WhatsApp Business API Docs:** https://developers.facebook.com/docs/whatsapp/cloud-api
- **Template Guidelines:** https://developers.facebook.com/docs/whatsapp/message-templates
- **API Reference:** https://developers.facebook.com/docs/graph-api/reference/whatsapp-business-account

For issues or questions, contact the development team.
