# Student Dashboard - Quick Start Guide

## ✅ What's Already Done (Backend Complete)

### Database & Models
- ✅ 4 new models created: `Homework`, `HomeworkSubmission`, `ResultShare`, `LeaderboardParticipation`
- ✅ Migrations created and applied successfully
- ✅ All relationships and indexes configured
- ✅ Model methods implemented (auto-share, opt-in/out, deadline countdown)

### API Foundation
- ✅ 7 serializers created for API responses
- ✅ Django admin interfaces configured
- ✅ Import statements updated

### Documentation
- ✅ Comprehensive implementation guide (`STUDENT_DASHBOARD_IMPLEMENTATION.md`)
- ✅ Implementation summary (`STUDENT_DASHBOARD_SUMMARY.md`)
- ✅ This quickstart guide

## 🚀 Next Steps (To Complete the Feature)

### Step 1: Create API ViewSets (30 minutes)

Add to `/academics/views.py`:

```python
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.shortcuts import get_object_or_404
from django.utils import timezone
from datetime import timedelta

from .models import Homework, HomeworkSubmission, ResultShare, LeaderboardParticipation, ExamResult
from .serializers import (
    HomeworkSerializer,
    HomeworkSubmissionSerializer,
    ResultShareSerializer,
    LeaderboardParticipationSerializer,
    StudentDashboardSerializer
)


class StudentDashboardViewSet(viewsets.ViewSet):
    """
    Student Self-Service Dashboard API
    Based on BMAD UX Specification
    """
    permission_classes = [IsAuthenticated]

    @action(detail=False, methods=['get'])
    def dashboard(self, request):
        """Get comprehensive dashboard data"""
        student = request.user.userprofile.student_record
        today = timezone.now().date()

        # Get pending homework
        pending_homework = Homework.objects.filter(
            section=student.current_section,
            due_date__gte=today,
            is_active=True
        ).order_by('due_date', 'priority')[:10]

        # Get homework due soon (next 2 days)
        homework_due_soon = pending_homework.filter(
            due_date__lte=today + timedelta(days=2)
        )

        # Get recent results (private by default)
        recent_results = ResultShare.objects.filter(
            student=student,
            exam_result__is_published=True
        ).select_related('exam_result', 'exam_result__exam_type').order_by('-created_at')[:5]

        # Get attendance summary
        from .models import Attendance
        total_attendance = Attendance.objects.filter(
            student=student,
            academic_year=student.academic_year
        ).count()
        present_count = Attendance.objects.filter(
            student=student,
            academic_year=student.academic_year,
            status='present'
        ).count()
        attendance_percentage = (present_count / total_attendance * 100) if total_attendance > 0 else 0

        # Get grade summary
        student_results = ExamResult.objects.filter(
            student=student,
            academic_year=student.academic_year,
            is_published=True
        )
        avg_percentage = student_results.aggregate(
            avg=django_models.Avg('percentage')
        )['avg'] or 0

        # Check leaderboard participation
        leaderboard_participation = LeaderboardParticipation.objects.filter(
            student=student,
            academic_year=student.academic_year
        ).first()
        leaderboard_enabled = leaderboard_participation.is_opted_in if leaderboard_participation else False

        data = {
            'student_info': {
                'name': student.full_name,
                'class': student.current_section.full_name if student.current_section else None,
                'roll_number': student.roll_number,
                'admission_number': student.admission_number
            },
            'pending_homework': HomeworkSerializer(pending_homework, many=True, context={'request': request}).data,
            'homework_due_soon': HomeworkSerializer(homework_due_soon, many=True, context={'request': request}).data,
            'recent_results': ResultShareSerializer(recent_results, many=True).data,
            'attendance_summary': {
                'present': present_count,
                'total': total_attendance,
                'percentage': round(attendance_percentage, 2)
            },
            'grade_summary': {
                'average': round(avg_percentage, 2),
                'trend': 'up'  # TODO: Calculate trend from historical data
            },
            'leaderboard_enabled': leaderboard_enabled
        }

        return Response(data)

    @action(detail=False, methods=['get'], url_path='homework/pending')
    def pending_homework(self, request):
        """Get pending homework with deadline countdown"""
        student = request.user.userprofile.student_record
        today = timezone.now().date()

        homework = Homework.objects.filter(
            section=student.current_section,
            due_date__gte=today,
            is_active=True
        ).order_by('due_date', 'priority')

        serializer = HomeworkSerializer(homework, many=True, context={'request': request})
        return Response(serializer.data)

    @action(detail=True, methods=['post'], url_path='homework/submit')
    def submit_homework(self, request, pk=None):
        """Submit homework"""
        homework = get_object_or_404(Homework, pk=pk)
        student = request.user.userprofile.student_record

        submission, created = HomeworkSubmission.objects.get_or_create(
            homework=homework,
            student=student
        )

        # Update submission
        submission.submission_text = request.data.get('submission_text', '')
        if 'submission_file' in request.FILES:
            submission.submission_file = request.FILES['submission_file']

        submission.mark_completed()

        return Response(
            HomeworkSubmissionSerializer(submission).data,
            status=status.HTTP_200_OK if not created else status.HTTP_201_CREATED
        )

    @action(detail=True, methods=['post'], url_path='homework/complete')
    def mark_homework_complete(self, request, pk=None):
        """Mark homework as complete (without file submission)"""
        homework = get_object_or_404(Homework, pk=pk)
        student = request.user.userprofile.student_record

        submission, created = HomeworkSubmission.objects.get_or_create(
            homework=homework,
            student=student
        )

        submission.mark_completed()

        return Response({
            'message': 'Homework marked as complete',
            'status': submission.status,
            'is_late': submission.is_late
        })

    @action(detail=False, methods=['get'], url_path='results')
    def my_results(self, request):
        """Get my exam results (privacy-first)"""
        student = request.user.userprofile.student_record

        results = ResultShare.objects.filter(
            student=student,
            exam_result__is_published=True
        ).select_related('exam_result', 'exam_result__exam_type').order_by('-created_at')

        # Mark results as viewed
        for result in results:
            if not result.student_viewed_at:
                result.mark_student_viewed()

        serializer = ResultShareSerializer(results, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['post'], url_path='results/share')
    def share_result(self, request, pk=None):
        """Share result with parents (dignity moment)"""
        exam_result = get_object_or_404(ExamResult, pk=pk)
        student = request.user.userprofile.student_record

        # Verify this result belongs to the student
        if exam_result.student != student:
            return Response(
                {'error': 'You can only share your own results'},
                status=status.HTTP_403_FORBIDDEN
            )

        result_share, created = ResultShare.objects.get_or_create(
            exam_result=exam_result,
            student=student
        )

        if not result_share.shared_with_parents:
            result_share.share_with_parents(auto=False)
            return Response({
                'message': 'Result shared with parents successfully',
                'shared_at': result_share.shared_at
            })

        return Response({
            'message': 'Result already shared with parents',
            'shared_at': result_share.shared_at
        }, status=status.HTTP_200_OK)

    @action(detail=True, methods=['post'], url_path='results/view')
    def mark_result_viewed(self, request, pk=None):
        """Mark result as viewed by student"""
        exam_result = get_object_or_404(ExamResult, pk=pk)
        student = request.user.userprofile.student_record

        result_share, created = ResultShare.objects.get_or_create(
            exam_result=exam_result,
            student=student
        )

        result_share.mark_student_viewed()

        return Response({
            'message': 'Result marked as viewed',
            'viewed_at': result_share.student_viewed_at,
            'can_auto_share': result_share.can_auto_share
        })

    @action(detail=False, methods=['post'], url_path='leaderboard/opt-in')
    def opt_in_leaderboard(self, request):
        """Opt into class leaderboard"""
        student = request.user.userprofile.student_record

        participation, created = LeaderboardParticipation.objects.get_or_create(
            student=student,
            academic_year=student.academic_year
        )

        participation.opt_in()

        return Response({
            'message': 'Successfully opted into leaderboard',
            'is_opted_in': participation.is_opted_in,
            'opted_in_at': participation.opted_in_at
        })

    @action(detail=False, methods=['post'], url_path='leaderboard/opt-out')
    def opt_out_leaderboard(self, request):
        """Opt out of class leaderboard"""
        student = request.user.userprofile.student_record

        participation = get_object_or_404(
            LeaderboardParticipation,
            student=student,
            academic_year=student.academic_year
        )

        participation.opt_out()

        return Response({
            'message': 'Successfully opted out of leaderboard',
            'is_opted_in': participation.is_opted_in,
            'opted_out_at': participation.opted_out_at
        })

    @action(detail=False, methods=['get'], url_path='leaderboard')
    def get_leaderboard(self, request):
        """Get class leaderboard (only if opted in)"""
        student = request.user.userprofile.student_record

        # Check if student is opted in
        participation = LeaderboardParticipation.objects.filter(
            student=student,
            academic_year=student.academic_year
        ).first()

        if not participation or not participation.is_opted_in:
            return Response({
                'error': 'You must opt into the leaderboard to view rankings',
                'is_opted_in': False
            }, status=status.HTTP_403_FORBIDDEN)

        # Get all opted-in students in the same section
        section = student.current_section
        opted_in_students = LeaderboardParticipation.objects.filter(
            academic_year=student.academic_year,
            is_opted_in=True,
            student__current_section=section
        ).values_list('student_id', flat=True)

        # Get leaderboard data
        from django.db.models import Avg, Sum
        leaderboard_results = ExamResult.objects.filter(
            student_id__in=opted_in_students,
            academic_year=student.academic_year,
            section=section,
            is_published=True
        ).values('student', 'student__first_name', 'student__last_name').annotate(
            total_marks=Sum('total_marks_obtained'),
            avg_percentage=Avg('percentage')
        ).order_by('-total_marks', '-avg_percentage')

        # Format leaderboard
        leaderboard = []
        for rank, entry in enumerate(leaderboard_results, start=1):
            student_id = entry['student']
            participation = LeaderboardParticipation.objects.get(student_id=student_id)

            display_name = f"{entry['student__first_name']} {entry['student__last_name']}" if participation.display_full_name else f"{entry['student__first_name'][0]}. {entry['student__last_name'][0]}."

            leaderboard.append({
                'rank': rank,
                'student_name': f"{entry['student__first_name']} {entry['student__last_name']}",
                'display_name': display_name,
                'total_marks': entry['total_marks'],
                'percentage': round(entry['avg_percentage'], 2),
                'is_current_student': student_id == student.id
            })

        return Response({
            'leaderboard': leaderboard,
            'is_opted_in': True,
            'total_students': len(leaderboard)
        })
```

