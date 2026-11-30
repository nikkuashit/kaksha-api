# Bus Tracking Push Notifications Implementation (FR104)

## Overview

This document details the implementation of push notifications for bus tracking, enabling parents to receive real-time alerts when the school bus arrives at or departs from their child's stop.

## Features Implemented

### 1. Bus Notification Preferences (Per Student)
- Parents can configure notification settings for each student
- Granular control over notification types (arrival, departure, delay, route changes)
- Channel preferences (push, SMS)
- Advance notice settings (0-30 minutes before arrival)

### 2. Automatic Notifications via Signals
- Django signals trigger notifications when `TripStopLog` is created
- Finds all students assigned to the stop
- Sends notifications to parents respecting their preferences
- Tracks notification delivery status

### 3. Geofence-Based Auto-Detection
- Automatic arrival detection when bus enters 200m radius of stop
- No manual intervention required from driver
- Creates `TripStopLog` automatically
- Triggers notifications through signal system

### 4. Manual Stop Arrival APIs
- Driver can manually mark arrival at stops
- Two endpoint options for flexibility
- Triggers same notification flow as auto-detection

---

## Database Models

### `BusNotificationPreference`
**File:** `/notifications/models.py`

```python
class BusNotificationPreference(models.Model):
    id = UUIDField (primary key)
    user = ForeignKey(User)  # Parent user
    student = ForeignKey(Student, nullable)  # Specific student or None for default

    # Notification toggles
    notify_on_arrival = BooleanField (default: True)
    notify_on_departure = BooleanField (default: False)
    notify_on_delay = BooleanField (default: True)
    notify_on_route_change = BooleanField (default: True)

    # Channel preferences
    notify_via_push = BooleanField (default: True)
    notify_via_sms = BooleanField (default: False)

    # Advanced settings
    advance_notice_minutes = PositiveIntegerField (default: 5, range: 0-30)

    created_at, updated_at

    Meta:
        unique_together = [['user', 'student']]
```

**Unique Constraint:** One preference per user-student combination
**Default Behavior:** If no specific student preference exists, uses default (student=None)

---

## Backend Implementation

### 1. FCM Service Functions
**File:** `/notifications/fcm_service.py`

```python
def send_bus_arrival_notification(
    stop_name: str,
    vehicle_number: str,
    parent_tokens: List[str],
    student_name: str = None,
    eta_minutes: int = None,
    trip_id: str = None
) -> Dict
```

**Purpose:** Send push notification when bus arrives at or approaches a stop

**Parameters:**
- `stop_name`: Name of the bus stop (e.g., "Park Street Junction")
- `vehicle_number`: Vehicle registration number (e.g., "CG04AB1234")
- `parent_tokens`: List of FCM device tokens for parent devices
- `student_name`: Optional - Student's name for personalization
- `eta_minutes`: Optional - If provided, sends "approaching" message instead of "arrived"
- `trip_id`: Optional - For tracking purposes

**Notification Format:**
- **Arrival:** "Bus Arrived - {stop_name}" / "Bus {vehicle_number} has arrived at {stop_name}."
- **Approaching:** "Bus Approaching - {stop_name}" / "Bus {vehicle_number} will arrive at {stop_name} in approximately {eta_minutes} minutes."

**Additional Functions:**
```python
send_bus_departure_notification(...)  # When bus leaves stop
send_bus_delay_notification(...)      # When bus is delayed
```

### 2. Django Signals
**File:** `/transport/signals.py`

```python
@receiver(post_save, sender='transport.TripStopLog')
def notify_bus_arrival_at_stop(sender, instance, created, **kwargs):
    """
    Triggered when TripStopLog is created (arrival) or updated (departure)
    """
```

**Flow:**
1. Signal triggered when `TripStopLog` saved
2. Get current academic year
3. Find all `StudentStopAssignment` for this stop and route
4. Filter by trip type (pickup vs drop)
5. For each student:
   - Get parent device tokens (respecting preferences)
   - Send arrival/departure notification
6. Log notification count

**Helper Function:**
```python
def get_parent_device_tokens_for_student(student, notify_type='arrival'):
    """
    Gets FCM tokens for student's parents, respecting notification preferences

    Preference hierarchy:
    1. User-specific student preference
    2. User default preference (student=None)
    3. Default behavior (allow all)
    """
```

