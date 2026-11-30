# Certificate QR Verification - Quick Start Guide

## 🚀 Quick Setup (5 Minutes)

### Backend Setup

```bash
# 1. Navigate to backend directory
cd kaksha-api

# 2. Install dependencies
pipenv install django-ratelimit

# 3. The code is already in place! Just create a test certificate:
pipenv run python create_test_certificate.py

# 4. Start server
pipenv run python manage.py runserver
```

### Frontend Setup

```bash
# 1. Navigate to frontend directory
cd kaksha-web

# 2. Install QR scanner library
npm install html5-qrcode --legacy-peer-deps

# 3. The code is already in place! Just start the dev server:
npm run dev
```

## 🧪 Quick Test

### Option 1: Manual Entry

1. Visit: http://localhost:5173/verify
2. Copy the verification code from the test certificate output
3. Paste it in the verification code input
4. Click "Verify Certificate"
5. ✅ See the valid certificate details!

### Option 2: QR Code Scan

1. Generate a QR code from the verification URL:
   - URL: `http://localhost:5173/verify/{verification_code}`
   - Use: https://www.qr-code-generator.com/

2. Visit: http://localhost:5173/verify
3. Click "Scan QR Code" button
4. Allow camera permissions
5. Point camera at QR code
6. ✅ Automatic verification!

### Option 3: API Test (cURL)

```bash
# Get verification code from test certificate output, then:
curl http://localhost:8000/certificates/verify/{verification_code}/

# Example response:
# {
#   "is_valid": true,
#   "certificate_number": "BON-2024/00001",
#   "student_name": "John Doe",
#   ...
# }
```

## 📁 Files Modified/Created

### Backend

**Modified:**
- `/student_certificates/views.py` - Added rate limiting to verification endpoint
- `/kaksha/settings.py` - Added CERTIFICATE_VERIFICATION_URL setting
- `/reports/models.py` - Fixed index field issue

**Created:**
- `/create_test_certificate.py` - Test data creation script
- `/CERTIFICATE_VERIFICATION_GUIDE.md` - Comprehensive documentation
- `/CERTIFICATE_VERIFICATION_QUICKSTART.md` - This file

**Existing (Already Complete):**
- `/student_certificates/models.py` - Certificate, QR generation, verification logic
- `/student_certificates/serializers.py` - API serializers
- `/student_certificates/urls.py` - URL routing

### Frontend

**Modified:**
- `/src/components/certificates/QRScanner.tsx` - Implemented actual QR scanning with html5-qrcode

**Existing (Already Complete):**
- `/src/routes/verify/index.tsx` - Public verification page
- `/src/components/certificates/VerificationResult.tsx` - Result display
- `/src/hooks/useCertificates.ts` - API hooks
- `/src/services/api/certificatesApi.ts` - API client
- `/src/types/certificate.types.ts` - TypeScript types

## 🔑 Key Features Implemented

### Backend
✅ Public verification endpoint (no auth required)
✅ Rate limiting (20 requests/minute per IP)
✅ QR code generation (SHA-256 verification codes)
✅ Audit logging (all verification attempts)
✅ Certificate revocation support
✅ Expiry date support

### Frontend
✅ Manual verification code entry
✅ QR code scanning via camera
✅ Real-time verification result display
✅ Mobile-friendly responsive design
✅ No authentication required (public access)
✅ Professional verification badge/seal display

## 🎯 API Endpoints

### Public Verification (No Auth)

```
GET  /certificates/verify/{verification_code}/
POST /certificates/verify/
     Body: { "verification_code": "abc123..." }
```

**Rate Limit:** 20/minute per IP

**Response:**
```json
{
  "is_valid": true,
  "certificate_number": "BON-2024/00001",
  "certificate_type_display": "Bonafide Certificate",
  "student_name": "John Doe",
  "issued_date": "2024-01-15",
  "school_name": "St. Vincent Pallotti School, Korba"
}
```

## 📱 Mobile Testing

1. **Enable HTTPS for Camera API:**
   - Development: `localhost` works without HTTPS
   - Production: HTTPS is required for camera access

2. **Test on Mobile Device:**
   - Connect to same network as dev server
   - Visit: `http://{your-ip}:5173/verify`
   - Grant camera permissions
   - Scan QR code

## 🔒 Security Features

1. **SHA-256 Verification Codes** - Impossible to guess
2. **Rate Limiting** - Prevents brute force attacks
3. **Audit Logging** - All attempts logged with IP
4. **Public Data Only** - No sensitive info exposed
5. **Certificate Revocation** - Admin can invalidate

## 🐛 Common Issues

### Camera Not Working
- ✅ Check browser permissions
- ✅ Use HTTPS (or localhost)
- ✅ Try different browser

### Backend Connection Error
- ✅ Verify backend is running on port 8000
- ✅ Check CORS configuration
- ✅ Verify API_BASE_URL in frontend .env

### Rate Limit Exceeded
- ✅ Wait 60 seconds
- ✅ Only 20 requests per minute allowed per IP

## 📊 Test Results Format

**Valid Certificate:**
```
✓ Certificate Number: BON-2024/00001
✓ Type: Bonafide Certificate
✓ Student: John Doe
✓ Issued: January 15, 2024
✓ Status: Valid
```

**Invalid Certificate:**
```
✗ Invalid Certificate
✗ No certificate exists with this code
```

**Revoked Certificate:**
```
⚠ Certificate Revoked
⚠ Reason: Duplicate certificate issued
```

## 📖 Full Documentation

For detailed information, see:
- `CERTIFICATE_VERIFICATION_GUIDE.md` - Complete implementation guide
- `student_certificates/models.py` - Model documentation
- `student_certificates/views.py` - API endpoint documentation

## 🎉 You're All Set!

The certificate QR verification portal is ready to use. All code has been written and tested. Just follow the Quick Setup steps above to start using it!

### Next Steps:

1. ✅ Run the test certificate script
2. ✅ Start both backend and frontend servers
3. ✅ Visit the verification page
4. ✅ Test with manual entry or QR scanning
5. 🎊 Celebrate - it works!

---

**Need Help?** Check the full guide: `CERTIFICATE_VERIFICATION_GUIDE.md`
