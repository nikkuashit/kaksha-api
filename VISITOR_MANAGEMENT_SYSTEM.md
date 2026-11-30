# Visitor Management System - Implementation Guide

## Overview

A comprehensive visitor management system for school security tracking all visitors entering and exiting school premises.

## Backend Implementation

### Location
`/Users/ashitrai/Development/study/personal/school-website/kaksha-api/visitors/`

### Models Created

#### 1. VisitorPurpose
- Categorizes visit purposes (parent_meeting, delivery, official, interview, etc.)
- Features: approval requirements, color coding, display ordering
- Fields: name, category, description, requires_approval, color, is_active

#### 2. Visitor
- Stores visitor profile information (reusable for repeat visitors)
- Features: ID proof tracking, photo storage, blacklist/whitelist management
- Fields: name, phone, email, company, id_proof_type, id_proof_number, photo, is_blacklisted, is_whitelisted
- Properties: total_visits, last_visit

#### 3. VisitorPass
- Individual visit pass with check-in/out tracking
- Features: auto-generated pass numbers, approval workflow, host notifications
- Fields: pass_number, visitor, purpose, host, check_in_time, check_out_time, status, vehicle details
- Status: expected, checked_in, checked_out, cancelled, expired, denied
- Methods: check_in(), check_out(), approve(), deny(), cancel(), notify_host()
- Properties: duration, duration_display, is_currently_inside

#### 4. VisitorFeedback
- Collect visitor satisfaction ratings
- Fields: overall_rating, security_rating, hospitality_rating, comments, suggestions

### API Endpoints

Base URL: `/visitors/`

#### Visitor Purposes
```
GET    /visitors/purposes/              - List all purposes
POST   /visitors/purposes/              - Create purpose
GET    /visitors/purposes/{id}/         - Get purpose details
PUT    /visitors/purposes/{id}/         - Update purpose
DELETE /visitors/purposes/{id}/         - Delete purpose
```

#### Visitors
```
GET    /visitors/visitors/              - List all visitors
POST   /visitors/visitors/              - Create visitor
GET    /visitors/visitors/{id}/         - Get visitor details
PUT    /visitors/visitors/{id}/         - Update visitor
DELETE /visitors/visitors/{id}/         - Delete visitor
GET    /visitors/visitors/{id}/passes/  - Get all passes for visitor
POST   /visitors/visitors/{id}/blacklist/ - Blacklist visitor
POST   /visitors/visitors/{id}/whitelist/ - Whitelist visitor
```

#### Visitor Passes
```
GET    /visitors/passes/                - List all passes
POST   /visitors/passes/                - Create pass (pre-registration)
GET    /visitors/passes/{id}/           - Get pass details
PUT    /visitors/passes/{id}/           - Update pass
DELETE /visitors/passes/{id}/           - Delete pass

# Actions
POST   /visitors/passes/{id}/check_in/  - Check-in visitor
POST   /visitors/passes/{id}/check_out/ - Check-out visitor
POST   /visitors/passes/{id}/approve/   - Approve pass
POST   /visitors/passes/{id}/deny/      - Deny visitor
POST   /visitors/passes/{id}/cancel/    - Cancel pass

# Collection Actions
POST   /visitors/passes/quick_checkin/  - Quick check-in (create visitor + pass + check-in)
GET    /visitors/passes/today/          - Get today's visitors
GET    /visitors/passes/currently_inside/ - Get visitors currently inside
GET    /visitors/passes/expected/       - Get expected visitors
GET    /visitors/passes/reports/        - Generate reports (requires start_date, end_date)
```

#### Visitor Feedback
```
GET    /visitors/feedback/              - List all feedback
POST   /visitors/feedback/              - Submit feedback
GET    /visitors/feedback/{id}/         - Get feedback details
PUT    /visitors/feedback/{id}/         - Update feedback
DELETE /visitors/feedback/{id}/         - Delete feedback
```

### Query Parameters

**Visitor Passes:**
- `status` - Filter by status (expected, checked_in, checked_out, etc.)
- `start_date` & `end_date` - Date range filter
- `purpose` - Filter by purpose ID
- `host` - Filter by host employee ID
- `visitor` - Filter by visitor ID
- `search` - Search in pass_number, visitor name, phone, purpose, host name

**Visitors:**
- `phone` - Search by phone number
- `is_blacklisted` - Filter blacklisted visitors
- `is_whitelisted` - Filter whitelisted visitors
- `search` - Search in name, phone, email, company, ID proof number

**Purposes:**
- `is_active` - Filter active/inactive purposes
- `category` - Filter by category

### Serializers