### 3. Geofence Checking
**File:** `/transport/views.py`

```python
def check_geofence_and_notify(trip, current_lat, current_lon, geofence_radius_m=200):
    """
    Auto-detects when bus enters stop geofence
    Called after every location update
    """
```

**Flow:**
1. Get all unvisited stops for this trip
2. Check distance to next 2 stops (performance optimization)
3. If within 200m radius:
   - Create `TripStopLog` with arrival time
   - Signal triggers parent notifications automatically
   - Only process closest stop

**Integration:**
```python
@action(detail=True, methods=['post'])
def update_location(self, request, pk=None):
    # ... update trip location ...
    check_geofence_and_notify(trip, latitude, longitude)  # FR104
    return Response(...)
```

---

## API Endpoints

### Bus Notification Preferences

#### List/Get Preferences
```http
GET /api/notifications/bus-preferences/
GET /api/notifications/bus-preferences/{id}/
```

**Query Parameters:**
- `student`: Filter by student ID

**Response:**
```json
{
  "id": "uuid",
  "user": 123,
  "username": "parent1",
  "student": "student-uuid",
  "student_name": "John Doe",
  "notify_on_arrival": true,
  "notify_on_departure": false,
  "notify_on_delay": true,
  "notify_on_route_change": true,
  "notify_via_push": true,
  "notify_via_sms": false,
  "advance_notice_minutes": 5,
  "created_at": "2025-01-15T10:30:00Z",
  "updated_at": "2025-01-15T10:30:00Z"
}
```

#### Get Current User's Preferences
```http
GET /api/notifications/bus-preferences/my_preferences/
```

**Response:** Array of all preferences for current user

#### Set Default Preference
```http
POST /api/notifications/bus-preferences/set_default/
Content-Type: application/json

{
  "notify_on_arrival": true,
  "notify_on_departure": false,
  "notify_via_push": true,
  "advance_notice_minutes": 5
}
```

**Use Case:** Parent with one child or wants same settings for all children

#### Set Preference for Specific Student
```http
POST /api/notifications/bus-preferences/set_for_student/
Content-Type: application/json

{
  "student": "student-uuid",
  "notify_on_arrival": true,
  "notify_on_departure": true,
  "notify_on_delay": false,
  "advance_notice_minutes": 10
}
```

**Use Case:** Parent with multiple children who need different notification settings

**Validation:**
- Verifies student exists
- Ensures parent has access to student
- Creates or updates preference

#### Update/Delete Preference
```http
PUT/PATCH /api/notifications/bus-preferences/{id}/
DELETE /api/notifications/bus-preferences/{id}/
```

### Trip Stop Arrival (Manual)

#### Mark Stop Reached (Detailed)
```http
POST /api/transport/trips/{trip_id}/mark_stop_reached/
Content-Type: application/json

{
  "route_stop_id": "route-stop-uuid",
  "latitude": 22.123456,
  "longitude": 78.654321,
  "passengers_boarded": 5,
  "passengers_alighted": 0
}
```

**Response:**
```json
{
  "status": "stop marked as reached",
  "stop_log": { /* TripStopLog details */ },
  "notifications_triggered": true
}
```

#### Arrive at Stop (Simplified)
```http
POST /api/transport/trips/{trip_id}/arrive-stop/
Content-Type: application/json

{
  "stop_id": "bus-stop-uuid"  // BusStop ID, not RouteStop
}
```

**Use Case:** Simpler API for mobile apps - only needs BusStop ID

**Response:**
```json
{
  "status": "arrival_logged",
  "message": "Bus arrival logged at Park Street Junction",
  "stop_log": { /* TripStopLog details */ },
  "notifications_sent": true
}
```

**Error Cases:**
- Trip not in progress: 400 Bad Request
- Stop not on route: 404 Not Found
- Already arrived: 200 OK with `"status": "already_arrived"`

---

## Notification Flow

### Automatic Flow (Geofence)
```
1. Driver App sends location update
   POST /api/transport/trips/{id}/update_location/

2. BusLocationUpdateViewSet.update_location()
   - Updates trip.current_latitude/longitude
   - Creates BusLocationUpdate record

3. check_geofence_and_notify()
   - Calculates distance to upcoming stops
   - If within 200m, creates TripStopLog

4. post_save signal on TripStopLog
   - Finds students at this stop
   - Gets parent device tokens (with preferences)
   - Sends FCM push notifications

5. Parents receive notification
   "Bus CG04AB1234 has arrived at Park Street Junction. (John Doe)"
```

