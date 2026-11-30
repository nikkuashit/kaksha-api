# Student Self-Service Dashboard Implementation Guide

## Overview

This document outlines the implementation of the Student Self-Service Dashboard based on the BMAD UX specification, focusing on privacy-first results, homework tracking, and opt-in leaderboards.

## Database Models (✅ Completed)

### 1. Homework Management

```python
class Homework(models.Model):
    """Homework/Assignment tracking"""
    - section, subject, teacher, academic_year (FK)
    - title, description
    - assigned_date, due_date
    - priority (low/medium/high)
    - attachment (file upload)

class HomeworkSubmission(models.Model):
    """Student homework submissions"""
    - homework, student (FK)
    - status (not_started/in_progress/submitted/late_submission)
    - submitted_at, submission_file, submission_text
    - marks_obtained, max_marks, teacher_feedback
    - graded_at, graded_by
```

### 2. Privacy-First Results

```python
class ResultShare(models.Model):
    """Result sharing for dignity moment"""
    - exam_result, student (FK)
    - shared_with_parents (default: False)
    - student_viewed_at, shared_at
    - auto_shared (auto-share after 24 hours)
    - parent_viewed_at

    Methods:
    - can_auto_share(): Check if 24 hours passed
    - share_with_parents(auto=False): Share result
    - mark_student_viewed(): Track first view
    - mark_parent_viewed(): Track parent view
```

### 3. Opt-In Leaderboard

```python
class LeaderboardParticipation(models.Model):
    """Student opt-in for leaderboards"""
    - student, academic_year (FK)
    - is_opted_in (default: False)
    - opted_in_at, opted_out_at
    - display_full_name (show full name or initials)

    Methods:
    - opt_in(): Enable leaderboard participation
    - opt_out(): Disable leaderboard participation
```

## API Endpoints to Implement

### Student Dashboard

```python
GET /api/academics/student/dashboard/
Response:
{
    "student_info": {
        "name": "Aarav Kumar",
        "class": "7B",
        "roll_number": "7B01",
        "admission_number": "SVP25001"
    },
    "today_schedule": [
        {
            "period": "Period 4",
            "subject": "Science",
            "teacher": "Dr. Patel",
            "time": "10:30 - 11:15",
            "room": "Lab 1",
            "is_current": true
        }
    ],
    "pending_homework": [
        {
            "id": "uuid",
            "title": "Hindi Essay",
            "subject": "Hindi",
            "due_date": "2026-04-04",
            "days_until_due": 0,
            "priority": "high",
            "submission_status": "not_started"
        }
    ],
    "recent_results": [
        {
            "exam_type": "Unit Test 2",
            "subject": "Math",
            "percentage": 85.00,
            "grade": "A",
            "rank": 3,
            "shared_with_parents": false,
            "can_share": true
        }
    ],
    "attendance_summary": {
        "present": 92,
        "total": 100,
        "percentage": 92.00
    },
    "grade_summary": {
        "average": 85.0,
        "trend": "up"
    },
    "leaderboard_enabled": false
}
```

### Homework Endpoints

```python
# Student endpoints
GET /api/academics/student/homework/               # My homework
GET /api/academics/student/homework/pending/       # Pending homework
GET /api/academics/student/homework/{id}/          # Homework detail
POST /api/academics/student/homework/{id}/submit/  # Submit homework
POST /api/academics/student/homework/{id}/complete/ # Mark as complete

# Teacher endpoints
POST /api/academics/homework/                      # Create homework
GET /api/academics/homework/{id}/submissions/      # View submissions
POST /api/academics/homework/{id}/submissions/{sid}/grade/ # Grade submission
```

### Result Sharing Endpoints

```python
GET /api/academics/student/results/                # My results (private)
GET /api/academics/student/results/{id}/           # Result detail
POST /api/academics/student/results/{id}/share/    # Share with parents
POST /api/academics/student/results/{id}/view/     # Mark as viewed

# Parent endpoints
GET /api/academics/parent/student/{id}/results/    # Child's shared results
```

### Leaderboard Endpoints

```python
GET /api/academics/student/leaderboard/            # Class leaderboard (if opted in)
POST /api/academics/student/leaderboard/opt-in/    # Opt into leaderboard
POST /api/academics/student/leaderboard/opt-out/   # Opt out of leaderboard
GET /api/academics/student/leaderboard/status/     # Get opt-in status
```

