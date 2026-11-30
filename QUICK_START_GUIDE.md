# Quick Start Guide - Exam Management & Report Cards

## Prerequisites

Ensure you have:
- Server running: `pipenv run python manage.py runserver`
- Admin user created
- At least one student with marks entered

## Step-by-Step Usage

### Step 1: Get Authentication Token

```bash
# Login as admin
curl -X POST http://localhost:8000/api/auth/login/ \
  -H "Content-Type: application/json" \
  -d '{
    "username": "admin",
    "password": "admin123"
  }'
```

**Response:**
```json
{
  "access": "eyJ0eXAiOiJKV1QiLCJhbGc...",
  "refresh": "eyJ0eXAiOiJKV1QiLCJhbGc...",
  "user": {
    "id": 1,
    "username": "admin",
    "email": "admin@test.com"
  }
}
```

Save the `access` token for subsequent requests.

---

### Step 2: List All Sections

```bash
curl http://localhost:8000/api/academics/sections/ \
  -H "Authorization: Bearer YOUR_ACCESS_TOKEN"
```

**Response:**
```json
{
  "count": 1,
  "results": [
    {
      "id": "abc-123-def-456",
      "grade": {...},
      "name": "A",
      "full_name": "Class 5A",
      "current_strength": 40,
      ...
    }
  ]
}
```

Copy the section `id` for next steps.

---

### Step 3: List Exams for a Section

```bash
curl "http://localhost:8000/api/academics/exams/?section=abc-123-def-456" \
  -H "Authorization: Bearer YOUR_ACCESS_TOKEN"
```

**Response:**
```json
{
  "count": 6,
  "results": [
    {
      "id": "exam-123-uuid",
      "exam_type": {...},
      "subject": {...},
      "max_marks": "20.00",
      "is_published": false,
      "is_locked": false
    },
    ...
  ]
}
```

---

### Step 4: Publish All Exams for a Section

```bash
curl -X POST http://localhost:8000/api/academics/exams/bulk_publish/ \
  -H "Authorization: Bearer YOUR_ACCESS_TOKEN" \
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
  "exams": [...]
}
```

---

### Step 5: Get Class Analytics

```bash
curl "http://localhost:8000/api/academics/analytics/class/abc-123-def-456/" \
  -H "Authorization: Bearer YOUR_ACCESS_TOKEN"
```

**Response:**
```json
{
  "section": {
    "id": "abc-123-def-456",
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
    }
  ],
  "top_performers": [...]
}
```

---

### Step 6: Get Student List

```bash
curl "http://localhost:8000/api/academics/students/?current_section=abc-123-def-456" \
  -H "Authorization: Bearer YOUR_ACCESS_TOKEN"
```

**Response:**
```json
{
  "count": 40,
  "results": [
    {
      "id": "student-123-uuid",
      "admission_number": "SVP001",
      "roll_number": "001",
      "first_name": "John",
      "last_name": "Doe",
      "full_name": "John Doe",
      ...
    },
    ...
  ]
}
```

Copy a student `id` for next steps.

---

### Step 7: Get Student Report Card

```bash
curl http://localhost:8000/api/academics/report-cards/student-123-uuid/ \
  -H "Authorization: Bearer YOUR_ACCESS_TOKEN"
```

**Response:**
```json
{
  "student": {
    "id": "student-123-uuid",
    "name": "John Doe",
    "admission_number": "SVP001",
    "roll_number": "001",
    "class": "Class 5",
    "section": "A",
    "father_name": "Richard Doe",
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
    {
      "name": "Science",
      "code": "SCI",
      "exams": [...],
      "total_max": 120.0,
      "total_obtained": 98.0,
      "percentage": 81.67,
      "grade": "A"
    },
    {
      "name": "English",
      "code": "ENG",
      "exams": [...],
      "total_max": 120.0,
      "total_obtained": 102.0,
      "percentage": 85.0,
      "grade": "A"
    }
  ],
  "totals": {
    "obtained": 293.0,
    "max": 360.0,
    "percentage": 81.39,
    "grade": "A",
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

### Step 8: Download PDF Report Card

```bash
curl http://localhost:8000/api/academics/report-cards/student-123-uuid/pdf/ \
  -H "Authorization: Bearer YOUR_ACCESS_TOKEN" \
  -o report_card.pdf