### Manual Flow (Driver Marks Arrival)
```
1. Driver marks arrival
   POST /api/transport/trips/{id}/arrive-stop/
   Body: { "stop_id": "uuid" }

2. TripViewSet.arrive_at_stop()
   - Finds RouteStop from BusStop ID
   - Creates TripStopLog with arrival_time

3. post_save signal on TripStopLog
   - [Same as automatic flow steps 4-5]

4. Parents receive notification
```

### Preference Resolution
```python
# For each student at the stop:
1. Try to get BusNotificationPreference(user=parent, student=specific_student)
2. If not found, try BusNotificationPreference(user=parent, student=None)
3. If still not found, use default behavior (allow all)

4. Check preference settings:
   - notify_on_arrival == True?
   - notify_via_push == True?

5. If all checks pass, include parent's device tokens in notification batch
```

---

## Django Admin Interface

### Bus Notification Preferences
**URL:** `/admin/notifications/busnotificationpreference/`

**List View Columns:**
- User
- Student
- Notify on Arrival
- Notify on Departure
- Notify on Delay
- Notify via Push
- Advance Notice Minutes

**Filters:**
- Notification toggles (arrival, departure, delay, push, SMS)

**Search:**
- User username/email
- Student name

**Features:**
- Autocomplete for user and student fields
- Collapsible advanced settings section

### Device Tokens
**URL:** `/admin/notifications/devicetoken/`

**Actions:**
- Activate selected tokens
- Deactivate selected tokens
- Reset failure count

**Useful for:**
- Troubleshooting notification delivery issues
- Managing invalid/expired tokens
- Monitoring FCM token status

---

## Testing Guide

### Setup Test Data

```bash
# Enter Django shell
pipenv run python manage.py shell
```

```python
from django.contrib.auth.models import User
from academics.models import Student, AcademicYear
from transport.models import *
from notifications.models import BusNotificationPreference, DeviceToken

# 1. Create test parent user
parent_user = User.objects.create_user(
    username='testparent',
    email='parent@test.com',
    password='testpass123'
)

# 2. Register parent's device (use real FCM token from Firebase console)
device = DeviceToken.objects.create(
    user=parent_user,
    token='YOUR_REAL_FCM_TOKEN_HERE',  # From Firebase Console
    platform='android',
    device_name='Test Android',
    is_active=True
)

# 3. Get or create student
student = Student.objects.first()  # Or create new student

# 4. Link parent to student (adjust based on your UserProfile model)
from accounts.models import UserProfile
profile, _ = UserProfile.objects.get_or_create(user=parent_user, defaults={'role': 'parent'})
profile.linked_students.add(student)

# 5. Create bus notification preference
pref = BusNotificationPreference.objects.create(
    user=parent_user,
    student=student,
    notify_on_arrival=True,
    notify_on_departure=True,
    notify_via_push=True,
    advance_notice_minutes=5
)

# 6. Create transport setup
vehicle = Vehicle.objects.create(
    vehicle_number='TEST01',
    vehicle_type='bus',
    seating_capacity=40
)

bus_stop = BusStop.objects.create(
    name='Test Stop',
    code='TST01',
    latitude=22.123456,
    longitude=78.654321
)

route = Route.objects.create(
    name='Test Route',
    code='TR01',
    vehicle=vehicle,
    route_type='pickup'
)

route_stop = RouteStop.objects.create(
    route=route,
    bus_stop=bus_stop,
    sequence=1,
    pickup_time='08:00:00'
)

# 7. Assign student to stop
current_year = AcademicYear.objects.filter(is_current=True).first()
assignment = StudentStopAssignment.objects.create(
    student=student,
    academic_year=current_year,
    pickup_stop=bus_stop,
    pickup_route=route,
    is_active=True
)

# 8. Create trip
from datetime import date
trip = Trip.objects.create(
    route=route,
    date=date.today(),
    trip_type='pickup',
    vehicle=vehicle,
    status='in_progress',  # Must be in_progress
    current_latitude=22.120000,  # Near the stop
    current_longitude=78.650000
)
```

### Test Scenarios

