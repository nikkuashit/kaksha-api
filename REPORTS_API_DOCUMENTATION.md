# Reports & Analytics API Documentation

## Overview

The Reports module provides comprehensive analytics and reporting capabilities for the school management system. It includes various report types covering students, attendance, fees, academics, and dashboard statistics.

## Base URL

All report endpoints are prefixed with `/reports/`

---

## Authentication

All endpoints require authentication using JWT Bearer token:

```
Authorization: Bearer <your_access_token>
```

---

## Models

### ReportTemplate

Configurable report templates that define report structure and parameters.

**Fields:**
- `id` (UUID): Primary key
- `name` (string): Template name
- `report_type` (choice): Type of report (student/attendance/fee/academic/staff)
- `description` (text): Description of the report
- `parameters` (JSON): Configurable parameters for the report
- `is_active` (boolean): Whether template is active
- `created_at` (datetime): Creation timestamp
- `updated_at` (datetime): Last update timestamp

### GeneratedReport

Tracks generated reports with status and file information.

**Fields:**
- `id` (UUID): Primary key
- `template` (FK): Reference to ReportTemplate
- `generated_by` (FK User): User who generated the report
- `parameters_used` (JSON): Parameters used for generation
- `file_path` (file): Generated report file
- `format` (choice): Report format (pdf/excel/csv)
- `status` (choice): Generation status (pending/generating/completed/failed)
- `error_message` (text): Error details if failed
- `created_at` (datetime): Creation timestamp
- `completed_at` (datetime): Completion timestamp

---

## Endpoints

### 1. Report Templates

#### List Templates
```
GET /reports/templates/
```

**Query Parameters:**
- `report_type` (optional): Filter by report type
- `is_active` (optional): Filter by active status (true/false)

**Response:**
```json
{
  "count": 5,
  "next": null,
  "previous": null,
  "results": [
    {
      "id": "uuid",
      "name": "Monthly Attendance Report",
      "report_type": "attendance",
      "report_type_display": "Attendance Report",
      "description": "Monthly attendance summary by section",
      "parameters": {"date_range": "monthly"},
      "is_active": true,
      "created_at": "2026-01-01T00:00:00Z",
      "updated_at": "2026-01-01T00:00:00Z"
    }
  ]
}
```

#### Create Template
```
POST /reports/templates/
```

**Request Body:**
```json
{
  "name": "Weekly Fee Collection",
  "report_type": "fee",
  "description": "Weekly fee collection summary",
  "parameters": {"period": "weekly"},
  "is_active": true
}
```

#### Get Template Details
```
GET /reports/templates/{id}/
```

#### Update Template
```
PUT /reports/templates/{id}/
PATCH /reports/templates/{id}/
```

#### Delete Template
```
DELETE /reports/templates/{id}/
```

---

### 2. Generated Reports

#### List Generated Reports
```
GET /reports/generated/
```

**Query Parameters:**
- `status` (optional): Filter by status
- `template` (optional): Filter by template ID

**Response:**
```json
{
  "count": 10,
  "results": [
    {
      "id": "uuid",
      "template": "uuid",
      "template_name": "Monthly Attendance Report",
      "generated_by": 1,
      "generated_by_username": "admin",
      "parameters_used": {"month": "2026-01"},
      "file_path": "/media/reports/2026/01/15/report.pdf",
      "format": "pdf",
      "format_display": "PDF",
      "status": "completed",
      "status_display": "Completed",
      "error_message": "",
      "created_at": "2026-01-15T10:30:00Z",
      "completed_at": "2026-01-15T10:31:00Z",
      "is_ready": true
    }
  ]
}
```

#### Create Report Generation Request
```
POST /reports/generated/
```

**Request Body:**
```json
{
  "template": "uuid",
  "format": "pdf",
  "parameters_used": {"month": "2026-01"}
}
```

---

### 3. Student Reports

#### Student List Report
```
GET /reports/student-reports/student_list/
```

**Query Parameters:**
- `status` (optional): Filter by student status
- `section` (optional): Filter by section ID
- `search` (optional): Search by name or admission number

**Response:**
```json
{
  "count": 50,
  "results": [
    {
      "admission_number": "SVP25001",
      "first_name": "John",
      "last_name": "Doe",
      "full_name": "John Doe",
      "date_of_birth": "2010-05-15",
      "gender": "male",
      "current_section": "Class 5A (2025-26)",
      "roll_number": "5A01",
      "email": "john.doe@example.com",
      "phone": "1234567890",
      "status": "active"
    }
  ]
}
```

#### Student Profile Report
```
GET /reports/student-reports/{student_id}/student_profile/
```

**Response:**
```json
{
  "student_info": {
    "admission_number": "SVP25001",
    "full_name": "John Doe",
    ...
  },
  "attendance_summary": {
    "total_days": 150,
    "present_days": 142,
    "absent_days": 8,
    "attendance_percentage": 94.67
  },
  "academic_summary": {
    "recent_exams": [
      {
        "exam": "Half Yearly - Mathematics - Class 5A",
        "subject": "Mathematics",
        "marks_obtained": 85.0,
        "max_marks": 100.0,
        "percentage": 85.0,
        "grade": "A",
        "is_absent": false
      }
    ]
  },
  "fee_summary": {
    "total_fee": 50000.0,
    "paid_amount": 30000.0,
    "balance_due": 20000.0,
    "pending_fees": 2
  }
}
```

