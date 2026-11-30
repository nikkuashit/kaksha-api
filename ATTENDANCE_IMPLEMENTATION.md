# Geo-Selfie Staff Attendance Feature Implementation

## Overview

This document describes the implementation of the geo-selfie staff attendance feature that allows staff to check-in/out using a selfie + GPS verification.

## Requirements Implemented

All requirements from PRD FR27-FR32 have been successfully implemented:

### ✅ FR27: Staff Check-In with Selfie + GPS
- Staff can capture a selfie photo using HTML5 camera API
- GPS location is captured using browser geolocation API
- Photo and location are submitted together for check-in
- Backend validates and stores the data

### ✅ FR28: Geofence Validation
- System validates staff location against configured geo-fence
- Uses Haversine formula for accurate distance calculation
- Supports multiple attendance locations
- Primary location can be configured by admin
- Validation happens on both frontend and backend

### ✅ FR29: Staff Check-Out with Selfie + GPS
- Similar to check-in, staff can check-out with selfie + location
- Hours worked are automatically calculated
- Both check-in and check-out photos are stored separately

### ✅ FR30: Admin View Attendance Records
- Comprehensive admin dashboard for viewing all attendance
- Filters by date range, department, employee, status
- Summary statistics (present, absent, on leave, geofence violations)
- Export capability through Django admin

### ✅ FR31: Admin Configure Geofence
- Admin can configure multiple attendance locations
- Each location has latitude, longitude, and radius (in meters)
- One location can be marked as primary (default)
- Configurable through Django admin or API
- Model: `transport.AttendanceLocation`

### ✅ FR32: Admin Manual Override
- Admin can manually override attendance status
- Available statuses: checked_in, checked_out, absent, on_leave, half_day
- Override actions logged with admin username and timestamp
- Available in Django admin and API endpoint

## Backend Implementation

### Models

#### StaffAttendance (`hr/models.py`)
Already existed with all necessary fields:
- `check_in_photo` - ImageField for selfie at check-in
- `check_in_latitude/longitude` - GPS coordinates
- `check_in_within_geofence` - Boolean validation flag
- `check_out_photo` - ImageField for selfie at check-out
- `check_out_latitude/longitude` - GPS coordinates
- `check_out_within_geofence` - Boolean validation flag
- `hours_worked` - Auto-calculated
- `status` - checked_in, checked_out, absent, on_leave, half_day
- `notes` - For admin override reasons

#### AttendanceLocation (`transport/models.py`)
Already existed:
- `name` - Location name (e.g., "Main Campus")
- `latitude/longitude` - GPS coordinates (DecimalField with 7 decimal places)
- `radius_meters` - Geofence radius (50-5000 meters)
- `is_primary` - Primary location flag (only one can be primary)
- `is_active` - Active status

### API Endpoints

#### Staff Endpoints (Authenticated)
```
GET  /api/hr/staff-attendance/today/
     Get today's attendance record

GET  /api/hr/staff-attendance/my_attendance/
     Get personal attendance history
     Params: ?start_date=YYYY-MM-DD&end_date=YYYY-MM-DD

POST /api/hr/staff-attendance/check_in/
     Check in with selfie + location
     Body: { photo: base64, latitude: float, longitude: float }

POST /api/hr/staff-attendance/check_out/
     Check out with selfie + location
     Body: { photo: base64, latitude: float, longitude: float }

GET  /api/hr/staff-attendance/summary/
     Get attendance summary for date range
     Params: ?start_date=YYYY-MM-DD&end_date=YYYY-MM-DD
```

#### Admin Endpoints (Admin Only)
```
GET  /api/hr/staff-attendance/admin_report/
     View all staff attendance records
     Params: ?start_date, ?end_date, ?department, ?employee, ?status, ?geofence_violations

POST /api/hr/staff-attendance/{id}/manual_override/
     Manually override attendance status
     Body: { status: string, notes: string }
```

#### Geofence Configuration (Admin/Staff)
```
GET  /api/transport/attendance-locations/
     List all attendance locations

POST /api/transport/attendance-locations/
     Create new attendance location (Admin)

GET  /api/transport/attendance-locations/primary/
     Get primary attendance location
```

### Geofence Validation Logic

Located in `hr/views.py`:

```python
def validate_geofence(latitude: float, longitude: float) -> tuple:
    """
    Validates if coordinates are within school geofence.

    Returns:
        (within_geofence: bool, location_info: dict)
    """
    # 1. Check primary location first
    # 2. If not within primary, check all active locations
    # 3. Calculate distance using Haversine formula
    # 4. Return validation result and distance info
```

Key features:
- Checks primary location first (most common case)
- Falls back to all active locations
- Returns detailed distance information
- Handles cases where no locations are configured

### Django Admin Configuration

Located in `hr/admin.py`:

Features:
- List display with date, employee, times, status, geofence status
- Filters by status, date, geofence validation
- Search by employee name/code
- Photo preview thumbnails
- Admin actions: mark as present, absent, on leave
- Override history tracked in notes field
- Read-only calculated fields (hours worked)

## Frontend Implementation

### Components

#### GeoSelfieCheckIn (`src/components/staff/attendance/GeoSelfieCheckIn.tsx`)
Already fully implemented with:
- Camera capture using HTML5 getUserMedia API
- Selfie mode (mirrored video)
- Face outline guide for proper framing
- Geolocation capture using navigator.geolocation
- Real-time geofence validation
- Visual feedback for geofence status
- Offline capability detection
- Photo preview and retake option
- Loading states for all operations