### Timetable Endpoints

```python
GET /api/academics/student/timetable/today/        # Today's schedule
GET /api/academics/student/timetable/week/         # Week schedule
GET /api/academics/student/timetable/current/      # Current period
```

## View Implementation Example

```python
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from django.utils import timezone
from datetime import datetime, timedelta

class StudentDashboardViewSet(viewsets.ViewSet):
    """Student dashboard API"""
    permission_classes = [IsAuthenticated]

    @action(detail=False, methods=['get'])
    def dashboard(self, request):
        """Get comprehensive dashboard data"""
        student = request.user.userprofile.student_record
        today = timezone.now().date()

        # Get today's schedule
        from timetable.models import TimetableEntry
        today_schedule = self._get_today_schedule(student, today)

        # Get pending homework
        pending_homework = Homework.objects.filter(
            section=student.current_section,
            due_date__gte=today,
            is_active=True
        ).order_by('due_date', 'priority')

        # Get recent results
        recent_results = ResultShare.objects.filter(
            student=student,
            exam_result__is_published=True
        ).order_by('-created_at')[:5]

        # Attendance summary
        attendance_summary = self._get_attendance_summary(student)

        # Grade summary
        grade_summary = self._get_grade_summary(student)

        # Leaderboard status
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
            'today_schedule': today_schedule,
            'pending_homework': HomeworkSerializer(pending_homework, many=True, context={'request': request}).data,
            'homework_due_soon': pending_homework.filter(due_date__lte=today + timedelta(days=2)),
            'recent_results': ResultShareSerializer(recent_results, many=True).data,
            'attendance_summary': attendance_summary,
            'grade_summary': grade_summary,
            'leaderboard_enabled': leaderboard_enabled
        }

        if leaderboard_enabled:
            data['leaderboard_data'] = self._get_leaderboard_data(student)

        return Response(data)

    @action(detail=False, methods=['get'], url_path='homework/pending')
    def pending_homework(self, request):
        """Get pending homework with countdown"""
        student = request.user.userprofile.student_record
        today = timezone.now().date()

        homework = Homework.objects.filter(
            section=student.current_section,
            due_date__gte=today,
            is_active=True
        ).order_by('due_date')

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

        submission.submission_text = request.data.get('submission_text', '')
        submission.submission_file = request.data.get('submission_file')
        submission.mark_completed()

        return Response(HomeworkSubmissionSerializer(submission).data)

    @action(detail=True, methods=['post'], url_path='results/share')
    def share_result(self, request, pk=None):
        """Share result with parents"""
        exam_result = get_object_or_404(ExamResult, pk=pk)
        student = request.user.userprofile.student_record

        result_share, created = ResultShare.objects.get_or_create(
            exam_result=exam_result,
            student=student
        )

        if not result_share.shared_with_parents:
            result_share.share_with_parents(auto=False)
            return Response({
                'message': 'Result shared with parents',
                'shared_at': result_share.shared_at
            })

        return Response({
            'message': 'Result already shared',
            'shared_at': result_share.shared_at
        }, status=status.HTTP_200_OK)

    @action(detail=False, methods=['post'], url_path='leaderboard/opt-in')
    def opt_in_leaderboard(self, request):
        """Opt into leaderboard"""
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

    @action(detail=False, methods=['get'])
    def leaderboard(self, request):
        """Get class leaderboard (only for opted-in students)"""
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

        # Get leaderboard data
        leaderboard = self._get_leaderboard_data(student)

        return Response({
            'leaderboard': leaderboard,
            'is_opted_in': True
        })
```

## Frontend Implementation

### React Components Structure

```
src/
├── components/student/
│   ├── TodayScheduleCard.tsx          # Current/next period
│   ├── HomeworkDueCard.tsx            # Deadline countdown
│   ├── RecentResultsCard.tsx          # Latest results
│   ├── ResultShareModal.tsx           # Share with parents
│   ├── LeaderboardWidget.tsx          # Opt-in ranking
│   ├── HomeworkItem.tsx               # Homework card
│   ├── ScheduleCard.tsx               # Period card
│   └── ShareWithParents.tsx           # Share button
├── routes/student/
│   ├── dashboard.tsx                  # Main dashboard
│   ├── homework/
│   │   └── index.tsx                  # Homework list
│   ├── results/
│   │   ├── index.tsx                  # Results list
│   │   └── [resultId].tsx             # Result detail + share
│   └── timetable/
│       └── index.tsx                  # Full timetable
└── services/api/
    └── studentService.ts              # API calls
```

