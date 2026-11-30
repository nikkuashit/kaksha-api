# Inventory Management System - Frontend Implementation Guide

## Overview
This document provides a complete guide for implementing the frontend React components for the Inventory & Asset Management System.

## Backend API Endpoints

All endpoints are prefixed with `/inventory/`

### Categories
- `GET /inventory/categories/` - List all categories
- `POST /inventory/categories/` - Create category
- `GET /inventory/categories/{id}/` - Get category details
- `PUT /inventory/categories/{id}/` - Update category
- `DELETE /inventory/categories/{id}/` - Delete category

### Locations
- `GET /inventory/locations/` - List all locations
- `POST /inventory/locations/` - Create location
- `GET /inventory/locations/{id}/` - Get location details
- `PUT /inventory/locations/{id}/` - Update location
- `DELETE /inventory/locations/{id}/` - Delete location

### Assets
- `GET /inventory/assets/` - List all assets
- `POST /inventory/assets/` - Create asset
- `GET /inventory/assets/{id}/` - Get asset details (includes maintenance and transfer history)
- `PUT /inventory/assets/{id}/` - Update asset
- `DELETE /inventory/assets/{id}/` - Delete asset
- `GET /inventory/assets/statistics/` - Get asset statistics
- `POST /inventory/assets/{id}/transfer_asset/` - Transfer asset
- `POST /inventory/assets/{id}/dispose_asset/` - Dispose asset
- `POST /inventory/assets/{id}/record_maintenance/` - Record maintenance
- `POST /inventory/assets/{id}/update_depreciation/` - Update depreciation
- `POST /inventory/assets/bulk_update_depreciation/` - Bulk update depreciation

### Maintenance
- `GET /inventory/maintenance/` - List maintenance records
- `POST /inventory/maintenance/` - Create maintenance record
- `GET /inventory/maintenance/{id}/` - Get maintenance details
- `PUT /inventory/maintenance/{id}/` - Update maintenance record
- `DELETE /inventory/maintenance/{id}/` - Delete maintenance record

### Transfers
- `GET /inventory/transfers/` - List transfer records
- `POST /inventory/transfers/` - Create transfer
- `GET /inventory/transfers/{id}/` - Get transfer details
- `PUT /inventory/transfers/{id}/` - Update transfer
- `DELETE /inventory/transfers/{id}/` - Delete transfer
- `POST /inventory/transfers/{id}/approve/` - Approve transfer
- `POST /inventory/transfers/{id}/complete/` - Complete transfer
- `POST /inventory/transfers/{id}/cancel/` - Cancel transfer

## Frontend Routes Structure

Create the following routes in `/src/routes/admin/inventory/`:

```
/admin/inventory/
  ├── index.tsx              # Dashboard with stats
  ├── assets.tsx             # Asset list with filters
  ├── asset.$assetId.tsx     # Asset detail page
  ├── categories.tsx         # Category management
  ├── locations.tsx          # Location management
  └── reports.tsx            # Inventory reports
```

## 1. Dashboard Component (`/admin/inventory/index.tsx`)

### Features:
- Display key statistics
- Asset value charts
- Recent activities
- Alerts (warranty expiring, maintenance due)

### Sample Code Structure:

```typescript
import { useQuery } from '@tanstack/react-query';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';

export default function InventoryDashboard() {
  const { data: stats } = useQuery({
    queryKey: ['inventory-stats'],
    queryFn: () => fetch('/api/inventory/assets/statistics/').then(r => r.json())
  });

  return (
    <div className="space-y-6">
      <h1 className="text-3xl font-bold">Inventory Dashboard</h1>

      {/* Stats Cards */}
      <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-4">
        <Card>
          <CardHeader>
            <CardTitle>Total Assets</CardTitle>
          </CardHeader>
          <CardContent>
            <div className="text-2xl font-bold">{stats?.total_assets || 0}</div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Total Value</CardTitle>
          </CardHeader>
          <CardContent>
            <div className="text-2xl font-bold">
              ₹{stats?.total_value?.purchase_cost?.toLocaleString() || 0}
            </div>
            <p className="text-xs text-muted-foreground">
              Current: ₹{stats?.total_value?.current_value?.toLocaleString() || 0}
            </p>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Under Warranty</CardTitle>
          </CardHeader>
          <CardContent>
            <div className="text-2xl font-bold">
              {stats?.warranty_status?.under_warranty || 0}
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>In Use</CardTitle>
          </CardHeader>
          <CardContent>
            <div className="text-2xl font-bold">
              {stats?.by_status?.in_use || 0}
            </div>
          </CardContent>
        </Card>
      </div>

      {/* Charts and Recent Activity */}
      {/* Add your chart components here */}
    </div>
  );
}
```

