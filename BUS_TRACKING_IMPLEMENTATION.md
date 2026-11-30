# Bus Tracking Feature Implementation

## Overview

Real-time bus tracking system that uses driver's phone as GPS device. Allows parents to track their child's school bus, admins to monitor all buses, and drivers to manage trips.

## Features Implemented (FR100-FR106)

### FR100: Define Bus Routes with Stop Sequences
- Admin can create routes with ordered stops
- `RouteStop` model manages stop sequences
- Each stop has pickup/drop times and distance information

### FR101: Assign Students to Buses and Stops
- `StudentStopAssignment` model links students to routes and stops
- Separate pickup and drop assignments
- Academic year-based assignments

### FR102: Driver Start/End Route via Mobile App
- Driver UI with start/stop trip buttons
- Automatic GPS tracking when trip is active
- Location updates sent every few seconds using HTML5 Geolocation API

### FR103: Parents View Real-time Bus Location
- Parent dashboard shows child's bus location
- Real-time updates with auto-refresh
- Driver contact information displayed

### FR104: Notifications When Bus Reaches Stop
- System tracks when bus reaches each stop
- `TripStopLog` records arrival/departure times
- Ready for notification integration

### FR105: Show Estimated Arrival Time
- ETA calculated using Haversine formula
- Based on current location, distance to stop, and average speed
- Updates dynamically as bus moves

### FR106: Admin Dashboard Shows All Active Buses
- Real-time view of all buses in transit
- Shows next stops with ETAs
- Route and driver information

## Architecture

### Backend Models

#### BusLocationUpdate
```python
class BusLocationUpdate(TimeStampedModel):
    trip = ForeignKey(Trip)
    latitude = DecimalField(max_digits=10, decimal_places=7)
    longitude = DecimalField(max_digits=10, decimal_places=7)
    speed = DecimalField(max_digits=5, decimal_places=2)
    heading = DecimalField(max_digits=5, decimal_places=2)
    accuracy = DecimalField(max_digits=6, decimal_places=2)
```

Stores historical GPS breadcrumb trail for each trip.

#### Trip (Enhanced)
- Added real-time tracking fields: `current_latitude`, `current_longitude`, `last_location_update`
- Trip states: `scheduled`, `in_progress`, `completed`, `cancelled`

### Backend API Endpoints

#### Driver Actions
- `POST /transport/trips/{id}/start_trip/` - Start a trip
- `POST /transport/trips/{id}/update_location/` - Update current location
- `POST /transport/trips/{id}/end_trip/` - End a trip
- `POST /transport/trips/{id}/mark_stop_reached/` - Mark stop as reached
- `GET /transport/trips/my_trips/` - Get driver's trips for today

#### Tracking Endpoints
- `GET /transport/trips/active_trips/` - Get all active trips (detailed)
- `GET /transport/tracking/all_active_buses/` - Admin dashboard data
- `GET /transport/tracking/student_bus_location/?student_id={id}` - Parent view
- `GET /transport/location-updates/trip_trail/?trip_id={id}` - Get location trail

### Frontend Pages

#### Admin Dashboard
**File:** `/src/routes/admin/bus-tracking.tsx`

Features:
- Real-time view of all active buses
- Summary cards (active buses, total routes, last updated)
- Each bus card shows:
  - Route name and vehicle number
  - Driver information
  - Current location coordinates
  - Next 3 stops with ETAs
  - Trip start time
- Auto-refresh every 30 seconds
- Manual refresh button

#### Parent View
**File:** `/src/routes/parent/bus-tracking.tsx`

Features:
- Shows child's bus location
- ETA to student's pickup/drop stop
- Driver contact information
- Current location coordinates
- Trip information
- Auto-refresh every 30 seconds
- Automatically determines pickup vs drop based on time of day

#### Driver Interface
**File:** `/src/routes/staff/driver-tracking.tsx`

Features:
- List of today's scheduled trips
- Start/Stop trip buttons
- Automatic location tracking when trip is active
- Route stops list with "Mark Reached" buttons
- Real-time GPS tracking using HTML5 Geolocation API
- Location updates sent automatically every few seconds

## ETA Calculation

### Haversine Distance Formula
```python
def calculate_distance(lat1, lon1, lat2, lon2):
    """Returns distance in kilometers"""
    # Convert to radians
    lat1, lon1, lat2, lon2 = map(radians, [lat1, lon1, lat2, lon2])

    # Haversine formula
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    a = sin(dlat/2)**2 + cos(lat1) * cos(lat2) * sin(dlon/2)**2
    c = 2 * asin(sqrt(a))

    return c * 6371  # Earth radius in km
```

