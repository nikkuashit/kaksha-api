# Mobile App Integration Guide - Leave Notifications

This guide shows how to integrate leave workflow push notifications in a React Native mobile app (using Expo).

## Prerequisites

```bash
npm install expo-notifications firebase
```

## 1. Firebase Configuration

### Initialize Firebase
```typescript
// src/config/firebase.ts
import { initializeApp } from 'firebase/app';
import { getMessaging } from 'firebase/messaging';

const firebaseConfig = {
  apiKey: process.env.EXPO_PUBLIC_FIREBASE_API_KEY,
  authDomain: process.env.EXPO_PUBLIC_FIREBASE_AUTH_DOMAIN,
  projectId: process.env.EXPO_PUBLIC_FIREBASE_PROJECT_ID,
  storageBucket: process.env.EXPO_PUBLIC_FIREBASE_STORAGE_BUCKET,
  messagingSenderId: process.env.EXPO_PUBLIC_FIREBASE_MESSAGING_SENDER_ID,
  appId: process.env.EXPO_PUBLIC_FIREBASE_APP_ID,
};

const app = initializeApp(firebaseConfig);
export const messaging = getMessaging(app);
```

## 2. Notification Service

### Register Device Token
```typescript
// src/services/notificationService.ts
import * as Notifications from 'expo-notifications';
import * as Device from 'expo-device';
import { Platform } from 'react-native';
import { apiClient } from './api';

// Configure notification behavior
Notifications.setNotificationHandler({
  handleNotification: async () => ({
    shouldShowAlert: true,
    shouldPlaySound: true,
    shouldSetBadge: true,
  }),
});

export async function registerForPushNotifications() {
  if (!Device.isDevice) {
    console.warn('Push notifications only work on physical devices');
    return null;
  }

  // Request permissions
  const { status: existingStatus } = await Notifications.getPermissionsAsync();
  let finalStatus = existingStatus;

  if (existingStatus !== 'granted') {
    const { status } = await Notifications.requestPermissionsAsync();
    finalStatus = status;
  }

  if (finalStatus !== 'granted') {
    console.warn('Push notification permission denied');
    return null;
  }

  // Get FCM token
  const token = await Notifications.getExpoPushTokenAsync({
    projectId: process.env.EXPO_PUBLIC_FIREBASE_PROJECT_ID,
  });

  // Register with backend
  try {
    await apiClient.post('/notifications/device-tokens/', {
      token: token.data,
      platform: Platform.OS,
      device_id: Device.modelId || 'unknown',
      device_name: Device.deviceName || Device.modelName || 'Unknown Device',
      app_version: '1.0.0', // From app.json version
    });

    console.log('Device token registered:', token.data);
    return token.data;
  } catch (error) {
    console.error('Failed to register device token:', error);
    return null;
  }
}

export async function unregisterDeviceToken(token: string) {
  try {
    await apiClient.delete(`/notifications/device-tokens/${token}/`);
  } catch (error) {
    console.error('Failed to unregister token:', error);
  }
}
```

## 3. Notification Handler Hook