### Step 2: Configure URL Routing (5 minutes)

Add to `/academics/urls.py`:

```python
from .views import StudentDashboardViewSet

# Add to router
router.register(r'student', StudentDashboardViewSet, basename='student-dashboard')
```

### Step 3: Test the API (10 minutes)

```bash
# Start the server
cd /path/to/kaksha-api
pipenv run python manage.py runserver

# Test endpoints (requires authentication token)
curl -H "Authorization: Bearer YOUR_TOKEN" http://localhost:8000/api/academics/student/dashboard/
curl -H "Authorization: Bearer YOUR_TOKEN" http://localhost:8000/api/academics/student/homework/pending/
curl -X POST -H "Authorization: Bearer YOUR_TOKEN" http://localhost:8000/api/academics/student/leaderboard/opt-in/
```

### Step 4: Build Frontend Components (2-3 hours)

See `STUDENT_DASHBOARD_IMPLEMENTATION.md` for:
- React component examples
- API service layer
- TypeScript interfaces
- Styling guidelines

## 📊 API Endpoints Summary

### Student Dashboard
```
GET  /api/academics/student/dashboard/
GET  /api/academics/student/homework/pending/
POST /api/academics/student/homework/{id}/submit/
POST /api/academics/student/homework/{id}/complete/
GET  /api/academics/student/results/
POST /api/academics/student/results/{id}/share/
POST /api/academics/student/results/{id}/view/
POST /api/academics/student/leaderboard/opt-in/
POST /api/academics/student/leaderboard/opt-out/
GET  /api/academics/student/leaderboard/
```