## 2. Asset List Component (`/admin/inventory/assets.tsx`)

### Features:
- Searchable and filterable asset list
- Bulk actions
- Export functionality
- Quick actions (view, edit, transfer, dispose)

### Filter Options:
- Category
- Status
- Condition
- Location
- Assigned To
- Warranty Status
- Purchase Date Range

### Sample Code Structure:

```typescript
import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { DataTable } from '@/components/ui/data-table';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';

export default function AssetList() {
  const [filters, setFilters] = useState({
    search: '',
    category: '',
    status: '',
    location: ''
  });

  const { data: assets, isLoading } = useQuery({
    queryKey: ['assets', filters],
    queryFn: () => {
      const params = new URLSearchParams(filters);
      return fetch(`/api/inventory/assets/?${params}`).then(r => r.json());
    }
  });

  const columns = [
    {
      header: 'Asset Code',
      accessorKey: 'asset_code',
      cell: ({ row }) => (
        <Link to={`/admin/inventory/asset/${row.original.id}`}>
          <Button variant="link">{row.original.asset_code}</Button>
        </Link>
      )
    },
    {
      header: 'Name',
      accessorKey: 'name'
    },
    {
      header: 'Category',
      accessorKey: 'category_name'
    },
    {
      header: 'Status',
      accessorKey: 'status',
      cell: ({ row }) => <Badge>{row.original.status}</Badge>
    },
    {
      header: 'Condition',
      accessorKey: 'condition'
    },
    {
      header: 'Location',
      accessorKey: 'location_name'
    },
    {
      header: 'Current Value',
      accessorKey: 'current_value',
      cell: ({ row }) => `₹${row.original.current_value.toLocaleString()}`
    },
    {
      header: 'Actions',
      cell: ({ row }) => (
        <div className="flex gap-2">
          <Button size="sm" variant="outline">View</Button>
          <Button size="sm" variant="outline">Transfer</Button>
        </div>
      )
    }
  ];

  return (
    <div className="space-y-4">
      <div className="flex justify-between items-center">
        <h1 className="text-3xl font-bold">Assets</h1>
        <Button>Add Asset</Button>
      </div>

      {/* Filters */}
      <div className="flex gap-4">
        <input
          placeholder="Search assets..."
          value={filters.search}
          onChange={(e) => setFilters({ ...filters, search: e.target.value })}
          className="flex-1"
        />
        {/* Add more filter components */}
      </div>

      {/* Table */}
      <DataTable columns={columns} data={assets?.results || []} />
    </div>
  );
}
```

## 3. Asset Detail Component (`/admin/inventory/asset.$assetId.tsx`)

### Features:
- Full asset information
- Maintenance history
- Transfer history
- Actions (transfer, dispose, record maintenance)
- QR code for asset label

### Tabs:
1. Details - Basic asset information
2. Maintenance - Maintenance history and schedule
3. Transfers - Transfer history
4. Documents - Related documents and photos

### Sample Code Structure:

```typescript
import { useQuery, useMutation } from '@tanstack/react-query';
import { useParams } from '@tanstack/react-router';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import QRCode from 'qrcode.react';

export default function AssetDetail() {
  const { assetId } = useParams({ from: '/admin/inventory/asset/$assetId' });

  const { data: asset } = useQuery({
    queryKey: ['asset', assetId],
    queryFn: () => fetch(`/api/inventory/assets/${assetId}/`).then(r => r.json())
  });

  const transferMutation = useMutation({
    mutationFn: (data) =>
      fetch(`/api/inventory/assets/${assetId}/transfer_asset/`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(data)
      }).then(r => r.json())
  });

  if (!asset) return <div>Loading...</div>;

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex justify-between items-start">
        <div>
          <h1 className="text-3xl font-bold">{asset.asset_code}</h1>
          <p className="text-muted-foreground">{asset.name}</p>
        </div>
        <div className="flex gap-2">
          <Button>Transfer Asset</Button>
          <Button variant="outline">Record Maintenance</Button>
          <Button variant="destructive">Dispose</Button>
        </div>
      </div>

      {/* QR Code */}
      <div className="flex gap-4">
        <QRCode value={asset.asset_code} size={128} />
        <div className="flex-1">
          {/* Asset Summary */}
        </div>
      </div>

      {/* Tabs */}
      <Tabs defaultValue="details">
        <TabsList>
          <TabsTrigger value="details">Details</TabsTrigger>
          <TabsTrigger value="maintenance">
            Maintenance ({asset.maintenance_count})
          </TabsTrigger>
          <TabsTrigger value="transfers">
            Transfers ({asset.transfer_count})
          </TabsTrigger>
        </TabsList>

        <TabsContent value="details">
          {/* Asset details */}
        </TabsContent>

        <TabsContent value="maintenance">
          {/* Maintenance history */}
          {asset.maintenance_records?.map(record => (
            <div key={record.id}>
              {/* Maintenance record card */}
            </div>
          ))}
        </TabsContent>

        <TabsContent value="transfers">
          {/* Transfer history */}
        </TabsContent>
      </Tabs>
    </div>
  );
}
```