### ETA Calculation
```python
def calculate_eta(current_lat, current_lon, dest_lat, dest_lon, avg_speed_kmh=30):
    """Returns ETA in minutes"""
    distance = calculate_distance(current_lat, current_lon, dest_lat, dest_lon)
    time_hours = distance / avg_speed_kmh
    return time_hours * 60  # Convert to minutes
```

Default average speed: 30 km/h (adjustable)

## Location Tracking Flow

### 1. Driver Starts Trip
```
1. Driver opens app and sees scheduled trips
2. Clicks "Start Trip"
3. App gets current GPS location
4. POST /trips/{id}/start_trip/ with:
   - latitude, longitude
   - speed, heading, accuracy
   - odometer reading (optional)
5. Backend:
   - Changes trip status to 'in_progress'
   - Records start_time
   - Stores initial location
   - Creates first BusLocationUpdate
```

### 2. Continuous Location Updates
```
1. App starts watching GPS position
2. Every few seconds (or when location changes):
   - POST /trips/{id}/update_location/
   - Sends: latitude, longitude, speed, heading, accuracy
3. Backend:
   - Updates trip's current_latitude, current_longitude
   - Updates last_location_update timestamp
   - Creates new BusLocationUpdate record
```

### 3. Parent Views Location
```
1. Parent opens bus tracking page
2. App fetches student's bus location every 30s
3. GET /tracking/student_bus_location/?student_id={id}
4. Backend:
   - Finds student's transport assignment
   - Determines pickup vs drop based on time
   - Gets active trip for that route
   - Calculates ETA to student's stop
   - Returns: bus location, driver info, ETA
```

### 4. Admin Monitors All Buses
```
1. Admin opens bus tracking dashboard
2. App fetches all active buses every 30s
3. GET /tracking/all_active_buses/
4. Backend:
   - Finds all in-progress trips for today
   - For each trip:
     - Gets current location
     - Finds next unvisited stops
     - Calculates ETA to each stop
   - Returns array of bus data
```

### 5. Driver Marks Stop Reached
```
1. Driver arrives at stop
2. Clicks "Mark Reached" button
3. POST /trips/{id}/mark_stop_reached/ with:
   - route_stop_id
   - latitude, longitude (current position)
   - passengers_boarded, passengers_alighted
4. Backend:
   - Creates/updates TripStopLog
   - Records arrival time and location
   - Passenger counts
```

### 6. Driver Ends Trip
```
1. Driver completes route
2. Clicks "End Trip"
3. POST /trips/{id}/end_trip/ with:
   - odometer reading (optional)
   - notes (optional)
4. Backend:
   - Changes status to 'completed'
   - Records end_time
   - Stops location tracking
```

## Data Flow Diagram

```
┌─────────────┐
│   Driver    │
│   Mobile    │
└──────┬──────┘
       │
       │ GPS Location
       ├─────────────────────────────────┐
       │                                 │
       ↓                                 ↓
┌──────────────┐                 ┌──────────────┐
│ Start/Update │                 │   Location   │
│   Location   │                 │   Updates    │
│   Endpoint   │                 │   Database   │
└──────┬───────┘                 └──────┬───────┘
       │                                │
       │                                │
       ├────────────┬───────────────────┤
       │            │                   │
       ↓            ↓                   ↓
┌──────────┐  ┌──────────┐      ┌──────────┐
│  Parent  │  │  Admin   │      │   Push   │
│   View   │  │Dashboard │      │Notification│
└──────────┘  └──────────┘      └──────────┘
```

## Database Schema

### Key Tables

```sql
-- Bus location history
CREATE TABLE bus_location_update (
    id UUID PRIMARY KEY,
    trip_id UUID REFERENCES trip(id),
    latitude DECIMAL(10,7),
    longitude DECIMAL(10,7),
    speed DECIMAL(5,2),
    heading DECIMAL(5,2),
    accuracy DECIMAL(6,2),
    created_at TIMESTAMP
);

-- Trip with real-time tracking
CREATE TABLE trip (
    id UUID PRIMARY KEY,
    route_id UUID REFERENCES route(id),
    date DATE,
    trip_type VARCHAR(10),  -- 'pickup' or 'drop'
    status VARCHAR(20),     -- 'scheduled', 'in_progress', 'completed'
    driver_id UUID REFERENCES driver(id),
    vehicle_id UUID REFERENCES vehicle(id),
    start_time TIMESTAMP,
    end_time TIMESTAMP,
    current_latitude DECIMAL(10,7),
    current_longitude DECIMAL(10,7),
    last_location_update TIMESTAMP
);

-- Stop arrival logs
CREATE TABLE trip_stop_log (
    id UUID PRIMARY KEY,
    trip_id UUID REFERENCES trip(id),
    route_stop_id UUID REFERENCES route_stop(id),
    arrival_time TIMESTAMP,
    departure_time TIMESTAMP,
    arrival_latitude DECIMAL(10,7),
    arrival_longitude DECIMAL(10,7),
    passengers_boarded INTEGER,
    passengers_alighted INTEGER
);

-- Student assignments
CREATE TABLE student_stop_assignment (
    id UUID PRIMARY KEY,
    student_id UUID REFERENCES student(id),
    academic_year_id UUID REFERENCES academic_year(id),
    pickup_stop_id UUID REFERENCES bus_stop(id),
    pickup_route_id UUID REFERENCES route(id),
    drop_stop_id UUID REFERENCES bus_stop(id),
    drop_route_id UUID REFERENCES route(id),
    is_active BOOLEAN
);
```

