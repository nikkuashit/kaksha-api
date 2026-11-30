# Bus Tracking Notifications - Quick Start Guide

This guide will help you get bus tracking push notifications working in under 15 minutes.

## Prerequisites

- Django project running
- Firebase project set up with FCM enabled
- At least one test parent user with device registered

---

## Step 1: Run Migrations (1 minute)

```bash
cd /path/to/kaksha-api
pipenv run python manage.py migrate notifications
```

**Expected output:**
```
Running migrations:
  Applying notifications.0003_whatsapptemplate_busnotificationpreference_and_more... OK
```

---

## Step 2: Verify Signal Registration (1 minute)

Check that transport signals are registered:

```bash
pipenv run python manage.py shell
```

```python
from django.apps import apps
config = apps.get_app_config('transport')
print(config.ready)  # Should be defined

# Verify signal is registered
from django.db.models import signals
from transport.models import TripStopLog
print(signals.post_save._live_receivers(TripStopLog))
# Should show a receiver connected
```

---

## Step 3: Create Test Data (5 minutes)

### Option A: Using Django Shell

```bash
pipenv run python manage.py shell
```

```python
from django.contrib.auth.models import User
from academics.models import Student, AcademicYear
from transport.models import *
from notifications.models import BusNotificationPreference, DeviceToken
from datetime import date, time

# 1. Get or create parent user
parent = User.objects.get(username='testparent')  # Or create new

# 2. Register device token (replace with real FCM token from Firebase Console)
device, created = DeviceToken.objects.get_or_create(
    user=parent,
    defaults={
        'token': 'YOUR_FCM_TOKEN_HERE',  # Get from Firebase Console Testing
        'platform': 'android',
        'device_name': 'Test Device',
        'is_active': True
    }
)

# 3. Get student
student = Student.objects.first()

# 4. Link parent to student
from accounts.models import UserProfile
profile = UserProfile.objects.get(user=parent)
profile.linked_students.add(student)

# 5. Create bus notification preference
pref, created = BusNotificationPreference.objects.get_or_create(
    user=parent,
    student=student,
    defaults={
        'notify_on_arrival': True,
        'notify_via_push': True,
        'advance_notice_minutes': 0
    }
)

# 6. Create transport entities (if not exists)
vehicle = Vehicle.objects.create(
    vehicle_number='TEST001',
    vehicle_type='bus',
    seating_capacity=40,
    is_active=True
)

stop = BusStop.objects.create(
    name='Test Stop - Main Gate',
    code='TST01',
    latitude=22.123456,  # Use real coordinates near you
    longitude=78.654321,
    stop_type='both',
    is_active=True
)

route = Route.objects.create(
    name='Route 1 - North',
    code='R1N',
    route_type='pickup',
    vehicle=vehicle,
    is_active=True
)

route_stop = RouteStop.objects.create(
    route=route,
    bus_stop=stop,
    sequence=1,
    pickup_time=time(8, 0)
)

# 7. Assign student to stop
year = AcademicYear.objects.filter(is_current=True).first()
assignment, created = StudentStopAssignment.objects.get_or_create(
    student=student,
    academic_year=year,
    defaults={
        'pickup_stop': stop,
        'pickup_route': route,
        'is_active': True
    }
)

# 8. Create active trip
trip = Trip.objects.create(
    route=route,
    date=date.today(),
    trip_type='pickup',
    vehicle=vehicle,
    status='in_progress',  # Important!
    current_latitude=22.120000,  # Start nearby
    current_longitude=78.650000
)

print(f"✓ Setup complete!")
print(f"  Parent: {parent.username}")
print(f"  Student: {student.full_name}")
print(f"  Stop: {stop.name}")
print(f"  Trip ID: {trip.id}")
```

---

## Step 4: Test Manual Arrival Notification (3 minutes)

### Using Django Admin