### Example Component: HomeworkDueCard

```typescript
interface HomeworkDueCardProps {
  homework: Homework[]
}

export function HomeworkDueCard({ homework }: HomeworkDueCardProps) {
  const getUrgencyColor = (daysUntilDue: number) => {
    if (daysUntilDue < 0) return 'text-red-600 bg-red-50'
    if (daysUntilDue === 0) return 'text-red-600 bg-red-50'
    if (daysUntilDue === 1) return 'text-orange-600 bg-orange-50'
    return 'text-green-600 bg-green-50'
  }

  const getUrgencyText = (daysUntilDue: number) => {
    if (daysUntilDue < 0) return `Overdue by ${Math.abs(daysUntilDue)} days`
    if (daysUntilDue === 0) return 'Due today'
    if (daysUntilDue === 1) return 'Due tomorrow'
    return `Due in ${daysUntilDue} days`
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <BookOpen className="w-5 h-5 text-amber-600" />
          Homework Due
        </CardTitle>
      </CardHeader>
      <CardContent>
        {homework.length === 0 ? (
          <p className="text-muted-foreground">No pending homework</p>
        ) : (
          <div className="space-y-3">
            {homework.map((item) => (
              <div key={item.id} className="p-3 rounded-lg border">
                <div className="flex justify-between items-start">
                  <div>
                    <p className="font-medium">{item.title}</p>
                    <p className="text-sm text-muted-foreground">{item.subject_name}</p>
                  </div>
                  <span className={`text-xs px-2 py-1 rounded ${getUrgencyColor(item.days_until_due)}`}>
                    {getUrgencyText(item.days_until_due)}
                  </span>
                </div>
              </div>
            ))}
          </div>
        )}
      </CardContent>
    </Card>
  )
}
```

### Example Component: ResultShareModal

```typescript
interface ResultShareModalProps {
  result: ExamResult
  shared: boolean
  onShare: () => void
}

export function ResultShareModal({ result, shared, onShare }: ResultShareModalProps) {
  const [isSharing, setIsSharing] = useState(false)

  const handleShare = async () => {
    setIsSharing(true)
    try {
      await onShare()
      toast.success('Result shared with parents')
    } catch (error) {
      toast.error('Failed to share result')
    } finally {
      setIsSharing(false)
    }
  }

  return (
    <div className="p-4 border rounded-lg">
      {!shared ? (
        <>
          <div className="mb-4">
            <Lock className="w-12 h-12 text-teal-500 mb-2" />
            <h3 className="font-semibold">Result is Private</h3>
            <p className="text-sm text-muted-foreground">
              Only you can see this result. Share it with your parents when you're ready.
            </p>
          </div>
          <Button
            onClick={handleShare}
            disabled={isSharing}
            className="w-full bg-teal-600 hover:bg-teal-700"
          >
            <Share2 className="w-4 h-4 mr-2" />
            {isSharing ? 'Sharing...' : 'Share with Parents'}
          </Button>
          <p className="text-xs text-muted-foreground mt-2">
            Result will auto-share in 24 hours if not manually shared
          </p>
        </>
      ) : (
        <div className="flex items-center gap-2 text-green-600">
          <CheckCircle className="w-5 h-5" />
          <span className="text-sm">Shared with parents</span>
        </div>
      )}
    </div>
  )
}
```

## API Service

```typescript
// src/services/api/studentService.ts

class StudentService {
  async getDashboard(): Promise<StudentDashboard> {
    const response = await apiClient.get('/academics/student/dashboard/')
    return response.data
  }

  async getPendingHomework(): Promise<Homework[]> {
    const response = await apiClient.get('/academics/student/homework/pending/')
    return response.data
  }

  async submitHomework(homeworkId: string, data: HomeworkSubmission): Promise<HomeworkSubmission> {
    const response = await apiClient.post(`/academics/student/homework/${homeworkId}/submit/`, data)
    return response.data
  }

  async shareResult(resultId: string): Promise<void> {
    await apiClient.post(`/academics/student/results/${resultId}/share/`)
  }

  async optInLeaderboard(): Promise<void> {
    await apiClient.post('/academics/student/leaderboard/opt-in/')
  }

  async optOutLeaderboard(): Promise<void> {
    await apiClient.post('/academics/student/leaderboard/opt-out/')
  }

  async getLeaderboard(): Promise<LeaderboardEntry[]> {
    const response = await apiClient.get('/academics/student/leaderboard/')
    return response.data.leaderboard
  }

  async getTodaySchedule(): Promise<TimetableEntry[]> {
    const response = await apiClient.get('/academics/student/timetable/today/')
    return response.data
  }
}

export const studentService = new StudentService()
```