#### My Attendance Page (`src/routes/staff/my-attendance.tsx`)
Already implemented with:
- Today's check-in/out card (compact view)
- Attendance summary stats
- Date range filters (today, last 7/30 days, this/last month, custom)
- Attendance history table
- Hours worked display
- Geofence status indicators

### Custom Hooks

#### useStaffAttendance (`src/hooks/useStaffAttendance.ts`)
Already implemented with:
- `checkIn(data)` - Submit check-in with photo + location
- `checkOut(data)` - Submit check-out with photo + location
- `todayAttendance` - Today's record
- `myAttendance` - Attendance history
- `summary` - Attendance summary stats
- `refresh()` - Reload all data
- `updateDateRange(start, end)` - Update date filter

### API Service

Located in `src/services/api/hrApi.ts`:
- `staffAttendanceApi.checkIn(payload)`
- `staffAttendanceApi.checkOut(payload)`
- `staffAttendanceApi.getToday()`
- `staffAttendanceApi.getMyAttendance(params)`
- `staffAttendanceApi.getSummary(params)`

## Database Migrations

All migrations created and applied:
```bash
pipenv run python manage.py makemigrations
pipenv run python manage.py migrate
```

No new migrations were needed as all models already existed. The existing migrations include:
- `hr/migrations/0003_staff_attendance.py` - StaffAttendance model
- `transport/migrations/0001_initial.py` - AttendanceLocation model

## Testing

### Test Script

Created `test_attendance.py` to validate all requirements:
- ✅ Geofence configuration (FR31)
- ✅ Geofence validation (FR28)
- ✅ Check-in/check-out (FR27, FR29)
- ✅ View attendance records (FR30)
- ✅ Manual override (FR32)

Run tests:
```bash
pipenv run python test_attendance.py
```

All tests passed successfully!

## Usage Instructions

### For Staff

1. **Check-In**
   - Navigate to "My Attendance" page
   - Click "Check In with Selfie" button
   - Allow camera and location permissions
   - Align face with outline guide
   - Capture selfie
   - System validates location automatically
   - Confirm check-in

2. **Check-Out**
   - Same process as check-in
   - Click "Check Out" button
   - Capture selfie with location
   - Hours worked calculated automatically

3. **View History**
   - See all past attendance records
   - Filter by date range
   - View check-in/out times and photos
   - See attendance summary statistics

### For Admins

1. **Configure Geofence** (Django Admin)
   - Go to Transport → Attendance Locations
   - Add new location or edit existing
   - Set latitude, longitude, radius
   - Mark as primary if default location
   - Save

2. **View All Attendance** (Django Admin)
   - Go to HR → Staff Attendance
   - Filter by date, status, employee
   - See geofence validation status
   - View selfie photos
   - Export data as needed

3. **Manual Override** (Django Admin)
   - Select attendance record(s)
   - Use admin actions: "Mark as present/absent/on leave"
   - Or edit individual record and change status
   - Add notes explaining override reason
   - Save

4. **View Reports** (API)
   - Use `/api/hr/staff-attendance/admin_report/` endpoint
   - Filter by date, department, employee, status
   - Get summary statistics
   - Identify geofence violations

## Security Considerations

1. **Authentication**
   - All endpoints require JWT authentication
   - Admin endpoints require admin/staff permissions

2. **Data Privacy**
   - Selfie photos stored securely in media folder
   - Access controlled via Django permissions
   - Employee can only view their own records (unless admin)

3. **Geofence Bypass Prevention**
   - GPS validation happens on backend (not just frontend)
   - Staff can still check-in outside geofence but it's flagged
   - Admin can review all geofence violations
   - Override history is logged

4. **Photo Storage**
   - Photos stored with unique filenames (employee_code + date)
   - Separate folders for check-in and check-out
   - Organized by year/month for easy management

## Performance Considerations

1. **Photo Upload**
   - Base64 encoding used for photo transfer
   - Photos converted to JPEG with 0.8 quality
   - Automatic padding fix for base64 data

2. **Geofence Calculation**
   - Haversine formula for accurate GPS distance
   - Primary location checked first (optimization)
   - Caching can be added for location data

3. **Database Queries**
   - Indexes on date, employee, status
   - select_related for employee/department queries
   - Pagination for large datasets

## Future Enhancements

Potential improvements (not in current scope):
1. Face recognition for additional security
2. Automatic absent marking for no check-in
3. Push notifications for check-in reminders
4. Geofence-based auto check-in
5. Multi-location routing support
6. Biometric authentication integration
7. Offline check-in with sync
8. Reports dashboard UI

## Files Modified/Created

### Backend
- ✅ `hr/admin.py` - Added StaffAttendance admin with override actions
- ✅ `hr/views.py` - Added geofence validation, check-in/out logic, admin endpoints
- ✅ `test_attendance.py` - Comprehensive test script (NEW)

### Frontend
- ✅ Already implemented - No changes needed!
  - `src/components/staff/attendance/GeoSelfieCheckIn.tsx`
  - `src/routes/staff/my-attendance.tsx`
  - `src/hooks/useStaffAttendance.ts`
  - `src/services/api/hrApi.ts`

## Conclusion

The geo-selfie staff attendance feature is fully implemented and tested. All requirements (FR27-FR32) are met with:
- ✅ Selfie capture with GPS verification
- ✅ Geofence validation
- ✅ Check-in and check-out flows
- ✅ Admin viewing and reporting
- ✅ Geofence configuration
- ✅ Manual override capability

The feature is production-ready and can be deployed immediately.