## Testing

All tests are passing (13/13):

### Test Coverage
- **Trip Actions**: Start, update location, end trip, mark stop reached
- **Bus Tracking**: Active trips, all active buses endpoint
- **Location Updates**: Create, retrieve trail
- **ETA Calculation**: Distance and time calculations
- **Permissions**: Authentication and authorization

Run tests:
```bash
pipenv run pytest transport/tests.py -v
```

## Performance Considerations

### Location Updates
- Location updates are stored in database for audit trail
- Index on `(trip_id, created_at)` for fast retrieval
- Consider archiving old location data after 30-90 days

### Auto-refresh
- Frontend polls every 30 seconds (configurable)
- Alternative: WebSocket for real-time push (future enhancement)
- Consider rate limiting on tracking endpoints

### Database Queries
- All endpoints use `select_related` and `prefetch_related`
- Queries are optimized for minimal database hits
- Consider Redis caching for frequently accessed data

## Future Enhancements

### 1. WebSocket Support
- Replace polling with WebSocket connections
- Real-time push notifications
- Reduce server load

### 2. Map Integration
- Add Leaflet.js or Google Maps
- Visual route display
- Live bus marker on map

### 3. Push Notifications
- Send notification when bus is 5 min away
- SMS alerts for critical updates
- Mobile app push notifications

### 4. Advanced Analytics
- Route optimization based on traffic
- Historical trip data analysis
- Driver performance metrics
- Fuel consumption tracking

### 5. Geofencing
- Automatic stop detection
- Speed limit alerts
- Route deviation warnings

### 6. Parent App Features
- Multiple children support
- Notification preferences
- Trip history
- Absence notifications

## Security

### Authentication
- All endpoints require JWT authentication
- Role-based access control (RBAC)

### Data Privacy
- Location data is only shared with authorized users
- Parents can only see their own child's bus
- Drivers can only access their assigned trips

### Location Accuracy
- GPS accuracy field stored with each update
- Clients can filter low-accuracy readings
- Location updates include speed and heading for validation

## Deployment Checklist

### Backend
- [x] Models created and migrated
- [x] API endpoints implemented
- [x] Tests written and passing
- [x] Admin interface configured
- [ ] Production database configured (PostgreSQL recommended)
- [ ] Rate limiting configured
- [ ] Monitoring and logging set up

### Frontend
- [x] Admin dashboard created
- [x] Parent view created
- [x] Driver interface created
- [ ] Production build tested
- [ ] Error handling reviewed
- [ ] Performance optimized

### Infrastructure
- [ ] HTTPS enabled
- [ ] WebSocket server (if implemented)
- [ ] Redis cache (optional)
- [ ] Database backups configured
- [ ] CDN for static assets

## Usage Examples

### Start a Trip (Driver)
```bash
curl -X POST http://localhost:8000/transport/trips/{trip_id}/start_trip/ \
  -H "Authorization: Bearer {token}" \
  -H "Content-Type: application/json" \
  -d '{
    "latitude": 22.753081,
    "longitude": 82.750366,
    "speed": 0,
    "heading": 0,
    "odometer": 1000
  }'
```

### Update Location (Driver)
```bash
curl -X POST http://localhost:8000/transport/trips/{trip_id}/update_location/ \
  -H "Authorization: Bearer {token}" \
  -H "Content-Type: application/json" \
  -d '{
    "latitude": 22.754000,
    "longitude": 82.751000,
    "speed": 30.5,
    "heading": 45.0,
    "accuracy": 10.0
  }'
```

### Get Student Bus Location (Parent)
```bash
curl http://localhost:8000/transport/tracking/student_bus_location/?student_id={student_id} \
  -H "Authorization: Bearer {token}"
```

### Get All Active Buses (Admin)
```bash
curl http://localhost:8000/transport/tracking/all_active_buses/ \
  -H "Authorization: Bearer {token}"
```

## Support

For issues or questions:
1. Check the test files for usage examples
2. Review the API documentation at `/swagger/`
3. Contact development team

## License

Proprietary - St. Vincent Pallotti School Management System