1. Go to: `http://localhost:8000/admin/transport/tripstoplog/`
2. Click "Add Trip Stop Log"
3. Select:
   - Trip: [Your test trip]
   - Route Stop: [Your test route stop]
   - Arrival time: [Now]
4. Click "Save"

**Expected:** Parent's device receives push notification immediately

### Using API (Recommended)

```bash
# First, get JWT token for authenticated user
curl -X POST http://localhost:8000/api/auth/login/ \
  -H "Content-Type: application/json" \
  -d '{"username":"admin","password":"admin123"}'

# Copy the access token from response
export TOKEN="your-access-token-here"

# Trigger bus arrival
curl -X POST "http://localhost:8000/api/transport/trips/${TRIP_ID}/arrive-stop/" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d "{\"stop_id\":\"${STOP_ID}\"}"
```

**Expected Response:**
```json
{
  "status": "arrival_logged",
  "message": "Bus arrival logged at Test Stop - Main Gate",
  "notifications_sent": true
}
```

**Expected on Device:**
```
Title: Bus Arrived - Test Stop - Main Gate
Body: Bus TEST001 has arrived at Test Stop - Main Gate. (John Doe)
```

---

## Step 5: Test Geofence Auto-Detection (3 minutes)

```bash
# Update bus location to within 200m of stop
curl -X POST "http://localhost:8000/api/transport/trips/${TRIP_ID}/update_location/" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "latitude": 22.123456,
    "longitude": 78.654321,
    "speed": 0,
    "accuracy": 10
  }'
```

**Expected:**
1. Server logs show: `"Auto-created arrival log for Test Stop - Main Gate (distance: XXm)"`
2. Parent receives push notification
3. `TripStopLog` created automatically in database

---

## Step 6: Test Notification Preferences (2 minutes)

### Disable Arrival Notifications

```bash
# Get current user's preferences
curl -X GET "http://localhost:8000/api/notifications/bus-preferences/my_preferences/" \
  -H "Authorization: Bearer $TOKEN"

# Set preference for specific student
curl -X POST "http://localhost:8000/api/notifications/bus-preferences/set_for_student/" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d "{
    \"student\": \"${STUDENT_ID}\",
    \"notify_on_arrival\": false,
    \"notify_on_departure\": false
  }"

# Try arrival again - should NOT send notification
curl -X POST "http://localhost:8000/api/transport/trips/${TRIP_ID}/arrive-stop/" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d "{\"stop_id\":\"${STOP_ID}\"}"
```

**Expected:** No notification sent (preference respected)

### Re-enable Notifications

```bash
curl -X POST "http://localhost:8000/api/notifications/bus-preferences/set_for_student/" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d "{
    \"student\": \"${STUDENT_ID}\",
    \"notify_on_arrival\": true
  }"
```

---

## Troubleshooting

### No Notification Received

#### 1. Check FCM Service Status
```python
from notifications.fcm_service import FCMService
print(f"FCM Available: {FCMService.is_available()}")
```

**If False:**
- Check `FIREBASE_SERVICE_ACCOUNT_KEY_PATH` in settings
- Verify Firebase service account JSON file exists
- Ensure `firebase-admin` package installed

#### 2. Check Device Token
```python
from notifications.models import DeviceToken
tokens = DeviceToken.objects.filter(user__username='testparent', is_active=True)
print(f"Active tokens: {tokens.count()}")
for token in tokens:
    print(f"  Platform: {token.platform}, Failures: {token.failure_count}")
```

**If no active tokens:**
- Register device using `/api/notifications/devices/register/`
- Use real FCM token from Firebase Console Messaging > Test

#### 3. Check Student Assignment
```python
from transport.models import StudentStopAssignment
assignments = StudentStopAssignment.objects.filter(
    pickup_stop__name='Test Stop - Main Gate',
    is_active=True
)
print(f"Students at stop: {assignments.count()}")
for a in assignments:
    print(f"  {a.student.full_name} -> Route: {a.pickup_route.name}")
```

