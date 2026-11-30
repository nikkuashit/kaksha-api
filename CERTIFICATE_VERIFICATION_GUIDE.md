# Certificate QR Verification System - Implementation Guide

## Overview

This document describes the implementation of the Certificate QR Verification Portal (FR48 - Public Certificate Verification).

## System Architecture

### Backend (Django REST Framework)

**Location:** `/student_certificates/`

#### Models (`models.py`)

1. **Certificate** - Main certificate model
   - `certificate_number`: Unique certificate identifier
   - `verification_code`: SHA-256 hash for QR verification
   - `qr_code_image`: Base64 encoded QR code
   - `student`: Foreign key to Student model
   - `template`: Foreign key to CertificateTemplate
   - `content_data`: JSON snapshot of certificate data
   - `is_valid`: Boolean flag (can be revoked)
   - `valid_until`: Expiration date (null = no expiry)
   - `verification_count`: Number of times verified
   - `last_verified_at`: Last verification timestamp

2. **CertificateTemplate** - Certificate template configuration
   - Defines certificate types: bonafide, transfer, character, etc.
   - Template content with placeholders
   - QR code and signature configuration

3. **CertificateVerificationLog** - Audit trail for all verifications
   - Records IP address, user agent, timestamp
   - Tracks verification results (success/failure)
   - Links to certificate (if found)

#### API Endpoints (`views.py`, `urls.py`)

**Public Verification Endpoint (No Authentication Required)**

```
GET  /certificates/verify/<verification_code>/
POST /certificates/verify/
     Body: { "verification_code": "<code>" }
```

**Rate Limiting:**
- 20 requests per minute per IP address
- Uses `django-ratelimit` package
- Prevents abuse while allowing legitimate use

**Response Format:**

Valid Certificate:
```json
{
  "is_valid": true,
  "certificate_number": "BON-2024/00001",
  "certificate_type": "bonafide",
  "certificate_type_display": "Bonafide Certificate",
  "student_name": "John Doe",
  "issued_date": "2024-01-15",
  "valid_until": null,
  "is_expired": false,
  "is_revoked": false,
  "revocation_reason": null,
  "school_name": "St. Vincent Pallotti School, Korba"
}
```

Invalid/Not Found:
```json
{
  "is_valid": false,
  "error": "Certificate not found",
  "message": "No certificate exists with the provided verification code."
}
```

Revoked Certificate:
```json
{
  "is_valid": false,
  "is_revoked": true,
  "revocation_reason": "Duplicate certificate issued",
  ...
}
```

#### QR Code Generation

**Location:** `models.py` - `Certificate._generate_qr_code()`

- Uses `qrcode` library (Python)
- Generates URL: `{CERTIFICATE_VERIFICATION_URL}/{verification_code}`
- High error correction level (ERROR_CORRECT_H)
- Returns Base64 encoded PNG image
- Stored in `qr_code_image` field

**Configuration:**

Add to `.env` or Django settings:
```python
CERTIFICATE_VERIFICATION_URL=https://yourschool.com/verify
```

Default (development):
```python
CERTIFICATE_VERIFICATION_URL=http://localhost:5173/verify
```

#### Security Features

1. **SHA-256 Verification Codes**
   - Unique hash generated from certificate ID, number, student ID, timestamp
   - Impossible to guess or forge
   - 64-character hexadecimal string

2. **Rate Limiting**
   - Prevents brute force attacks
   - 20 requests/minute per IP
   - Configurable in `views.py`

3. **Audit Logging**
   - All verification attempts logged
   - Includes IP address, user agent, timestamp
   - Success/failure tracking

4. **Public Data Only**
   - No sensitive student information exposed
   - Only: name, certificate type, issue date, validity
   - Internal IDs not exposed

### Frontend (React + TypeScript)

**Location:** `/kaksha-web/`

#### Public Verification Page

**Route:** `/src/routes/verify/index.tsx`

**Features:**
1. Manual verification code entry
2. QR code scanning via device camera
3. Real-time verification result display
4. Mobile-friendly responsive design
5. No authentication required

#### QR Scanner Component

**Location:** `/src/components/certificates/QRScanner.tsx`

**Technology:** `html5-qrcode` library

**Features:**
- Camera access (preferring back camera)
- Real-time QR code detection
- Automatic verification code extraction from URL
- Visual feedback on successful scan
- Error handling for camera permissions

**Installation:**
```bash
npm install html5-qrcode --legacy-peer-deps
```

