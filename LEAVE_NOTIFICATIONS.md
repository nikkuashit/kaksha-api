# Leave Workflow Push Notifications

This document describes the mobile push notification implementation for the leave workflow system.

## Overview

The system sends push notifications via Firebase Cloud Messaging (FCM) for all critical leave workflow events, ensuring staff and managers stay informed about leave requests and approvals.

## Notification Events

### 1. Leave Request Submitted
**Trigger:** When staff submits a leave request
**Recipients:** Current approver (manager)
**Priority:** High
**Data Payload:**
```json
{
  "type": "leave_pending_approval",
  "screen": "/leave/approvals",
  "leave_request_id": "uuid",
  "employee_name": "John Doe",
  "leave_type": "Casual Leave",
  "start_date": "January 15, 2026",
  "end_date": "January 17, 2026",
  "total_days": "3"
}
```

### 2. Leave Request Approved
**Trigger:** When manager approves leave
**Recipients:** Employee who requested
**Priority:** High
**Data Payload:**
```json
{
  "type": "leave_approved",
  "screen": "/leave",
  "leave_request_id": "uuid",
  "leave_type": "Casual Leave",
  "start_date": "January 15, 2026",
  "end_date": "January 17, 2026",
  "approver": "Manager Name",
  "is_final": "true"
}
```

### 3. Leave Request Rejected
**Trigger:** When manager rejects leave
**Recipients:** Employee who requested
**Priority:** High
**Data Payload:**
```json
{
  "type": "leave_rejected",
  "screen": "/leave",
  "leave_request_id": "uuid",
  "leave_type": "Casual Leave",
  "start_date": "January 15, 2026",
  "end_date": "January 17, 2026",
  "approver": "Manager Name",
  "reason": "Insufficient staffing on those dates"
}
```

### 4. Leave Request Cancelled
**Trigger:** When employee cancels their pending request
**Recipients:** Current approver
**Priority:** Normal
**Data Payload:**
```json
{
  "type": "leave_cancelled",
  "screen": "/leave/approvals",
  "leave_request_id": "uuid",
  "employee_name": "John Doe",
  "leave_type": "Casual Leave",
  "start_date": "January 15, 2026",
  "end_date": "January 17, 2026"
}
```

## Backend Implementation

### Signal Handlers
Location: `/hr/signals.py`

**Functions:**
- `send_leave_request_notification()` - Handles submitted/cancelled events
- `send_leave_approval_notification()` - Handles approved/rejected events

### Utility Module
Location: `/notifications/leave_notifications.py`

**Functions:**
- `send_leave_submitted_notification()` - Push for new leave requests
- `send_leave_approved_notification()` - Push for approvals
- `send_leave_rejected_notification()` - Push for rejections
- `send_leave_cancelled_notification()` - Push for cancellations

### Model Methods
Location: `/hr/models.py`

**LeaveRequest methods:**
- `submit()` - Triggers submitted notification

**LeaveApproval methods:**
- `approve()` - Triggers approved notification
- `reject()` - Triggers rejected notification

### Views
Location: `/hr/views.py`

**LeaveRequestViewSet actions:**
- `cancel` action - Triggers cancelled notification

## Notification Templates

### Leave Submitted
```
Title: New Leave Request
Body: {employee_name} has requested {total_days} days {leave_type} from {start_date} to {end_date}
```

### Leave Approved (Final)
```
Title: Leave Approved
Body: Your {leave_type} leave from {start_date} to {end_date} has been approved
```

### Leave Approved (Partial)
```
Title: Leave Partially Approved
Body: Your {leave_type} leave has been approved by {approver_name}. Awaiting further approval.
```

### Leave Rejected
```
Title: Leave Rejected
Body: Your {leave_type} leave request has been rejected by {approver_name}. Reason: {reason}
```

### Leave Cancelled
```
Title: Leave Request Cancelled
Body: {employee_name} has cancelled their {leave_type} leave request ({start_date} to {end_date})
```

## Deep Linking

Push notifications include a `screen` field for deep linking:

- `/leave` - Navigate to user's leave dashboard
- `/leave/approvals` - Navigate to pending approvals for managers