#### 1. Test Manual Arrival Notification
```bash
# Using httpie or curl
http POST http://localhost:8000/api/transport/trips/{trip_id}/arrive-stop/ \
  stop_id="bus-stop-uuid" \
  "Authorization: Bearer YOUR_JWT_TOKEN"
```

**Expected:**
- Response: `{"status": "arrival_logged", "notifications_sent": true}`
- Check parent's device for push notification
- Check Django logs for notification count

#### 2. Test Geofence Auto-Detection
```bash
# Update bus location to within 200m of stop
http POST http://localhost:8000/api/transport/trips/{trip_id}/update_location/ \
  latitude=22.123456 \
  longitude=78.654321 \
  "Authorization: Bearer YOUR_JWT_TOKEN"
```

**Expected:**
- TripStopLog auto-created
- Notification sent to parent
- Check logs: "Auto-created arrival log for Test Stop (distance: XXm)"

#### 3. Test Notification Preferences
```bash
# Disable arrival notifications
http POST http://localhost:8000/api/notifications/bus-preferences/set_for_student/ \
  student="student-uuid" \
  notify_on_arrival=false \
  "Authorization: Bearer YOUR_JWT_TOKEN"

# Try arrival again - should NOT send notification
http POST http://localhost:8000/api/transport/trips/{trip_id}/arrive-stop/ \
  stop_id="bus-stop-uuid" \
  "Authorization: Bearer YOUR_JWT_TOKEN"
```

**Expected:**
- No notification sent (preference respected)
- Log message: "No students assigned..." or similar

#### 4. Test Multiple Students at Same Stop
```python
# In Django shell - create another student at same stop
student2 = Student.objects.create(...)
assignment2 = StudentStopAssignment.objects.create(
    student=student2,
    pickup_stop=bus_stop,
    pickup_route=route,
    ...
)

# Link to another parent
parent2 = User.objects.create_user(...)
# ... register device, create preference ...
```

**Trigger arrival → Both parents should receive notifications**

### Debugging

#### Enable Detailed Logging
```python
# In settings.py
LOGGING = {
    'version': 1,
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
        },
    },
    'loggers': {
        'transport.signals': {
            'handlers': ['console'],
            'level': 'DEBUG',
        },
        'notifications.fcm_service': {
            'handlers': ['console'],
            'level': 'DEBUG',
        },
    },
}
```

#### Check Notification Delivery
```python
from notifications.models import DeviceToken

# Check if tokens are active
tokens = DeviceToken.objects.filter(user=parent_user)
for token in tokens:
    print(f"Token: {token.token[:20]}... Active: {token.is_active} Failures: {token.failure_count}")

# Check if FCM is configured
from notifications.fcm_service import FCMService
print(f"FCM Available: {FCMService.is_available()}")
```

#### Manual Notification Test
```python
from notifications.fcm_service import send_bus_arrival_notification

tokens = ['device-token-1', 'device-token-2']
result = send_bus_arrival_notification(
    stop_name='Test Stop',
    vehicle_number='TEST01',
    parent_tokens=tokens,
    student_name='John Doe'
)
print(result)
# Expected: {'success_count': 2, 'failure_count': 0, ...}
```

---

## Production Deployment Checklist

### 1. Firebase Setup
- [ ] Create Firebase project
- [ ] Download service account JSON key
- [ ] Set `FIREBASE_SERVICE_ACCOUNT_KEY_PATH` in settings
- [ ] Verify FCM credentials work

### 2. Database Migration
```bash
pipenv run python manage.py makemigrations notifications transport
pipenv run python manage.py migrate
```

### 3. Environment Variables
```bash
# .env.production
FIREBASE_SERVICE_ACCOUNT_KEY_PATH=/path/to/firebase-adminsdk.json
```

### 4. Admin Configuration
- [ ] Create bus notification templates in admin
- [ ] Set up default preferences for existing parents
- [ ] Test with a small group of parents first

### 5. Mobile App Integration
- [ ] Implement FCM token registration on app launch
- [ ] POST to `/api/notifications/devices/register/`
- [ ] Handle notification deep links (action_url)
- [ ] Implement preference management UI

### 6. Monitoring
- [ ] Set up alerts for FCM failures
- [ ] Monitor `DeviceToken` failure counts
- [ ] Track notification delivery rates
- [ ] Review logs for geofence accuracy

---

## Troubleshooting

### Notifications Not Sent