#### Enrollment Summary
```
GET /reports/student-reports/enrollment_summary/
```

**Query Parameters:**
- `academic_year` (optional): Filter by academic year ID

**Response:**
```json
{
  "count": 15,
  "results": [
    {
      "grade": "Class 5 (2025-26)",
      "section": "A",
      "academic_year": "2025-26",
      "total_students": 35,
      "capacity": 40,
      "available_seats": 5
    }
  ]
}
```

---

### 4. Attendance Reports

#### Daily Attendance Report
```
GET /reports/attendance-reports/daily_report/
```

**Query Parameters:**
- `date` (optional): Date in YYYY-MM-DD format (default: today)
- `section` (optional): Filter by section ID

**Response:**
```json
{
  "date": "2026-01-15",
  "count": 35,
  "results": [
    {
      "student_name": "John Doe",
      "admission_number": "SVP25001",
      "section": "Class 5A (2025-26)",
      "date": "2026-01-15",
      "status": "present"
    }
  ]
}
```

#### Monthly Attendance Summary
```
GET /reports/attendance-reports/monthly_summary/
```

**Query Parameters:**
- `month` (optional): Month in YYYY-MM format (default: current month)
- `section` (optional): Filter by section ID

**Response:**
```json
{
  "month": "2026-01",
  "count": 35,
  "results": [
    {
      "student_name": "John Doe",
      "admission_number": "SVP25001",
      "section": "Class 5A (2025-26)",
      "total_days": 20,
      "present_days": 19,
      "absent_days": 1,
      "attendance_percentage": 95.0
    }
  ]
}
```

#### Student Attendance History
```
GET /reports/attendance-reports/{student_id}/student_attendance/
```

**Query Parameters:**
- `start_date` (optional): Start date in YYYY-MM-DD
- `end_date` (optional): End date in YYYY-MM-DD

#### Low Attendance Alerts
```
GET /reports/attendance-reports/low_attendance_alerts/
```

**Query Parameters:**
- `threshold` (optional): Percentage threshold (default: 75)
- `academic_year` (optional): Filter by academic year ID

**Response:**
```json
{
  "threshold": 75.0,
  "count": 5,
  "results": [
    {
      "student_name": "Jane Smith",
      "admission_number": "SVP25002",
      "section": "Class 5A (2025-26)",
      "total_days": 150,
      "present_days": 105,
      "absent_days": 45,
      "attendance_percentage": 70.0
    }
  ]
}
```

---

### 5. Fee Reports

#### Fee Collection Summary
```
GET /reports/fee-reports/collection_summary/
```

**Query Parameters:**
- `start_date` (optional): Start date in YYYY-MM-DD
- `end_date` (optional): End date in YYYY-MM-DD

**Response:**
```json
{
  "period": {
    "start_date": "2026-01-01",
    "end_date": "2026-01-31"
  },
  "summary": {
    "total_collection": 150000.0,
    "payment_count": 45,
    "by_payment_method": [
      {
        "payment_method": "cash",
        "total": 50000.0,
        "count": 20
      },
      {
        "payment_method": "online",
        "total": 100000.0,
        "count": 25
      }
    ]
  }
}
```

#### Pending Fees Report
```
GET /reports/fee-reports/pending_fees/
```

**Query Parameters:**
- `section` (optional): Filter by section ID
- `status` (optional): Filter by fee status

**Response:**
```json
{
  "count": 30,
  "results": [
    {
      "student_name": "John Doe",
      "admission_number": "SVP25001",
      "section": "Class 5A (2025-26)",
      "fee_category": "Tuition",
      "base_amount": 10000.0,
      "discount_amount": 1000.0,
      "late_fee_amount": 200.0,
      "final_amount": 9200.0,
      "paid_amount": 5000.0,
      "balance_due": 4200.0,
      "status": "partial",
      "due_date": "2026-01-10"
    }
  ]
}
```

#### Payment History
```
GET /reports/fee-reports/payment_history/
```

**Query Parameters:**
- `start_date` (optional): Start date
- `end_date` (optional): End date
- `student` (optional): Student ID
- `payment_method` (optional): Payment method

#### Fee Defaulters List
```
GET /reports/fee-reports/defaulters_list/
```

**Query Parameters:**
- `days_overdue` (optional): Minimum days overdue (default: 0)

**Response:**
```json
{
  "count": 10,
  "total_overdue_amount": 50000.0,
  "results": [
    {
      "student_name": "John Doe",
      "admission_number": "SVP25001",
      "section": "Class 5A (2025-26)",
      "fee_category": "Tuition",
      "balance_due": 9200.0,
      "due_date": "2025-12-10",
      "days_overdue": 36,
      ...
    }
  ]
}
```

---

### 6. Academic Reports

#### Exam Results Report
```
GET /reports/academic-reports/exam_results/
```

