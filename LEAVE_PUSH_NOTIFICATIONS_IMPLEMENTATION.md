# Leave Workflow Push Notifications - Implementation Summary

## Overview
Successfully implemented mobile push notifications for the leave workflow system using Firebase Cloud Messaging (FCM). The system sends real-time push notifications for all leave-related events.

## Files Modified/Created

### Backend Files

#### 1. `/hr/signals.py` (Modified)
**Changes:**
- Updated `send_leave_request_notification()` to send push notifications for submitted/cancelled events
- Updated `send_leave_approval_notification()` to send push notifications for approved/rejected events
- Added support for rejection reasons in notifications

**Key Functions:**
- `send_leave_request_notification(leave_request, event_type)` - Handles submitted/cancelled
- `send_leave_approval_notification(leave_request, action, approver, rejection_reason)` - Handles approved/rejected

#### 2. `/hr/models.py` (Modified)
**Changes:**
- `LeaveRequest.submit()` - Triggers notification when leave is submitted
- `LeaveApproval.approve()` - Triggers notification when leave is approved
- `LeaveApproval.reject()` - Triggers notification when leave is rejected (with reason)

#### 3. `/notifications/leave_notifications.py` (New)
**Purpose:** Centralized utility module for leave-specific push notifications

**Functions:**
- `send_leave_submitted_notification()` - Push to approver when leave submitted
- `send_leave_approved_notification()` - Push to employee when leave approved
- `send_leave_rejected_notification()` - Push to employee when leave rejected (with reason)
- `send_leave_cancelled_notification()` - Push to approver when leave cancelled
- `_send_leave_notification_to_user()` - Internal helper for sending to user's devices
- `_update_device_token_status()` - Updates token health based on delivery results

**Features:**
- Automatic device token management
- Batch sending to multiple devices
- Failure tracking and automatic token deactivation
- Rich data payloads for deep linking

### Documentation Files

#### 4. `/LEAVE_NOTIFICATIONS.md` (New)
Complete documentation of the notification system including:
- Notification events and triggers
- Data payload formats
- Backend implementation details
- Notification templates
- Deep linking configuration
- Testing procedures
- Error handling

#### 5. `/MOBILE_APP_INTEGRATION.md` (New)
Step-by-step guide for integrating notifications in React Native mobile app:
- Firebase setup
- Device token registration
- Notification handling hooks
- Screen navigation
- Badge management
- Platform-specific notes
- Example code for leave screens

#### 6. `/test_leave_notifications.py` (New)
Automated test script for testing the notification system:
- FCM availability check
- Device token verification
- Test user creation
- Leave submission test
- Leave approval test
- Leave rejection test
- Leave cancellation test
- Cleanup utilities

## Notification Flow

### 1. Leave Submission
```
Staff submits leave
  → LeaveRequest.submit() called
  → send_leave_request_notification(request, 'submitted')
  → send_leave_submitted_notification() sends FCM push
  → Manager receives notification
  → Manager taps notification → Opens approval screen
```

### 2. Leave Approval
```
Manager approves leave
  → LeaveApproval.approve() called
  → send_leave_approval_notification(request, 'approved', approver)
  → send_leave_approved_notification() sends FCM push
  → Employee receives notification
  → Employee taps notification → Opens leave details
```

### 3. Leave Rejection
```
Manager rejects leave with reason
  → LeaveApproval.reject(comments) called
  → send_leave_approval_notification(request, 'rejected', approver, comments)
  → send_leave_rejected_notification() sends FCM push with reason
  → Employee receives notification
  → Employee taps notification → Opens leave details
```

### 4. Leave Cancellation
```
Staff cancels pending leave
  → LeaveRequestViewSet.cancel() action
  → send_leave_request_notification(request, 'cancelled')
  → send_leave_cancelled_notification() sends FCM push
  → Manager receives notification
  → Manager taps notification → Opens approvals screen
```

## Data Payloads

### Leave Submitted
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

### Leave Approved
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

### Leave Rejected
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

## Testing

### 1. Using Test Script
```bash
cd /Users/ashitrai/Development/study/personal/school-website/kaksha-api
pipenv run python test_leave_notifications.py
```

### 2. Manual Testing via API

**Submit Leave:**
```bash
POST /api/hr/leave-requests/{id}/submit/
```

**Approve Leave:**
```bash
POST /api/hr/leave-approvals/{id}/approve/
Body: { "comments": "Approved" }
```

**Reject Leave:**
```bash
POST /api/hr/leave-approvals/{id}/reject/
Body: { "comments": "Insufficient staffing" }
```

**Cancel Leave:**
```bash
POST /api/hr/leave-requests/{id}/cancel/
```

### 3. Verify Notifications

**Check Django logs:**
```bash
tail -f logs/django.log | grep "leave notification"
```

**Check notification records:**
```sql
SELECT * FROM notifications_notification
WHERE event_type LIKE 'leave_%'
ORDER BY created_at DESC;
```

**Check device token health:**
```sql
SELECT user_id, platform, is_active, failure_count, last_error
FROM notifications_devicetoken;
```

## Features Implemented

✅ Push notifications for leave submission
✅ Push notifications for leave approval (partial and final)
✅ Push notifications for leave rejection (with reason)
✅ Push notifications for leave cancellation
✅ Automatic device token management
✅ Failure tracking and auto-deactivation
✅ Rich data payloads for deep linking
✅ In-app notifications (existing)
✅ Comprehensive error handling
✅ Logging and debugging support

## Deployment Notes

### Prerequisites
1. Firebase project configured
2. Service account key JSON file
3. `FIREBASE_SERVICE_ACCOUNT_KEY_PATH` in settings
4. `firebase-admin` package installed

### Configuration
```python
# settings.py
FIREBASE_SERVICE_ACCOUNT_KEY_PATH = '/path/to/serviceAccountKey.json'
```

### Mobile App Requirements
1. Firebase SDK integrated
2. Device token registration on app start
3. Notification handler implemented
4. Deep linking configured
5. Badge management implemented

## Performance Considerations

- Push notifications sent asynchronously (doesn't block API response)
- Batch sends to multiple devices (up to 500 per request)
- Automatic token cleanup reduces wasted sends
- Failed tokens deactivated after 3 failures
- Logging helps identify issues quickly

## Security

- Device tokens encrypted in database
- Only active tokens used for sending
- User can only register their own tokens
- Notification data contains minimal sensitive info
- Approval/rejection reasons visible to relevant users only

## Future Enhancements

- [ ] Email fallback for push failures
- [ ] Scheduled digest notifications
- [ ] Rich notifications with action buttons (Approve/Reject directly)
- [ ] Notification sound customization
- [ ] Do Not Disturb scheduling
- [ ] Web push notifications
- [ ] Analytics and delivery reports
- [ ] Notification preferences per event type

## Support

For issues or questions:
1. Check Django logs for FCM errors
2. Verify device tokens are active
3. Test FCM availability with test script
4. Review notification records in database
5. Check Firebase Console for quota/errors