1. **VisitorPurposeSerializer** - Full purpose details
2. **VisitorSerializer** - Full visitor details with total_visits, last_visit_date
3. **HostSerializer** - Simplified employee information
4. **VisitorPassListSerializer** - Simplified pass list view
5. **VisitorPassDetailSerializer** - Full pass details with all relations
6. **VisitorPassCheckInSerializer** - Check-in action payload
7. **VisitorPassCheckOutSerializer** - Check-out action payload
8. **VisitorPassApproveSerializer** - Approve action payload
9. **VisitorPassDenySerializer** - Deny action payload
10. **QuickCheckInSerializer** - Quick check-in payload (all-in-one)
11. **VisitorFeedbackSerializer** - Feedback details
12. **VisitorReportSerializer** - Report statistics

### Admin Interface

Comprehensive Django admin configuration:
- **VisitorPurpose**: Color preview, category filtering
- **Visitor**: Blacklist/whitelist management, total visits display
- **VisitorPass**: Status badges with colors, duration display, comprehensive fieldsets
- **VisitorFeedback**: Star rating display

### Database Indexes

Optimized queries with indexes on:
- Visitor: phone, name, is_blacklisted
- VisitorPass: visitor+status, expected_date, check_in_time, status, pass_number

### Features Implemented

1. **Auto-generated Pass Numbers**: Format `VP-YYYYMMDD-XXXX`
2. **Blacklist/Whitelist Management**: Block or pre-approve visitors
3. **Host Notification**: Alert employees when visitors arrive
4. **Approval Workflow**: Optional approval for sensitive purposes
5. **Item Tracking**: Track items brought in/taken out
6. **Vehicle Tracking**: Record vehicle details
7. **Duration Calculation**: Auto-calculate visit duration
8. **Status Management**: Comprehensive status tracking
9. **Pre-registration**: Register expected visitors in advance
10. **Reports**: Daily statistics by purpose and date range

## Frontend Implementation

### Location
`/Users/ashitrai/Development/study/personal/school-website/kaksha-web/src/routes/admin/visitors/`

### Pages Created

#### 1. Dashboard (`index.tsx`)
**Route:** `/admin/visitors/`

Features:
- Real-time visitor statistics (Total Today, Currently Inside, Checked Out, Expected)
- Currently Inside list with live status
- Expected Visitors preview
- Recent Activity timeline
- Auto-refresh capability
- Color-coded purpose badges
- Check-in/out time display

#### 2. Quick Check-In (`check-in.tsx`)
**Route:** `/admin/visitors/check-in`

Features:
- **Camera Integration**: HTML5 MediaStream API for photo capture
  - Start/stop camera
  - Capture photo with preview
  - Retake photo option
- **Visitor Information Form**:
  - Name, phone, email (required fields marked)
  - Company/organization
  - ID proof type selection (Aadhaar, PAN, Driving License, etc.)
  - ID proof number
- **Visit Details**:
  - Purpose selection from dropdown
  - Host/employee selection
  - Purpose details textarea
  - Vehicle number and type
  - Items brought in
  - Remarks
- **Quick Check-In API**: Single endpoint creates visitor + pass + checks in
- Form validation and error handling
- Success toast with pass number
- Auto-redirect to dashboard on success

### Additional Frontend Pages (To Be Created)

#### 3. Pre-Registration (`pre-register.tsx`)
- Register expected visitors in advance
- Set expected date and time
- Auto-notify host
- Pre-approve if needed

#### 4. Visitor History (`history.tsx`)
- Searchable and filterable visitor log
- Date range picker
- Purpose and status filters
- Export to Excel/PDF
- Pagination

#### 5. Reports (`reports.tsx`)
- Daily/weekly/monthly visitor statistics
- Charts: visitors by purpose, time trends
- Average visit duration
- Peak hours analysis
- Export capabilities

#### 6. Visitor Pass Print (`pass-print.tsx`)
- QR code with pass number
- Visitor photo
- Purpose and host information
- Check-in time
- Print-friendly layout

### Tech Stack

**Frontend:**
- React 19 + TypeScript
- TanStack Router (file-based routing)
- Tailwind CSS + Radix UI components
- HTML5 Camera API for photo capture
- React Hook Form + Zod validation
- Sonner for toast notifications

**Backend:**
- Django 5.2.7
- Django REST Framework
- JWT Authentication
- UUID primary keys
- SQLite (development) / PostgreSQL (production)

## Setup Instructions

### Backend Setup

1. **Install dependencies** (already done via Pipfile)
   ```bash
   pipenv install
   ```

2. **Run migrations** (already completed)
   ```bash
   pipenv run python manage.py migrate visitors
   ```