**Query Parameters:**
- `exam` (required): Exam ID
- `section` (optional): Filter by section ID

**Response:**
```json
{
  "count": 35,
  "results": [
    {
      "student_name": "John Doe",
      "admission_number": "SVP25001",
      "section": "Class 5A (2025-26)",
      "subject": "Mathematics",
      "exam_type": "Half Yearly",
      "marks_obtained": 85.0,
      "max_marks": 100.0,
      "percentage": 85.0,
      "grade": "A",
      "is_absent": false
    }
  ]
}
```

#### Student Progress Report
```
GET /reports/academic-reports/{student_id}/student_progress/
```

#### Subject Analysis
```
GET /reports/academic-reports/subject_analysis/
```

**Query Parameters:**
- `exam` (optional): Exam ID
- `section` (optional): Section ID
- `subject` (optional): Subject ID

**Response:**
```json
{
  "count": 5,
  "results": [
    {
      "exam__subject__name": "Mathematics",
      "total_students": 35,
      "average_percentage": 78.5,
      "highest_marks": 98.0,
      "lowest_marks": 45.0
    }
  ]
}
```

#### Grade Distribution
```
GET /reports/academic-reports/grade_distribution/
```

**Query Parameters:**
- `exam` (required): Exam ID
- `section` (optional): Section ID

**Response:**
```json
{
  "exam_id": "uuid",
  "total_students": 35,
  "distribution": [
    {"grade": "A+", "count": 5},
    {"grade": "A", "count": 10},
    {"grade": "B+", "count": 12},
    {"grade": "B", "count": 5},
    {"grade": "C", "count": 3}
  ]
}
```

---

### 7. Dashboard Statistics

#### Admin Dashboard
```
GET /reports/dashboard/admin_dashboard/
```

**Response:**
```json
{
  "total_students": 500,
  "active_students": 485,
  "total_staff": 50,
  "total_sections": 15,
  "today_attendance_percentage": 92.5,
  "monthly_fee_collection": 450000.0,
  "pending_fee_amount": 150000.0,
  "low_attendance_students": 12
}
```

#### Teacher Dashboard
```
GET /reports/dashboard/teacher_dashboard/
```

**Response:**
```json
{
  "teacher_name": "Mr. John Smith",
  "sections": [
    {
      "id": "uuid",
      "name": "Class 5A",
      "grade": "Class 5 (2025-26)",
      "total_students": 35,
      "is_class_teacher": true
    }
  ],
  "total_sections": 3
}
```

#### Quick Stats
```
GET /reports/dashboard/quick_stats/
```

**Response:**
```json
{
  "total_students": 485,
  "total_sections": 15,
  "total_staff": 50,
  "pending_fees_count": 120
}
```

---

## Usage Examples

### Example 1: Get Today's Attendance Report

```bash
curl -X GET "http://localhost:8000/reports/attendance-reports/daily_report/" \
  -H "Authorization: Bearer YOUR_ACCESS_TOKEN"
```

### Example 2: Get Pending Fees for a Specific Section

```bash
curl -X GET "http://localhost:8000/reports/fee-reports/pending_fees/?section=SECTION_UUID" \
  -H "Authorization: Bearer YOUR_ACCESS_TOKEN"
```

### Example 3: Get Admin Dashboard Statistics

```bash
curl -X GET "http://localhost:8000/reports/dashboard/admin_dashboard/" \
  -H "Authorization: Bearer YOUR_ACCESS_TOKEN"
```

### Example 4: Get Low Attendance Students

```bash
curl -X GET "http://localhost:8000/reports/attendance-reports/low_attendance_alerts/?threshold=80" \
  -H "Authorization: Bearer YOUR_ACCESS_TOKEN"
```

### Example 5: Get Student Profile with All Details

```bash
curl -X GET "http://localhost:8000/reports/student-reports/STUDENT_UUID/student_profile/" \
  -H "Authorization: Bearer YOUR_ACCESS_TOKEN"
```

---

## Error Responses

All endpoints return standard HTTP status codes and error messages:

### 400 Bad Request
```json
{
  "error": "exam parameter is required"
}
```

### 401 Unauthorized
```json
{
  "detail": "Authentication credentials were not provided."
}
```

### 404 Not Found
```json
{
  "error": "Student not found"
}
```

### 500 Internal Server Error
```json
{
  "detail": "Internal server error"
}
```

---

## Performance Considerations

1. **Aggregation Queries**: Most reports use database aggregation for better performance
2. **Select Related**: All queries use `select_related()` and `prefetch_related()` to minimize database hits
3. **Pagination**: List endpoints support pagination (20 items per page by default)
4. **Caching**: Consider implementing Redis caching for frequently accessed reports
5. **Async Generation**: For large reports, use the GeneratedReport model to track async generation

---

## Future Enhancements

1. **Export Functionality**: Add PDF/Excel export for all reports
2. **Scheduled Reports**: Automatic report generation and email delivery
3. **Custom Report Builder**: Allow users to create custom reports
4. **Data Visualization**: Add chart generation for visual reports
5. **Report Subscriptions**: Email alerts for specific report thresholds