```

This will download a PDF file named `report_card.pdf`.

**Open the PDF:**
```bash
open report_card.pdf  # macOS
xdg-open report_card.pdf  # Linux
start report_card.pdf  # Windows
```

---

### Step 9: Get Student Performance Trends

```bash
curl http://localhost:8000/api/academics/analytics/student/student-123-uuid/ \
  -H "Authorization: Bearer YOUR_ACCESS_TOKEN"
```

**Response:**
```json
{
  "student": {
    "id": "student-123-uuid",
    "name": "John Doe",
    "admission_number": "SVP001",
    "roll_number": "001",
    "class": "Class 5A"
  },
  "overall_performance": {
    "current_percentage": 81.39,
    "current_grade": "A",
    "current_rank": 3,
    "trend": "improving"
  },
  "exam_wise_performance": [
    {
      "exam_type": "Unit Test 1",
      "exam_type_code": "UT1",
      "percentage": 85.0,
      "grade": "A",
      "rank": 5,
      "total_obtained": 51.0,
      "total_max": 60.0,
      "date": "2025-06-20T10:30:00Z"
    },
    {
      "exam_type": "Half Yearly",
      "exam_type_code": "HY",
      "percentage": 80.67,
      "grade": "A",
      "rank": 3,
      "total_obtained": 242.0,
      "total_max": 300.0,
      "date": "2025-10-25T10:30:00Z"
    }
  ],
  "subject_wise_trends": [
    {
      "subject": "English",
      "exams": [
        {
          "exam_type": "UT1",
          "percentage": 90.0,
          "grade": "A+",
          "marks_obtained": 18.0,
          "max_marks": 20.0
        },
        {
          "exam_type": "HY",
          "percentage": 84.0,
          "grade": "A",
          "marks_obtained": 84.0,
          "max_marks": 100.0
        }
      ],
      "average": 85.0,
      "trend": "stable",
      "latest_percentage": 84.0
    },
    {
      "subject": "Science",
      "exams": [...],
      "average": 81.67,
      "trend": "improving",
      "latest_percentage": 82.0
    },
    {
      "subject": "Mathematics",
      "exams": [...],
      "average": 77.5,
      "trend": "declining",
      "latest_percentage": 75.0
    }
  ],
  "attendance_summary": {
    "percentage": 95.45,
    "working_days": 220,
    "present": 210
  },
  "strengths": ["English", "Science"],
  "needs_improvement": []
}
```

---

### Step 10: Parent Views Child's Marks

First, login as a parent:

```bash
curl -X POST http://localhost:8000/api/auth/login/ \
  -H "Content-Type: application/json" \
  -d '{
    "username": "parent1",
    "password": "parent123"
  }'
```

Then view marks:

```bash
curl http://localhost:8000/api/academics/marks/my_child/student-123-uuid/ \
  -H "Authorization: Bearer PARENT_ACCESS_TOKEN"
```

**Response:**
```json
{
  "student": {
    "id": "student-123-uuid",
    "name": "John Doe",
    "admission_number": "SVP001",
    "roll_number": "001",
    "class": "Class 5A"
  },
  "academic_year": "2025-26",
  "marks": [
    {
      "id": "mark-1-uuid",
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
      "remarks": "Excellent work!"
    },
    {
      "id": "mark-2-uuid",
      "exam_type": "Unit Test 1",
      "exam_type_code": "UT1",
      "subject": "Science",
      "subject_code": "SCI",
      "marks_obtained": 16.0,
      "max_marks": 20.0,
      "percentage": 80.0,
      "grade": "A",
      "is_absent": false,
      "exam_date": "2025-06-16",
      "remarks": ""
    },
    ...
  ],
  "total_exams": 6
}
```

---

### Step 11: Bulk Generate Report Cards

```bash
curl -X POST http://localhost:8000/api/academics/report-cards/bulk_generate/ \
  -H "Authorization: Bearer YOUR_ACCESS_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "section_id": "abc-123-def-456"
  }'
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
      "student_id": "student-1-uuid",
      "student_name": "John Doe",
      "admission_number": "SVP001",
      "roll_number": "001",
      "report_url": "/api/academics/report-cards/student-1-uuid/pdf/"
    },
    {
      "student_id": "student-2-uuid",
      "student_name": "Jane Smith",
      "admission_number": "SVP002",
      "roll_number": "002",
      "report_url": "/api/academics/report-cards/student-2-uuid/pdf/"
    },
    ...
  ]
}
```

You can then loop through the `reports` array and download each PDF:

```bash
for url in $(curl -s ... | jq -r '.reports[].report_url'); do
  curl "http://localhost:8000$url" \
    -H "Authorization: Bearer YOUR_ACCESS_TOKEN" \
    -o "report_$(basename $url).pdf"
