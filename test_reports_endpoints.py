#!/usr/bin/env python
"""
Quick test script to verify reports endpoints are registered.
Run: pipenv run python test_reports_endpoints.py
"""

import os
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'kaksha.settings')
django.setup()

from django.urls import reverse, NoReverseMatch

# Test all report endpoints
endpoints = [
    # ReportTemplate endpoints
    'report-template-list',
    'report-template-detail',

    # GeneratedReport endpoints
    'generated-report-list',
    'generated-report-detail',

    # Student reports
    'student-report-student-list',
    'student-report-student-profile',
    'student-report-enrollment-summary',

    # Attendance reports
    'attendance-report-daily-report',
    'attendance-report-monthly-summary',
    'attendance-report-student-attendance',
    'attendance-report-low-attendance-alerts',

    # Fee reports
    'fee-report-collection-summary',
    'fee-report-pending-fees',
    'fee-report-payment-history',
    'fee-report-defaulters-list',

    # Academic reports
    'academic-report-exam-results',
    'academic-report-student-progress',
    'academic-report-subject-analysis',
    'academic-report-grade-distribution',

    # Dashboard
    'dashboard-admin-dashboard',
    'dashboard-teacher-dashboard',
    'dashboard-quick-stats',
]

print("\n" + "="*70)
print("REPORTS APP ENDPOINT VERIFICATION")
print("="*70 + "\n")

success_count = 0
fail_count = 0

for endpoint in endpoints:
    try:
        url = reverse(endpoint)
        print(f"✓ {endpoint:45} -> {url}")
        success_count += 1
    except NoReverseMatch as e:
        print(f"✗ {endpoint:45} -> NOT FOUND")
        fail_count += 1
    except Exception as e:
        print(f"✗ {endpoint:45} -> ERROR: {str(e)}")
        fail_count += 1

print("\n" + "="*70)
print(f"RESULTS: {success_count} successful, {fail_count} failed")
print("="*70 + "\n")

if fail_count == 0:
    print("✓ All reports endpoints are properly registered!")
else:
    print(f"✗ {fail_count} endpoints failed to register")