```typescript
// src/hooks/useNotifications.ts
import { useEffect, useRef } from 'react';
import * as Notifications from 'expo-notifications';
import { useRouter } from 'expo-router';

interface NotificationData {
  type: string;
  screen: string;
  leave_request_id?: string;
  employee_name?: string;
  leave_type?: string;
  start_date?: string;
  end_date?: string;
  total_days?: string;
  approver?: string;
  reason?: string;
  is_final?: string;
}

export function useNotifications() {
  const router = useRouter();
  const notificationListener = useRef<any>();
  const responseListener = useRef<any>();

  useEffect(() => {
    // Handle notification received while app is in foreground
    notificationListener.current = Notifications.addNotificationReceivedListener(
      (notification) => {
        console.log('Notification received:', notification);

        // You can show custom in-app notification UI here
        const data = notification.request.content.data as NotificationData;

        // Update badge count
        if (data.type === 'leave_pending_approval') {
          Notifications.setBadgeCountAsync(1); // Increment badge
        }
      }
    );

    // Handle notification tap
    responseListener.current = Notifications.addNotificationResponseReceivedListener(
      (response) => {
        const data = response.notification.request.content.data as NotificationData;
        handleNotificationTap(data);
      }
    );

    return () => {
      if (notificationListener.current) {
        Notifications.removeNotificationSubscription(notificationListener.current);
      }
      if (responseListener.current) {
        Notifications.removeNotificationSubscription(responseListener.current);
      }
    };
  }, []);

  function handleNotificationTap(data: NotificationData) {
    console.log('Notification tapped:', data);

    switch (data.type) {
      case 'leave_pending_approval':
        // Navigate to approvals screen with specific request
        router.push({
          pathname: '/leave/approvals',
          params: { id: data.leave_request_id },
        });
        break;

      case 'leave_approved':
      case 'leave_rejected':
        // Navigate to leave details
        router.push({
          pathname: '/leave/details',
          params: { id: data.leave_request_id },
        });
        break;

      case 'leave_cancelled':
        // Navigate to approvals list
        router.push('/leave/approvals');
        break;

      default:
        // Navigate to default leave screen
        router.push(data.screen || '/leave');
    }

    // Clear badge
    Notifications.setBadgeCountAsync(0);
  }

  return {
    handleNotificationTap,
  };
}
```

## 4. App Layout Integration

```typescript
// app/_layout.tsx
import { useEffect } from 'react';
import { Stack } from 'expo-router';
import { useNotifications } from '../hooks/useNotifications';
import { registerForPushNotifications } from '../services/notificationService';

export default function RootLayout() {
  // Set up notification handlers
  useNotifications();

  useEffect(() => {
    // Register for push notifications on app start
    registerForPushNotifications();
  }, []);

  return (
    <Stack>
      <Stack.Screen name="(staff)" options={{ headerShown: false }} />
      <Stack.Screen name="(manager)" options={{ headerShown: false }} />
    </Stack>
  );
}
```

## 5. Leave Screens

### Staff Leave Screen
```typescript
// app/(staff)/leave/index.tsx
import { useEffect, useState } from 'react';
import { View, Text, FlatList, TouchableOpacity } from 'react-native';
import { useRouter, useLocalSearchParams } from 'expo-router';
import { apiClient } from '../../../services/api';

interface LeaveRequest {
  id: string;
  leave_type: {
    name: string;
    code: string;
  };
  start_date: string;
  end_date: string;
  total_days: number;
  status: string;
  reason: string;
}

export default function LeaveScreen() {
  const router = useRouter();
  const params = useLocalSearchParams();
  const [requests, setRequests] = useState<LeaveRequest[]>([]);
  const [refreshing, setRefreshing] = useState(false);

  useEffect(() => {
    fetchLeaveRequests();

    // If opened from notification, show specific request
    if (params.id) {
      showLeaveDetails(params.id as string);
    }
  }, [params.id]);

  async function fetchLeaveRequests() {
    setRefreshing(true);
    try {
      const response = await apiClient.get('/hr/leave-requests/my_requests/');
      setRequests(response.data);
    } catch (error) {
      console.error('Failed to fetch leave requests:', error);
    } finally {
      setRefreshing(false);
    }
  }

  function showLeaveDetails(id: string) {
    router.push({
      pathname: '/leave/details',
      params: { id },
    });
  }

  return (
    <View style={{ flex: 1, padding: 16 }}>
      <Text style={{ fontSize: 24, fontWeight: 'bold', marginBottom: 16 }}>
        My Leave Requests
      </Text>

      <FlatList
        data={requests}
        refreshing={refreshing}
        onRefresh={fetchLeaveRequests}
        keyExtractor={(item) => item.id}
        renderItem={({ item }) => (
          <TouchableOpacity
            style={{
              padding: 16,
              backgroundColor: 'white',
              marginBottom: 8,
              borderRadius: 8,
              borderLeftWidth: 4,
              borderLeftColor: getStatusColor(item.status),
            }}
            onPress={() => showLeaveDetails(item.id)}
          >
            <Text style={{ fontSize: 16, fontWeight: '600' }}>
              {item.leave_type.name}
            </Text>
            <Text style={{ color: '#666', marginTop: 4 }}>
              {item.start_date} to {item.end_date} ({item.total_days} days)
            </Text>
            <Text
              style={{
                marginTop: 4,
                color: getStatusColor(item.status),
                fontWeight: '600',
              }}
            >
              {item.status.toUpperCase()}
            </Text>
          </TouchableOpacity>
        )}
      />
    </View>
  );
}

function getStatusColor(status: string): string {
  switch (status) {
    case 'approved':
      return '#10b981';
    case 'rejected':
      return '#ef4444';
    case 'pending':
      return '#f59e0b';
    default:
      return '#6b7280';
  }
}
```

