# Exam Management & Report Card API Documentation

This document describes the newly implemented API endpoints for Exam Management and Report Card generation.

## Table of Contents

1. [Exam Publishing Endpoints](#exam-publishing-endpoints)
2. [Parent Marks View Endpoints](#parent-marks-view-endpoints)
3. [Report Card Endpoints](#report-card-endpoints)
4. [Analytics Endpoints](#analytics-endpoints)
5. [Testing](#testing)

---

## Exam Publishing Endpoints

### 1. Publish Single Exam Results

**Endpoint:** `POST /api/academics/exams/{exam_id}/publish/`

**Description:** Publishes exam results, making them visible to students and parents.

**Permissions:** Admin/Staff only

**Request:**
```bash
POST /api/academics/exams/8552f7fa-1e20-4e71-a5ea-bf7047efa167/publish/
Authorization: Bearer <token>
```

**Response:**
```json
{
    "message": "Exam results published successfully",
    "exam_id": "8552f7fa-1e20-4e71-a5ea-bf7047efa167",
    "exam_name": "Unit Test 1 - Mathematics - Class 5A",
    "is_published": true
}
```

---

### 2. Bulk Publish Exams by Section

**Endpoint:** `POST /api/academics/exams/bulk_publish/`

**Description:** Publishes all exams for a specific section, optionally filtered by exam type and academic year.

**Permissions:** Admin/Staff only

**Request Body:**
```json
{
    "section_id": "uuid",
    "exam_type_id": "uuid",  // optional
    "academic_year_id": "uuid"  // optional, defaults to current year
}
```

**Example Request:**
```bash
curl -X POST http://localhost:8000/api/academics/exams/bulk_publish/ \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{
    "section_id": "abc-123-def-456"
  }'
```

**Response:**
```json
{
    "message": "Successfully published 6 exams for section Class 5A",
    "section": {
        "id": "abc-123-def-456",
        "name": "Class 5A"
    },
    "count": 6,
    "exams": [
        {
            "id": "...",
            "name": "Unit Test 1 - Mathematics - Class 5A",
            "exam_type__name": "Unit Test 1",
            "subject__name": "Mathematics"
        },
        ...
    ]
}
```

---

## Parent Marks View Endpoints

### 3. View Child's Marks (Parent)

**Endpoint:** `GET /api/academics/marks/my_child/{student_id}/`

**Description:** Allows parents to view their child's published marks. Parents can only access marks for their own children.

**Permissions:**
- Parent (own children only)
- Admin/Staff (all students)

**Request:**
```bash
GET /api/academics/marks/my_child/student-123-uuid/
Authorization: Bearer <parent_token>
```

**Response:**
```json
{
    "student": {
        "id": "student-123-uuid",
        "name": "Test Student",
        "admission_number": "SVP001",
        "roll_number": "001",
        "class": "Class 5A"
    },
    "academic_year": "2025-26",
    "marks": [
        {
            "id": "mark-123-uuid",
            "exam_type": "Unit Test 1",
            "exam_type_code": "UT1",
            "subject": "Mathematics",
            "subject_code": "MATH",
            "marks_obtained": 18.0,
            "max_marks": 20.0,
            "percentage": 90.0,
            "grade": "A+",
            "is_absent": false,
            "exam_date": "2025-06-15",
            "remarks": "Excellent work"
        },
        ...
    ],
    "total_exams": 6
}
```

---

## Report Card Endpoints

### 4. Get Report Card Data

**Endpoint:** `GET /api/academics/report-cards/{student_id}/`

**Description:** Retrieves comprehensive report card data for a student, including all exam results, subject-wise performance, attendance, and overall statistics.

**Permissions:**
- Parent (own children only)
- Admin/Staff (all students)
- Student (own data only)

**Request:**
```bash
GET /api/academics/report-cards/student-123-uuid/
Authorization: Bearer <token>
```

**Response:**
```json
{
    "student": {
        "id": "student-123-uuid",
        "name": "Test Student",
        "admission_number": "SVP001",
        "roll_number": "001",
        "class": "Class 5",
        "section": "A",
        "photo_url": "http://example.com/media/students/photo.jpg",
        "father_name": "Test Father",
        "date_of_birth": "2015-01-01",
        "blood_group": "A+"
    },
    "academic_year": "2025-26",
    "subjects": [
        {
            "name": "Mathematics",
            "code": "MATH",
            "exams": [
                {
                    "type": "UT1",
                    "type_name": "Unit Test 1",
                    "marks_obtained": 18.0,
                    "max_marks": 20.0,
                    "is_absent": false,
                    "grade": "A+",
                    "percentage": 90.0,
                    "exam_date": "2025-06-15"
                },
                {
                    "type": "HY",
                    "type_name": "Half Yearly",
                    "marks_obtained": 75.0,
                    "max_marks": 100.0,
                    "is_absent": false,
                    "grade": "A",
                    "percentage": 75.0,
                    "exam_date": "2025-10-20"
                }
            ],
            "total_max": 120.0,
            "total_obtained": 93.0,
            "percentage": 77.5,
            "grade": "B+"
        },
        ...
    ],
    "totals": {
        "obtained": 450.0,
        "max": 500.0,
        "percentage": 90.0,
        "grade": "A+",
        "rank": 3
    },
    "attendance": {
        "working_days": 220,
        "present": 210,
        "percentage": 95.45
    },
    "remarks": {
        "class_teacher": "",
        "principal": ""
    }
}
```

---

### 5. Generate PDF Report Card

**Endpoint:** `GET /api/academics/report-cards/{student_id}/pdf/`

**Description:** Generates and downloads a PDF report card for a student.

**Permissions:** Same as report card data endpoint

**Request:**
```bash
GET /api/academics/report-cards/student-123-uuid/pdf/
Authorization: Bearer <token>
```

**Response:** Binary PDF file

**Headers:**
```
Content-Type: application/pdf
Content-Disposition: attachment; filename="report_card_SVP001_2025-26.pdf"
```

---

### 6. Bulk Generate Report Cards

**Endpoint:** `POST /api/academics/report-cards/bulk_generate/`

**Description:** Generates report card information for all students in a section.

**Permissions:** Admin/Staff only

**Request Body:**
```json
{
    "section_id": "uuid",
    "academic_year_id": "uuid",  // optional, defaults to current year
    "generate_zip": true  // optional, future enhancement
}
```

**Response:**
```json
{
    "message": "Report cards ready for 40 students",
    "section": "Class 5A",
    "academic_year": "2025-26",
    "count": 40,
    "reports": [
        {
            "student_id": "...",
            "student_name": "Student 1",
            "admission_number": "SVP001",
            "roll_number": "001",
            "report_url": "/api/academics/report-cards/.../pdf/"
        },
        ...
    ]
}
```

---

## Analytics Endpoints

### 7. Class Analytics

**Endpoint:** `GET /api/academics/analytics/class/{section_id}/`

**Description:** Provides comprehensive analytics for a class/section including performance statistics, grade distribution, subject-wise performance, and top performers.

**Permissions:** Admin/Staff only

**Query Parameters:**
- `exam_type_id` (optional): Filter by specific exam type
- `academic_year_id` (optional): Filter by academic year (defaults to current)

**Request:**
```bash
GET /api/academics/analytics/class/section-123-uuid/?exam_type_id=exam-type-uuid
Authorization: Bearer <token>
```

**Response:**
```json
{
    "section": {
        "id": "section-123-uuid",
        "name": "Class 5A",
        "grade": "Class 5",
        "academic_year": "2025-26"
    },
    "statistics": {
        "total_students": 40,
        "average_percentage": 75.5,
        "pass_rate": 92.5,
        "highest_percentage": 98.0,
        "lowest_percentage": 45.0
    },
    "grade_distribution": {
        "A+": 5,
        "A": 10,
        "B+": 12,
        "B": 8,
        "C": 3,
        "D": 2,
        "F": 0
    },
    "subject_wise_performance": [
        {
            "subject": "Mathematics",
            "code": "MATH",
            "average": 78.5,
            "highest": 98.0,
            "lowest": 45.0,
            "total_submissions": 40
        },
        ...
    ],
    "top_performers": [
        {
            "student_id": "...",
            "student_name": "Top Student",
            "roll_number": "001",
            "percentage": 98.0,
            "grade": "A+",
            "rank": 1
        },
        ...
    ]
}
```

---

### 8. Student Performance Trends

**Endpoint:** `GET /api/academics/analytics/student/{student_id}/`

**Description:** Provides detailed performance trends and analytics for an individual student, including exam-wise performance, subject trends, strengths, and areas needing improvement.

**Permissions:**
- Parent (own children only)
- Admin/Staff (all students)
- Student (own data only)

**Request:**
```bash
GET /api/academics/analytics/student/student-123-uuid/
Authorization: Bearer <token>
```

**Response:**
```json
{
    "student": {
        "id": "student-123-uuid",
        "name": "Test Student",
        "admission_number": "SVP001",
        "roll_number": "001",
        "class": "Class 5A",
        "photo_url": "..."
    },
    "overall_performance": {
        "current_percentage": 85.5,
        "current_grade": "A",
        "current_rank": 5,
        "trend": "improving"  // improving, declining, stable
    },
    "exam_wise_performance": [
        {
            "exam_type": "Unit Test 1",
            "exam_type_code": "UT1",
            "percentage": 82.0,
            "grade": "A",
            "rank": 7,
            "total_obtained": 82.0,
            "total_max": 100.0,
            "date": "2025-06-20T10:30:00Z"
        },
        ...
    ],
    "subject_wise_trends": [
        {
            "subject": "Mathematics",
            "exams": [
                {
                    "exam_type": "UT1",
                    "percentage": 90.0,
                    "grade": "A+",
                    "marks_obtained": 18.0,
                    "max_marks": 20.0
                },
                ...
            ],
            "average": 85.5,
            "trend": "improving",
            "latest_percentage": 90.0
        },
        ...
    ],
    "attendance_summary": {
        "percentage": 95.5,
        "working_days": 200,
        "present": 191
    },
    "strengths": ["Mathematics", "Science"],
    "needs_improvement": ["History"]
}
```

---

## Testing

### Running Tests

Run all report card and analytics tests:

```bash
cd /Users/ashitrai/Development/study/personal/school-website/kaksha-api
pipenv run pytest tests/integration/test_report_cards.py -v
```

Run specific test classes:

```bash
# Test exam publishing
pipenv run pytest tests/integration/test_report_cards.py::TestExamPublishEndpoints -v

# Test parent marks view
pipenv run pytest tests/integration/test_report_cards.py::TestParentMarksView -v

# Test report cards
pipenv run pytest tests/integration/test_report_cards.py::TestReportCardEndpoints -v

# Test analytics
pipenv run pytest tests/integration/test_report_cards.py::TestAnalyticsEndpoints -v

# Test permissions
pipenv run pytest tests/integration/test_report_cards.py::TestPermissions -v
```

### Manual Testing with cURL

#### 1. Publish Exam (requires admin token)

```bash
curl -X POST http://localhost:8000/api/academics/exams/{exam_id}/publish/ \
  -H "Authorization: Bearer YOUR_ADMIN_TOKEN"
```

#### 2. Bulk Publish Exams

```bash
curl -X POST http://localhost:8000/api/academics/exams/bulk_publish/ \
  -H "Authorization: Bearer YOUR_ADMIN_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"section_id": "SECTION_UUID"}'
```

#### 3. Get Report Card

```bash
curl http://localhost:8000/api/academics/report-cards/STUDENT_UUID/ \
  -H "Authorization: Bearer YOUR_TOKEN"
```

#### 4. Download PDF Report Card

```bash
curl http://localhost:8000/api/academics/report-cards/STUDENT_UUID/pdf/ \
  -H "Authorization: Bearer YOUR_TOKEN" \
  -o report_card.pdf
```

#### 5. Get Class Analytics

```bash
curl http://localhost:8000/api/academics/analytics/class/SECTION_UUID/ \
  -H "Authorization: Bearer YOUR_ADMIN_TOKEN"
```

#### 6. Get Student Performance Trends

```bash
curl http://localhost:8000/api/academics/analytics/student/STUDENT_UUID/ \
  -H "Authorization: Bearer YOUR_TOKEN"
```

#### 7. Parent Views Child's Marks

```bash
curl http://localhost:8000/api/academics/marks/my_child/STUDENT_UUID/ \
  -H "Authorization: Bearer YOUR_PARENT_TOKEN"
```

---

## Implementation Files

The implementation consists of the following files:

1. **`academics/views_report_cards.py`** - Contains all ViewSets for report cards, analytics, and parent marks
   - `ReportCardViewSet` - Report card data and PDF generation
   - `AnalyticsViewSet` - Class and student analytics
   - `ParentMarksViewSet` - Parent viewing child's marks

2. **`academics/views.py`** - Enhanced ExamViewSet with:
   - `publish()` action - Publish single exam
   - `bulk_publish()` action - Bulk publish by section

3. **`academics/urls.py`** - URL routing for all endpoints

4. **`tests/integration/test_report_cards.py`** - Comprehensive test suite

---

## Features Implemented

✅ POST /academics/exams/{id}/publish/ - Publish exam results
✅ POST /academics/exams/bulk_publish/ - Bulk publish by section
✅ GET /academics/marks/my_child/{student_id}/ - Parent views child's marks
✅ GET /academics/report-cards/{student_id}/ - Get report card data
✅ GET /academics/report-cards/{student_id}/pdf/ - Generate PDF report card
✅ POST /academics/report-cards/bulk_generate/ - Generate for entire section
✅ GET /academics/analytics/class/{section_id}/ - Class analytics
✅ GET /academics/analytics/student/{student_id}/ - Student performance trends

## Additional Features

- **PDF Generation:** Using ReportLab library (already installed)
- **Permission Controls:** Parent can only view their own children's data
- **Grade Calculation:** Automatic grade calculation based on grading scale
- **Performance Trends:** Identifies improving/declining/stable trends
- **Strengths & Weaknesses:** Automatically identifies subjects where student excels or needs improvement
- **Attendance Integration:** Includes attendance data in report cards
- **Rank Calculation:** Shows class rank when available
- **Subject-wise Analysis:** Detailed subject performance breakdown

## Future Enhancements

- 🔔 **Parent Notifications:** Firebase/Email notifications when results are published
- 📦 **ZIP Download:** Download all section report cards as ZIP file
- 🔐 **QR Code Verification:** Add QR codes to PDFs for authenticity verification
- 📊 **More Analytics:** Grade-level comparison, year-over-year trends
- 🎨 **Custom PDF Templates:** Allow schools to customize report card templates
- 📱 **Mobile App Integration:** APIs ready for mobile app consumption