**Check 1: FCM Service Availability**
```python
from notifications.fcm_service import FCMService
print(FCMService.is_available())  # Should be True
```

**Check 2: Device Tokens**
```python
from notifications.models import DeviceToken
# Should have active tokens for parents
DeviceToken.objects.filter(is_active=True).count()
```

**Check 3: Signal Registration**
```python
# In transport/apps.py
def ready(self):
    import transport.signals  # Should be present
```

**Check 4: Student Assignments**
```python
from transport.models import StudentStopAssignment
# Should have active assignments
StudentStopAssignment.objects.filter(
    pickup_stop=bus_stop,
    is_active=True
).count()
```

### Geofence Not Triggering

**Issue:** Location updates not auto-creating TripStopLog

**Solutions:**
1. Check geofence radius (default 200m)
2. Verify stop has GPS coordinates
3. Check trip status is 'in_progress'
4. Verify `check_geofence_and_notify()` is called in `update_location()`

### Multiple Notifications

**Issue:** Parents receiving duplicate notifications

**Cause:** Stop marked multiple times or signal triggered multiple times

**Solution:**
- Check `TripStopLog.arrival_time` - should only be set once
- Use `get_or_create()` in manual arrival endpoints
- Signal checks `created` flag to avoid duplicates on updates

---

## Future Enhancements

1. **ETA Notifications**
   - Calculate ETA when bus is 10-15 minutes away
   - Send "approaching" notification with estimated time

2. **Delay Alerts**
   - Compare actual vs scheduled times
   - Auto-detect delays > 10 minutes
   - Send delay notifications

3. **Route Change Notifications**
   - Notify when route is modified
   - Alert about temporary stop changes

4. **SMS Fallback**
   - Integrate SMS service (Twilio, etc.)
   - Send SMS if push fails or preference set

5. **WhatsApp Notifications**
   - Use WhatsApp Business API
   - Rich media notifications with map links

6. **Notification History**
   - Parent-facing view of all bus notifications
   - Filter by date, student, type

---

## API Reference Summary

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/notifications/bus-preferences/` | GET | List user's bus notification preferences |
| `/api/notifications/bus-preferences/my_preferences/` | GET | Get all preferences for current user |
| `/api/notifications/bus-preferences/set_default/` | POST | Set default preference (no specific student) |
| `/api/notifications/bus-preferences/set_for_student/` | POST | Set preference for specific student |
| `/api/notifications/bus-preferences/{id}/` | PUT/PATCH | Update preference |
| `/api/notifications/bus-preferences/{id}/` | DELETE | Delete preference |
| `/api/transport/trips/{id}/arrive-stop/` | POST | Manually mark bus arrival (simple) |
| `/api/transport/trips/{id}/mark_stop_reached/` | POST | Manually mark bus arrival (detailed) |
| `/api/transport/trips/{id}/update_location/` | POST | Update bus location (triggers geofence) |

---

## Files Modified/Created

### Created
1. `/transport/signals.py` - Signal handlers for bus notifications
2. `/notifications/models.py` - Added `BusNotificationPreference` model
3. `/notifications/fcm_service.py` - Added bus notification functions
4. `/notifications/serializers.py` - Added preference serializers
5. `/notifications/views.py` - Added `BusNotificationPreferenceViewSet`
6. `/BUS_NOTIFICATION_IMPLEMENTATION.md` - This documentation

### Modified
1. `/transport/apps.py` - Added signal registration
2. `/transport/views.py` - Added geofence checking and arrival endpoints
3. `/notifications/urls.py` - Added bus-preferences route
4. `/notifications/admin.py` - Added admin interfaces

---

## Support & Maintenance

### Log Locations
- Signal triggers: `transport.signals` logger
- FCM sends: `notifications.fcm_service` logger
- API requests: Django request logs

### Common Issues
- **No notifications**: Check FCM service availability, device tokens
- **Wrong parents notified**: Verify `StudentStopAssignment` and `linked_students`
- **Duplicate notifications**: Check signal handler logic, use `created` flag

### Performance Considerations
- Geofence checks limited to next 2 stops (configurable)
- Bulk FCM sends (up to 500 tokens per call)
- Database indexes on key fields (user, student, status)

---

**Implementation Date:** January 2025
**FR Reference:** FR104 - Bus Tracking Push Notifications
**Django Version:** 5.2.7
**Python Version:** 3.11+