done
```

---

## Common Use Cases

### Use Case 1: Publish Results After Entering Marks

1. Enter marks for all students (via admin panel or API)
2. Review marks for accuracy
3. Bulk publish all exams for the section:
   ```bash
   POST /api/academics/exams/bulk_publish/
   {"section_id": "..."}
   ```
4. Parents can now view results

### Use Case 2: Generate Report Cards at End of Term

1. Ensure all exams are published
2. Calculate exam results if not done:
   ```bash
   POST /api/academics/exam-results/calculate/
   {
     "section_id": "...",
     "exam_type_id": "...",
     "academic_year_id": "..."
   }
   ```
3. Bulk generate report cards:
   ```bash
   POST /api/academics/report-cards/bulk_generate/
   {"section_id": "..."}
   ```
4. Download PDFs for printing/distribution

### Use Case 3: Parent Checks Child's Progress

1. Parent logs in
2. Gets list of children:
   ```bash
   GET /api/academics/parents/my_children/
   ```
3. Views marks for a child:
   ```bash
   GET /api/academics/marks/my_child/{student_id}/
   ```
4. Views performance trends:
   ```bash
   GET /api/academics/analytics/student/{student_id}/
   ```
5. Downloads report card:
   ```bash
   GET /api/academics/report-cards/{student_id}/pdf/
   ```

### Use Case 4: Principal Reviews Class Performance

1. Admin/Principal logs in
2. Views class analytics:
   ```bash
   GET /api/academics/analytics/class/{section_id}/
   ```
3. Identifies top performers and struggling students
4. Filters by specific exam type for detailed analysis:
   ```bash
   GET /api/academics/analytics/class/{section_id}/?exam_type_id=...
   ```

---

## Error Handling

### 401 Unauthorized
```json
{
  "detail": "Authentication credentials were not provided."
}
```
**Solution:** Include valid JWT token in Authorization header.

### 403 Forbidden
```json
{
  "error": "You do not have permission to view this report card"
}
```
**Solution:** Ensure user has permission (parent viewing own child, admin viewing all).

### 404 Not Found
```json
{
  "error": "Student not found"
}
```
**Solution:** Check that the student ID is correct and student exists.

### 400 Bad Request
```json
{
  "error": "section_id is required"
}
```
**Solution:** Include required fields in request body.

---

## Tips and Best Practices

1. **Always publish exams before generating report cards** - Unpublished exam marks won't appear.

2. **Use bulk operations** for efficiency - Don't publish exams one by one when you can bulk publish.

3. **Cache report card data** - Report card data doesn't change often, consider caching on frontend.

4. **Download PDFs asynchronously** - For large batches, implement async downloads to avoid timeouts.

5. **Monitor permissions** - Always test with different user types (admin, parent, student) to ensure proper access control.

6. **Validate data before publishing** - Once published, parents can see results immediately.

---

## Troubleshooting

### Problem: Report card shows no subjects
**Cause:** Exams not published or no marks entered
**Solution:** Publish exams and ensure marks are entered with status='submitted'

### Problem: PDF generation fails
**Cause:** Missing student data or invalid characters
**Solution:** Check student has all required fields (name, admission number, etc.)

### Problem: Parent can't view child's marks
**Cause:** Parent-student relationship not established
**Solution:** Create StudentParent record linking parent to student

### Problem: Analytics show 0 students
**Cause:** No active students in section
**Solution:** Check students have current_section set and status='active'

---

## Next Steps

See **EXAM_REPORT_API.md** for complete API documentation.

See **IMPLEMENTATION_SUMMARY.md** for technical details and architecture.