## 4. Categories Component (`/admin/inventory/categories.tsx`)

### Features:
- List all categories
- Add/Edit/Delete categories
- View asset count per category
- Configure depreciation settings

## 5. Locations Component (`/admin/inventory/locations.tsx`)

### Features:
- List all locations
- Add/Edit/Delete locations
- View asset count per location
- Location capacity management

## 6. Reports Component (`/admin/inventory/reports.tsx`)

### Features:
- Asset inventory report
- Depreciation report
- Maintenance schedule report
- Transfer history report
- Asset valuation report

### Report Types:
1. **Inventory Count** - Current asset count by category/location
2. **Asset Valuation** - Purchase cost vs current value
3. **Depreciation Analysis** - Depreciation trends over time
4. **Maintenance Schedule** - Upcoming and overdue maintenance
5. **Transfer History** - Asset movements over time
6. **Warranty Status** - Assets with active/expired warranties

## API Integration Examples

### Fetching Assets with Filters:

```typescript
const fetchAssets = async (filters) => {
  const params = new URLSearchParams({
    category: filters.category,
    status: filters.status,
    location: filters.location,
    search: filters.search
  });

  const response = await fetch(`/api/inventory/assets/?${params}`, {
    headers: {
      'Authorization': `Bearer ${token}`
    }
  });

  return response.json();
};
```

### Creating an Asset:

```typescript
const createAsset = async (assetData) => {
  const response = await fetch('/api/inventory/assets/', {
    method: 'POST',
    headers: {
      'Authorization': `Bearer ${token}`,
      'Content-Type': 'application/json'
    },
    body: JSON.stringify(assetData)
  });

  return response.json();
};
```

### Transferring an Asset:

```typescript
const transferAsset = async (assetId, transferData) => {
  const response = await fetch(`/api/inventory/assets/${assetId}/transfer_asset/`, {
    method: 'POST',
    headers: {
      'Authorization': `Bearer ${token}`,
      'Content-Type': 'application/json'
    },
    body: JSON.stringify({
      to_location: transferData.toLocation,
      to_employee: transferData.toEmployee,
      transfer_date: transferData.date,
      reason: transferData.reason
    })
  });

  return response.json();
};
```

## Required NPM Packages

Add these to your `package.json`:

```json
{
  "dependencies": {
    "qrcode.react": "^3.1.0",
    "recharts": "^2.10.0",
    "date-fns": "^2.30.0"
  }
}
```

## Component Libraries

Use existing components from your UI library:
- DataTable - For asset lists
- Card - For stat cards and info cards
- Badge - For status indicators
- Tabs - For asset detail views
- Dialog - For forms and confirmations
- Select - For dropdowns
- DatePicker - For date inputs
- Button - For actions

## State Management

Use React Query for:
- Fetching asset data
- Mutations (create, update, delete)
- Cache invalidation
- Optimistic updates

## Forms

Use React Hook Form with Zod for:
- Asset creation/editing
- Transfer requests
- Maintenance records
- Category/Location management

## Next Steps

1. Create the route files in `/src/routes/admin/inventory/`
2. Implement the dashboard component
3. Implement the asset list with filters
4. Implement asset detail page
5. Add category and location management
6. Create reports page
7. Add QR code generation
8. Test all CRUD operations
9. Add error handling and loading states
10. Implement export functionality

## Notes

- All dates should be formatted using `date-fns`
- Currency should be formatted with Indian Rupee symbol (₹)
- Use proper error boundaries
- Implement loading skeletons
- Add confirmation dialogs for destructive actions
- Ensure proper authentication checks
- Use optimistic updates where appropriate