### Manager Approval Screen
```typescript
// app/(manager)/leave/approvals.tsx
import { useEffect, useState } from 'react';
import { View, Text, FlatList, TouchableOpacity } from 'react-native';
import { useLocalSearchParams } from 'expo-router';
import { apiClient } from '../../../services/api';
import * as Notifications from 'expo-notifications';

interface PendingApproval {
  id: string;
  leave_request: {
    id: string;
    employee: {
      full_name: string;
    };
    leave_type: {
      name: string;
    };
    start_date: string;
    end_date: string;
    total_days: number;
    reason: string;
  };
  sequence: number;
}

export default function ApprovalsScreen() {
  const params = useLocalSearchParams();
  const [approvals, setApprovals] = useState<PendingApproval[]>([]);
  const [refreshing, setRefreshing] = useState(false);

  useEffect(() => {
    fetchPendingApprovals();

    // Clear badge when viewing approvals
    Notifications.setBadgeCountAsync(0);

    // If opened from notification, highlight specific request
    if (params.id) {
      // Scroll to and highlight the specific request
      console.log('Highlighting request:', params.id);
    }
  }, [params.id]);

  async function fetchPendingApprovals() {
    setRefreshing(true);
    try {
      const response = await apiClient.get('/hr/leave-approvals/pending_approvals/');
      setApprovals(response.data);
    } catch (error) {
      console.error('Failed to fetch approvals:', error);
    } finally {
      setRefreshing(false);
    }
  }

  async function handleApprove(approvalId: string) {
    try {
      await apiClient.post(`/hr/leave-approvals/${approvalId}/approve/`, {
        comments: 'Approved',
      });

      // Refresh list
      fetchPendingApprovals();
    } catch (error) {
      console.error('Failed to approve:', error);
    }
  }

  async function handleReject(approvalId: string, reason: string) {
    try {
      await apiClient.post(`/hr/leave-approvals/${approvalId}/reject/`, {
        comments: reason,
      });

      // Refresh list
      fetchPendingApprovals();
    } catch (error) {
      console.error('Failed to reject:', error);
    }
  }

  return (
    <View style={{ flex: 1, padding: 16 }}>
      <Text style={{ fontSize: 24, fontWeight: 'bold', marginBottom: 16 }}>
        Pending Approvals ({approvals.length})
      </Text>

      <FlatList
        data={approvals}
        refreshing={refreshing}
        onRefresh={fetchPendingApprovals}
        keyExtractor={(item) => item.id}
        renderItem={({ item }) => (
          <View
            style={{
              padding: 16,
              backgroundColor: 'white',
              marginBottom: 8,
              borderRadius: 8,
              borderLeftWidth: 4,
              borderLeftColor: '#f59e0b',
            }}
          >
            <Text style={{ fontSize: 16, fontWeight: '600' }}>
              {item.leave_request.employee.full_name}
            </Text>
            <Text style={{ color: '#666', marginTop: 4 }}>
              {item.leave_request.leave_type.name} • {item.leave_request.total_days} days
            </Text>
            <Text style={{ color: '#666' }}>
              {item.leave_request.start_date} to {item.leave_request.end_date}
            </Text>
            <Text style={{ marginTop: 8 }}>
              Reason: {item.leave_request.reason}
            </Text>

            <View style={{ flexDirection: 'row', marginTop: 12, gap: 8 }}>
              <TouchableOpacity
                style={{
                  flex: 1,
                  backgroundColor: '#10b981',
                  padding: 12,
                  borderRadius: 6,
                  alignItems: 'center',
                }}
                onPress={() => handleApprove(item.id)}
              >
                <Text style={{ color: 'white', fontWeight: '600' }}>Approve</Text>
              </TouchableOpacity>

              <TouchableOpacity
                style={{
                  flex: 1,
                  backgroundColor: '#ef4444',
                  padding: 12,
                  borderRadius: 6,
                  alignItems: 'center',
                }}
                onPress={() => {
                  // Show rejection reason dialog
                  handleReject(item.id, 'Insufficient staffing');
                }}
              >
                <Text style={{ color: 'white', fontWeight: '600' }}>Reject</Text>
              </TouchableOpacity>
            </View>
          </View>
        )}
      />
    </View>
  );
}
```