Mobile app should parse the notification data and navigate accordingly.

## Device Token Management

### Registration
Mobile app registers FCM tokens via:
```
POST /api/notifications/device-tokens/
{
  "token": "fcm_token_string",
  "platform": "android",
  "device_id": "unique_device_id",
  "device_name": "Samsung Galaxy S21",
  "app_version": "1.0.0"
}
```

### Token Lifecycle
- Tokens are marked inactive after 3 consecutive delivery failures
- Successful sends update `last_used_at` and reset failure count
- Failed sends increment `failure_count` and log error

## Mobile App Integration

### 1. FCM Setup
Mobile app must:
- Initialize Firebase messaging
- Request notification permissions
- Get FCM token on app start
- Register token with backend
- Handle token refresh

### 2. Notification Handling
Parse incoming notifications and extract data:

```typescript
// Example: Expo React Native
import * as Notifications from 'expo-notifications';

Notifications.addNotificationResponseReceivedListener(response => {
  const data = response.notification.request.content.data;

  if (data.type?.startsWith('leave_')) {
    const screen = data.screen || '/leave';
    const leaveRequestId = data.leave_request_id;

    // Navigate to appropriate screen
    router.push({
      pathname: screen,
      params: { id: leaveRequestId }
    });
  }
});
```

### 3. Badge Management
Update badge count based on:
- Pending approvals (for managers)
- Unread leave notifications (for staff)

## Testing

### Manual Testing

1. **Submit Leave Request:**
   ```bash
   # As staff user, submit leave
   POST /api/hr/leave-requests/{id}/submit/

   # Verify manager receives push notification
   # Check notification data payload
   ```

2. **Approve Leave:**
   ```bash
   # As manager, approve leave
   POST /api/hr/leave-approvals/{id}/approve/

   # Verify employee receives push notification
   # Check if is_final flag is correct
   ```

3. **Reject Leave:**
   ```bash
   # As manager, reject with reason
   POST /api/hr/leave-approvals/{id}/reject/
   Body: { "comments": "Insufficient staffing" }

   # Verify employee receives push with reason
   ```

4. **Cancel Leave:**
   ```bash
   # As staff, cancel pending request
   POST /api/hr/leave-requests/{id}/cancel/

   # Verify manager receives cancellation push
   ```

### Debugging

Check Django logs for FCM send results:
```bash
tail -f logs/django.log | grep "leave notification"
```

View notification delivery status:
```sql
SELECT * FROM notifications_notification
WHERE event_type LIKE 'leave_%'
ORDER BY created_at DESC
LIMIT 10;
```

Check device token health:
```sql
SELECT user_id, platform, is_active, failure_count, last_error
FROM notifications_devicetoken
WHERE is_active = false;
```

## Error Handling

### Common Issues

1. **FCM Not Available**
   - Check `FIREBASE_SERVICE_ACCOUNT_KEY_PATH` in settings
   - Verify firebase-admin package installed
   - Check service account JSON file exists

2. **No Device Tokens**
   - User hasn't registered device
   - Tokens marked inactive due to failures
   - User disabled push notifications

3. **Send Failures**
   - Invalid/expired FCM token
   - Network issues
   - FCM quota exceeded

### Graceful Degradation

The system gracefully handles FCM unavailability:
- In-app notifications always created
- Push notification failures logged but don't block workflow
- Automatic token cleanup after repeated failures

## Performance Considerations

- Push notifications sent asynchronously (doesn't block API response)
- Batch sends for multiple device tokens (up to 500 per request)
- Token status updated based on delivery results
- Failed tokens automatically deactivated

## Security

- Device tokens stored encrypted in database
- Only active tokens used for sending
- User can only register their own tokens
- Notification data limited to necessary info (no sensitive details)

## Future Enhancements

- [ ] Email fallback for push notification failures
- [ ] Scheduled digest notifications for managers
- [ ] Rich notifications with action buttons (Approve/Reject from notification)
- [ ] Notification sound customization per event type
- [ ] Do Not Disturb scheduling
- [ ] Web push notifications support