**If no assignments:**
- Create `StudentStopAssignment` as shown in Step 3

#### 4. Check Signals
```python
# Check if signal is connected
from django.db.models.signals import post_save
from transport.models import TripStopLog

receivers = post_save._live_receivers(TripStopLog)
print(f"Signal receivers for TripStopLog: {len(receivers)}")
```

**If 0 receivers:**
- Check `transport/apps.py` has `ready()` method
- Restart Django server

#### 5. Check Logs
```bash
# Enable debug logging
tail -f /path/to/logs/django.log | grep -E "(transport.signals|notifications.fcm)"
```

Look for:
- `"Sent N bus arrival notifications for stop..."`
- `"FCM notification sent successfully"`
- Any error messages

### Common Errors

#### "FCM not available"
```bash
# Install firebase-admin
pipenv install firebase-admin

# Set environment variable
export FIREBASE_SERVICE_ACCOUNT_KEY_PATH=/path/to/firebase-key.json

# Restart server
```

#### "Student not found"
- Verify student UUID is correct
- Check student is active: `student.status == 'active'`

#### "Trip must be in progress"
```python
trip = Trip.objects.get(id='trip-uuid')
trip.status = 'in_progress'
trip.save()
```

#### "This stop is not on this route"
- Verify `RouteStop` exists linking route and bus stop
- Check `route_stop.bus_stop_id == stop_id`

---

## Quick Reference

### Key Models
- `BusNotificationPreference`: User's notification settings per student
- `TripStopLog`: Records bus arrival/departure at stops (triggers notifications)
- `StudentStopAssignment`: Links students to bus stops and routes
- `DeviceToken`: FCM device tokens for push notifications

### Key API Endpoints
```
POST /api/transport/trips/{id}/arrive-stop/           # Trigger arrival
POST /api/transport/trips/{id}/update_location/       # Update location (auto-arrival)
POST /api/notifications/bus-preferences/set_default/  # Set default preference
GET  /api/notifications/bus-preferences/my_preferences/  # Get user's preferences
```

### Signal Flow
```
TripStopLog created → post_save signal → Find students at stop →
Get parent tokens (with preferences) → Send FCM notifications
```

### Geofence Settings
```python
# In transport/views.py check_geofence_and_notify()
geofence_radius_m = 200  # Default 200 meters
```

---

## Next Steps

1. **Configure Firebase Project ID**
   - Update `FIREBASE_SERVICE_ACCOUNT_KEY_PATH` in production settings
   - Use environment-specific service accounts

2. **Set Up Parent Onboarding**
   - Auto-create default `BusNotificationPreference` on parent registration
   - Prompt parents to register FCM tokens on first app launch

3. **Implement Mobile App**
   - Register FCM token on app start
   - Display notification preferences screen
   - Handle deep links from notifications

4. **Production Deployment**
   - Set up monitoring for notification delivery rates
   - Configure alerts for high failure counts
   - Implement notification retry logic

5. **Advanced Features**
   - ETA notifications (10 minutes before arrival)
   - Delay alerts (comparing actual vs scheduled)
   - WhatsApp notifications as fallback

---

## Support

### Documentation
- Full Implementation: `/BUS_NOTIFICATION_IMPLEMENTATION.md`
- Transport Models: `/transport/models.py`
- FCM Service: `/notifications/fcm_service.py`

### Testing Firebase FCM
- Firebase Console: https://console.firebase.google.com
- Test notifications: Console > Cloud Messaging > Send test message

### Common Django Commands
```bash
# Check migrations
pipenv run python manage.py showmigrations notifications

# Create test superuser
pipenv run python create_superuser.py

# Open Django shell
pipenv run python manage.py shell

# Run development server
pipenv run python manage.py runserver
```

---

**Estimated Total Time:** 15 minutes
**Success Criteria:** Parent device receives push notification when bus arrives at stop

Good luck! If you encounter issues, check the troubleshooting section above or review the full implementation documentation.