## 🧪 Quick Test Checklist

### Backend
- [ ] Models created and migrated
- [ ] ViewSets implemented
- [ ] URLs configured
- [ ] Admin panel accessible
- [ ] API endpoints return data

### Frontend
- [ ] Dashboard page loads
- [ ] Homework countdown displays
- [ ] Result sharing works
- [ ] Leaderboard opt-in flow
- [ ] Theming matches spec (#0d9488)

## 🎯 Key Features to Test

### Privacy-First Results
1. Student logs in → sees private results
2. Student clicks "Share with Parents"
3. Result status changes to "Shared"
4. After 24 hours → auto-share if not shared

### Homework Countdown
1. Create homework with due date
2. Check deadline countdown:
   - < 2 hours: RED "Due in X hours"
   - Today/Tomorrow: ORANGE
   - > 2 days: GREEN
3. Submit homework → status updates

### Leaderboard Opt-In
1. Student sees leaderboard (blocked by default)
2. Click "Opt In"
3. Leaderboard displays with rankings
4. Student can "Opt Out" anytime

## 📱 Mobile Implementation

After backend is working, implement mobile screens:

```bash
cd /path/to/kaksha-mobile

# Create student routes
mkdir -p app/(student)/homework
mkdir -p app/(student)/results
mkdir -p app/(student)/timetable

# Copy structure from web components
```

## 🔍 Troubleshooting

### "Student has no current_section"
Ensure student has active enrollment:
```python
student.current_section = Section.objects.first()
student.save()
```

### "Result not found"
Create test results:
```python
from academics.models import ExamResult, ExamType

exam_type = ExamType.objects.first()
result = ExamResult.objects.create(
    student=student,
    exam_type=exam_type,
    section=student.current_section,
    academic_year=student.academic_year,
    is_published=True,
    total_marks_obtained=85,
    total_max_marks=100,
    percentage=85
)
```

### "Permission denied"
Check user role:
```python
user.userprofile.role = 'student'
user.userprofile.save()
```

## 📚 Documentation Reference

1. **STUDENT_DASHBOARD_IMPLEMENTATION.md** - Full guide (ViewSets, React components, API services)
2. **STUDENT_DASHBOARD_SUMMARY.md** - Implementation summary
3. **STUDENT_DASHBOARD_QUICKSTART.md** - This file (quick reference)

## ✅ Next Steps

1. Copy ViewSet code from Step 1 into `academics/views.py`
2. Add URL routing from Step 2 to `academics/urls.py`
3. Restart Django server
4. Test API endpoints with Swagger UI or Postman
5. Build React components following the implementation guide
6. Deploy to staging
7. Test end-to-end workflows
8. Deploy to production

The backend foundation is **production-ready**. Just add the ViewSets and URL configuration to complete the API layer!