## 6. Testing Notifications

### Test Leave Submission
```typescript
// Test utility
async function testLeaveSubmission() {
  try {
    const leaveRequest = await apiClient.post('/hr/leave-requests/', {
      leave_type: 'casual-leave-uuid',
      start_date: '2026-01-15',
      end_date: '2026-01-17',
      reason: 'Family vacation',
    });

    await apiClient.post(`/hr/leave-requests/${leaveRequest.data.id}/submit/`);

    console.log('Leave submitted, manager should receive push notification');
  } catch (error) {
    console.error('Test failed:', error);
  }
}
```

### Test Approval
```typescript
async function testApproval(approvalId: string) {
  try {
    await apiClient.post(`/hr/leave-approvals/${approvalId}/approve/`, {
      comments: 'Approved for testing',
    });

    console.log('Leave approved, employee should receive push notification');
  } catch (error) {
    console.error('Test failed:', error);
  }
}
```

## 7. Badge Management

Update badge count based on pending items:

```typescript
// src/hooks/useBadgeCount.ts
import { useEffect } from 'react';
import * as Notifications from 'expo-notifications';
import { useQuery } from '@tanstack/react-query';
import { apiClient } from '../services/api';

export function useBadgeCount() {
  const { data: pendingCount } = useQuery({
    queryKey: ['pending-approvals-count'],
    queryFn: async () => {
      const response = await apiClient.get('/hr/leave-approvals/pending_approvals/');
      return response.data.length;
    },
    refetchInterval: 60000, // Refetch every minute
  });

  useEffect(() => {
    if (typeof pendingCount === 'number') {
      Notifications.setBadgeCountAsync(pendingCount);
    }
  }, [pendingCount]);

  return pendingCount;
}
```

## Environment Variables

Add to `.env`:
```
EXPO_PUBLIC_API_URL=http://localhost:8000/api
EXPO_PUBLIC_FIREBASE_API_KEY=your_api_key
EXPO_PUBLIC_FIREBASE_AUTH_DOMAIN=your_auth_domain
EXPO_PUBLIC_FIREBASE_PROJECT_ID=your_project_id
EXPO_PUBLIC_FIREBASE_STORAGE_BUCKET=your_storage_bucket
EXPO_PUBLIC_FIREBASE_MESSAGING_SENDER_ID=your_sender_id
EXPO_PUBLIC_FIREBASE_APP_ID=your_app_id
```

## Platform-Specific Notes

### Android
- Add Firebase configuration to `google-services.json`
- Configure notification channels in `app.json`
- Request POST_NOTIFICATIONS permission for Android 13+

### iOS
- Add Firebase configuration to `GoogleService-Info.plist`
- Configure APNs certificates in Firebase Console
- Request notification permissions on first launch

## Debugging

Enable notification debugging:
```typescript
Notifications.addNotificationReceivedListener((notification) => {
  console.log('Notification received:', JSON.stringify(notification, null, 2));
});

Notifications.addNotificationResponseReceivedListener((response) => {
  console.log('Notification tapped:', JSON.stringify(response, null, 2));
});
```

View FCM logs:
```bash
# Android
adb logcat | grep FCM

# iOS
# Use Xcode console
```