## Admin Configuration

### Register Models in Admin

```python
# academics/admin.py

from .models import Homework, HomeworkSubmission, ResultShare, LeaderboardParticipation

@admin.register(Homework)
class HomeworkAdmin(admin.ModelAdmin):
    list_display = ['title', 'subject', 'section', 'due_date', 'priority', 'is_active']
    list_filter = ['subject', 'section', 'priority', 'academic_year']
    search_fields = ['title', 'description']
    date_hierarchy = 'due_date'

@admin.register(HomeworkSubmission)
class HomeworkSubmissionAdmin(admin.ModelAdmin):
    list_display = ['student', 'homework', 'status', 'submitted_at', 'marks_obtained']
    list_filter = ['status', 'homework__subject']
    search_fields = ['student__first_name', 'student__last_name', 'homework__title']

@admin.register(ResultShare)
class ResultShareAdmin(admin.ModelAdmin):
    list_display = ['student', 'exam_result', 'shared_with_parents', 'shared_at', 'auto_shared']
    list_filter = ['shared_with_parents', 'auto_shared']
    search_fields = ['student__first_name', 'student__last_name']

@admin.register(LeaderboardParticipation)
class LeaderboardParticipationAdmin(admin.ModelAdmin):
    list_display = ['student', 'academic_year', 'is_opted_in', 'opted_in_at']
    list_filter = ['is_opted_in', 'academic_year']
    search_fields = ['student__first_name', 'student__last_name']
```

## Next Steps

1. **Complete ViewSet implementation** in `academics/views.py`
2. **Add URL routing** in `academics/urls.py`
3. **Implement React components** in UI project
4. **Add API service** for student dashboard
5. **Create mobile screens** using Expo
6. **Test end-to-end** workflow

## Testing

```python
# tests/test_student_dashboard.py

def test_student_can_view_private_results():
    """Students see results before parents"""
    result = ExamResultFactory(student=student, is_published=True)
    result_share = ResultShareFactory(exam_result=result, student=student)

    assert not result_share.shared_with_parents
    assert result_share.student can see result
    assert result_share.student.parents cannot see result

def test_student_can_share_result():
    """Students can manually share results"""
    result_share = ResultShareFactory(student=student)
    result_share.share_with_parents()

    assert result_share.shared_with_parents
    assert result_share.shared_at is not None
    assert not result_share.auto_shared

def test_auto_share_after_24_hours():
    """Results auto-share after 24 hours"""
    result_share = ResultShareFactory(student=student)
    result_share.mark_student_viewed()

    # Simulate 24 hours passing
    result_share.student_viewed_at = timezone.now() - timedelta(hours=25)
    result_share.save()

    assert result_share.can_auto_share
    result_share.share_with_parents(auto=True)
    assert result_share.auto_shared

def test_homework_deadline_countdown():
    """Homework shows accurate countdown"""
    homework = HomeworkFactory(due_date=timezone.now().date() + timedelta(days=2))

    assert homework.days_until_due == 2
    assert not homework.is_overdue

def test_leaderboard_opt_in_required():
    """Leaderboard requires explicit opt-in"""
    participation = LeaderboardParticipationFactory(student=student)

    assert not participation.is_opted_in
    participation.opt_in()
    assert participation.is_opted_in
    assert participation.opted_in_at is not None
```

## Theming

Use vibrant teal (#0d9488) as the accent color throughout the dashboard:

```css
:root {
  --student-primary: #0d9488; /* Teal 600 */
  --student-hover: #0f766e;   /* Teal 700 */
  --student-light: #5eead4;   /* Teal 300 */
  --student-bg: #f0fdfa;      /* Teal 50 */
}
```

This creates a modern, age-appropriate design for Class 6-12 students.