**Usage:**
```tsx
<QRScanner
  isOpen={scannerOpen}
  onScan={(code) => handleVerify(code)}
  onClose={() => setScannerOpen(false)}
/>
```

**QR Code URL Parsing:**
- Accepts full URL: `https://school.com/verify/{code}`
- Extracts verification code automatically
- Also accepts raw verification code

#### Verification Result Component

**Location:** `/src/components/certificates/VerificationResult.tsx`

**Display States:**
1. **Valid Certificate** (Green)
   - Success icon
   - Certificate details
   - Student name, number, type, dates
   - School name

2. **Invalid Certificate** (Red)
   - Error icon
   - Error message
   - Reason (if available)

3. **Revoked Certificate** (Red/Warning)
   - Alert icon
   - Revocation reason
   - Warning message

4. **Loading State**
   - Spinner animation
   - "Verifying certificate..." message

#### API Integration

**Location:** `/src/services/api/certificatesApi.ts`

**Function:** `verifyCertificate(verificationCode: string)`

```typescript
export async function verifyCertificate(
  verificationCode: string
): Promise<VerificationResult> {
  const response = await axios.get(
    `${API_BASE_URL}/certificates/verify/${verificationCode}/`
  )
  return response.data
}
```

**Custom Hook:** `/src/hooks/useCertificates.ts`

```typescript
export function useVerifyOnDemand() {
  return useMutation({
    mutationFn: (code: string) => verifyCertificate(code),
  })
}
```

## Setup Instructions

### Backend Setup

1. **Install Dependencies**
   ```bash
   cd kaksha-api
   pipenv install django-ratelimit qrcode pillow
   ```

2. **Configure Settings**

   Add to `.env`:
   ```
   CERTIFICATE_VERIFICATION_URL=http://localhost:5173/verify
   ```

3. **Run Migrations**
   ```bash
   pipenv run python manage.py makemigrations student_certificates
   pipenv run python manage.py migrate
   ```

4. **Create Test Certificate**
   ```bash
   pipenv run python create_test_certificate.py
   ```

5. **Start Backend Server**
   ```bash
   pipenv run python manage.py runserver
   ```

### Frontend Setup

1. **Install Dependencies**
   ```bash
   cd kaksha-web
   npm install html5-qrcode --legacy-peer-deps
   ```

2. **Configure API URL**

   Verify `.env`:
   ```
   VITE_API_BASE_URL=http://localhost:8000
   ```

3. **Start Frontend Server**
   ```bash
   npm run dev
   ```

4. **Access Verification Page**

   Navigate to: `http://localhost:5173/verify`

## Testing

### Manual Testing

1. **Create Test Certificate**
   ```bash
   cd kaksha-api
   pipenv run python create_test_certificate.py
   ```

   This will output:
   - Certificate number
   - Verification code
   - Verification URL

2. **Test Backend API Directly**
   ```bash
   curl http://localhost:8000/certificates/verify/{verification_code}/
   ```

3. **Test Frontend UI**
   - Visit: `http://localhost:5173/verify`
   - Enter verification code manually
   - OR click "Scan QR Code" (requires camera)

4. **Test QR Code Scanning**
   - Generate QR code from verification URL
   - Use online QR code generator: `https://www.qr-code-generator.com/`
   - Scan with mobile device camera

### Rate Limiting Test

```bash
# Send multiple requests quickly
for i in {1..25}; do
  curl http://localhost:8000/certificates/verify/test-code/
done
```

Expected: First 20 succeed, remaining blocked with 429 status.

### Test Cases

1. **Valid Certificate**
   - ✓ Displays certificate details
   - ✓ Shows "Valid Certificate" badge
   - ✓ Shows student name, number, type
   - ✓ Shows issue date

2. **Invalid Verification Code**
   - ✓ Shows "Invalid Certificate"
   - ✓ Error message displayed
   - ✓ No certificate details shown

3. **Revoked Certificate**
   - ✓ Shows "Certificate Revoked"
   - ✓ Displays revocation reason
   - ✓ Warning indicator

4. **Expired Certificate**
   - ✓ Shows "Valid Certificate" with expiry warning
   - ✓ Displays expiry date
   - ✓ is_expired flag = true

5. **QR Scanner**
   - ✓ Camera permission requested
   - ✓ QR code detected
   - ✓ Verification code extracted
   - ✓ Automatic verification triggered

## Production Deployment

### Backend Configuration

1. **Environment Variables**
   ```bash
   CERTIFICATE_VERIFICATION_URL=https://yourschool.com/verify
   DEBUG=False
   ALLOWED_HOSTS=api.yourschool.com
   ```