3. **Create visitor purposes** (via Django admin or API)
   ```python
   # In Django shell
   from visitors.models import VisitorPurpose

   purposes = [
       {'name': 'Parent Meeting', 'category': 'parent_meeting', 'color': '#3B82F6'},
       {'name': 'Delivery', 'category': 'delivery', 'color': '#F59E0B'},
       {'name': 'Official Work', 'category': 'official', 'color': '#10B981'},
       {'name': 'Interview', 'category': 'interview', 'color': '#8B5CF6'},
       {'name': 'Vendor', 'category': 'vendor', 'color': '#EC4899'},
   ]

   for p in purposes:
       VisitorPurpose.objects.create(**p)
   ```

4. **Start development server**
   ```bash
   pipenv run python manage.py runserver
   ```

### Frontend Setup

1. **Install dependencies** (already done via npm/yarn)
   ```bash
   cd kaksha-web
   npm install
   ```

2. **Configure environment variables**
   ```env
   VITE_API_BASE_URL=http://localhost:8000
   ```

3. **Start development server**
   ```bash
   npm run dev
   ```

4. **Access the application**
   - Frontend: http://localhost:5173/
   - Login as admin
   - Navigate to Visitors section

## Testing

### Backend Testing

```bash
# Test visitor creation
curl -X POST http://localhost:8000/visitors/visitors/ \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "John Doe",
    "phone": "+919876543210",
    "email": "john@example.com",
    "id_proof_type": "aadhaar",
    "id_proof_number": "1234-5678-9012"
  }'

# Quick check-in
curl -X POST http://localhost:8000/visitors/passes/quick_checkin/ \
  -H "Authorization: Bearer <token>" \
  -F "visitor_name=John Doe" \
  -F "visitor_phone=+919876543210" \
  -F "id_proof_type=aadhaar" \
  -F "id_proof_number=1234-5678-9012" \
  -F "purpose_id=<purpose-uuid>" \
  -F "visitor_photo=@photo.jpg"

# Get today's visitors
curl http://localhost:8000/visitors/passes/today/ \
  -H "Authorization: Bearer <token>"

# Get currently inside
curl http://localhost:8000/visitors/passes/currently_inside/ \
  -H "Authorization: Bearer <token>"

# Check out visitor
curl -X POST http://localhost:8000/visitors/passes/{pass-id}/check_out/ \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{"remarks": "Visit completed"}'
```

### Frontend Testing

1. **Camera Testing**:
   - Navigate to `/admin/visitors/check-in`
   - Click "Start Camera"
   - Allow camera permissions
   - Capture photo
   - Verify preview

2. **Check-In Flow**:
   - Fill all required fields
   - Capture photo
   - Submit form
   - Verify success toast with pass number
   - Check dashboard for new entry

3. **Dashboard Testing**:
   - Navigate to `/admin/visitors/`
   - Verify stats display correctly
   - Check "Currently Inside" list
   - Verify expected visitors
   - Test refresh button

## Security Considerations

1. **Authentication**: All endpoints require JWT token
2. **Permissions**: Only authenticated staff can access visitor management
3. **Photo Privacy**: Photos stored securely in media folder
4. **Blacklist Enforcement**: Blacklisted visitors automatically denied
5. **Audit Trail**: All actions logged with user and timestamp

## Production Deployment

### Backend
1. Set `DEBUG=False` in settings
2. Configure PostgreSQL database
3. Set up media file storage (S3 or CDN)
4. Configure HTTPS
5. Set up CORS for production frontend domain
6. Enable rate limiting

### Frontend
1. Build production bundle: `npm run build`
2. Deploy to static hosting (Netlify, Vercel, etc.)
3. Configure production API URL
4. Test camera permissions on HTTPS (required by browsers)

## Future Enhancements

1. **SMS Notifications**: Notify hosts via SMS when visitors arrive
2. **QR Code Scanning**: Scan visitor pass QR codes for quick checkout
3. **Visitor Badge Printing**: Auto-print visitor badges with photo
4. **Analytics Dashboard**: Advanced analytics and trends
5. **Mobile App**: Dedicated mobile app for security guards
6. **Face Recognition**: Auto-identify repeat visitors
7. **Integration**: Integrate with access control systems
8. **Geofencing**: Track visitor location within premises
9. **Multi-language**: Support for local languages
10. **Offline Mode**: PWA for offline check-in (sync later)

## API Documentation

Full API documentation available at:
- Swagger UI: http://localhost:8000/swagger/
- ReDoc: http://localhost:8000/redoc/

## Support

For issues or questions:
1. Check Django admin logs
2. Check browser console for frontend errors
3. Review backend logs: `pipenv run python manage.py runserver --verbosity 2`
4. Test API endpoints directly using Swagger UI

## License

Part of the School Management System - proprietary software for St. Vincent Pallotti School.