2. **HTTPS Required**
   - Configure SSL/TLS certificate
   - Camera API requires HTTPS in production
   - Use Let's Encrypt or similar

3. **Rate Limiting**
   - Adjust rate limit in `views.py` if needed
   - Consider using Redis for distributed rate limiting
   - Monitor rate limit violations

4. **Logging**
   - Configure Django logging for verification attempts
   - Monitor suspicious activity
   - Alert on high failure rates

### Frontend Configuration

1. **Environment Variables**
   ```bash
   VITE_API_BASE_URL=https://api.yourschool.com
   ```

2. **Build for Production**
   ```bash
   npm run build
   ```

3. **HTTPS Required**
   - Camera API requires HTTPS
   - Configure SSL certificate
   - Redirect HTTP to HTTPS

4. **Mobile Optimization**
   - Test on multiple devices
   - Verify camera permissions work
   - Test in various browsers

## Security Considerations

### Data Privacy

1. **Minimal Data Exposure**
   - Only public certificate info shown
   - Student sensitive data NOT exposed
   - Internal IDs hidden

2. **No Personal Identifiers**
   - No date of birth
   - No phone numbers
   - No addresses
   - Only student name shown

### Abuse Prevention

1. **Rate Limiting**
   - 20 requests/minute per IP
   - Prevents enumeration attacks
   - Prevents DoS

2. **Audit Logging**
   - All attempts logged
   - IP addresses recorded
   - Failed attempts tracked
   - Anomaly detection possible

3. **Verification Code Security**
   - SHA-256 hashing
   - Unpredictable
   - Cannot be enumerated
   - Unique per certificate

### Certificate Revocation

**Admin can revoke certificates:**
```python
certificate.revoke(user, reason="Duplicate issued")
```

**Verification will return:**
- `is_valid = false`
- `is_revoked = true`
- `revocation_reason = "Duplicate issued"`

## API Reference

### Verify Certificate

**Endpoint:** `GET /certificates/verify/{verification_code}/`

**Authentication:** None (Public)

**Rate Limit:** 20/minute per IP

**Parameters:**
- `verification_code` (path): SHA-256 hash from QR code

**Success Response (200):**
```json
{
  "is_valid": true,
  "certificate_number": "BON-2024/00001",
  "certificate_type": "bonafide",
  "certificate_type_display": "Bonafide Certificate",
  "student_name": "John Doe",
  "issued_date": "2024-01-15",
  "valid_until": null,
  "is_expired": false,
  "is_revoked": false,
  "revocation_reason": null,
  "school_name": "St. Vincent Pallotti School, Korba"
}
```

**Not Found Response (404):**
```json
{
  "is_valid": false,
  "error": "Certificate not found",
  "message": "No certificate exists with the provided verification code."
}
```

**Rate Limit Exceeded (429):**
```json
{
  "detail": "Request was throttled. Expected available in X seconds."
}
```

## Troubleshooting

### QR Scanner Not Working

1. **Camera Permission Denied**
   - Check browser permissions
   - Ensure HTTPS is enabled
   - Try different browser

2. **QR Code Not Detected**
   - Ensure good lighting
   - Hold camera steady
   - Verify QR code quality
   - Try manual entry

3. **HTTPS Required Error**
   - Camera API requires HTTPS
   - Use `localhost` for development
   - Configure SSL for production

### Verification Fails

1. **Certificate Not Found**
   - Verify code is correct
   - Check database has certificate
   - Verify backend is running

2. **Backend Connection Error**
   - Check API_BASE_URL in frontend
   - Verify backend is running
   - Check CORS configuration

3. **Rate Limit Exceeded**
   - Wait 1 minute
   - Check rate limit settings
   - Verify IP address

## Future Enhancements

1. **Blockchain Verification**
   - Store certificate hashes on blockchain
   - Immutable verification trail
   - Enhanced trust

2. **Batch Verification**
   - Verify multiple certificates at once
   - Bulk QR code scanning

3. **Verification API for Third Parties**
   - API keys for institutional verifiers
   - Higher rate limits
   - Detailed audit logs

4. **Mobile App**
   - Native iOS/Android app
   - Better camera integration
   - Offline verification with cached data

5. **SMS Verification**
   - Send verification link via SMS
   - OTP-based verification
   - Multi-factor verification

## Support

For issues or questions:
- Check this documentation
- Review code comments
- Test with sample certificates
- Check browser console for errors
- Verify network requests in dev tools

## License

Part of School Management System - Internal Use Only
