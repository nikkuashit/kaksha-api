# School identity assets (logo, cover, signing authorities)

Code: `tenants/views_assets.py`, `serializers_assets.py`, `urls_assets.py`, models in `tenants/models.py`
(migration `tenants/0006_identity_assets`), image safety in `kaksha/image_upload.py`, PDF helpers in
`kaksha/branding_assets.py`. Tests: `tests/identity/`.

## Model

| Thing | Where | Notes |
|---|---|---|
| Logo | `academics.SchoolSettings.logo` (existing field, every PDF already read it) | PUBLIC path `school/logo/<uuid>.png` |
| Cover | `tenants.OrganizationBranding.cover` (new, OneToOne org) | PUBLIC path `branding/cover/<uuid>.jpg` |
| Change times | `OrganizationBranding.logo_updated_at / cover_updated_at / updated_by` | |
| Authority | `tenants.SchoolAuthority` (TenantScoped) | name, designation, `signature` (PRIVATE `signatures/yyyy/mm/<uuid>.png`), `signed_by`, `signed_at`, `consent_confirmed_at`, `is_active`, `uses`, `default_uses` |

`uses` is a list from `report_card, certificate, receipt, id_card` (`id_card` is accepted but unused in v1).
`default_uses` is the subset of `uses` for which the authority is THE default; `is_default` (API) is
`bool(default_uses)`. Setting a default removes those uses from every other authority of the school, so there
is at most one default per (organization, use). DELETE only deactivates (`is_active=false`, defaults cleared).

## Endpoints (all under `/tenants/`)

Writes: `school_admin` only (a group owner acting in a school counts). Authority reads: `school_admin` and
`super_admin` (group viewers too, but without signature URLs). Identity reads: any signed-in role of the
school. Everything is tenant-scoped (`IsSameTenant` + queryset filter; other school's id => 404).
Upload/draw/remove calls share throttle scope `identity_upload` (20/min, env `THROTTLE_IDENTITY_UPLOAD`).

* `GET /tenants/branding/` (public, pre-login): `organization` now also has `logo_url`, `cover_url`
  (absolute URLs or `null`). Logo/cover are public on purpose; signatures never appear.
* `GET /tenants/my-organization/`: `organization.logo_url` and `organization.cover_url` added.
* `GET /tenants/identity/` -> `{logo_url, cover_url, logo_updated_at, cover_updated_at}`
* `PUT|PATCH /tenants/identity/` multipart with `logo` and/or `cover` -> same body as GET.
  All files are validated before anything is saved.
* `DELETE /tenants/identity/?field=logo|cover` -> same body as GET.
* `GET /tenants/authorities/` -> plain JSON array (not paginated); `?is_active=true|false`
* `POST /tenants/authorities/` `{"name","designation","uses":[...],"is_default":true}` -> 201
* `GET|PATCH /tenants/authorities/<id>/`; `DELETE` deactivates and returns the authority (200, not 204)
* `POST /tenants/authorities/<id>/signature/` either multipart `file` OR JSON `{"data_url":"data:image/png;base64,..."}`
  plus `consent` (`true`) which is required. Returns the authority.

Authority JSON:

```json
{"id":"…","name":"Mrs Rao","designation":"Principal","uses":["report_card","certificate"],
 "is_active":true,"is_default":true,"default_for":["report_card"],
 "has_signature":true,"signature_url":"https://…/files/<token>/<uuid>.png",
 "signed_at":"…","signed_by_name":"admin","consent_confirmed_at":"…","created_at":"…","updated_at":"…"}
```

`signature_url` is a signed URL that expires (`PRIVATE_FILE_URL_TTL_SECONDS`, default 1 h) and is bound to the
school; it is returned only to `school_admin` (never raw storage paths, never to super_admin or group viewers,
which only see `has_signature`). Re-fetch rather than cache it.

Errors are `400 {"detail": "<message>"}`: wrong type, too large, bomb, blank signature, missing consent, ...

## Image safety rules (`kaksha/image_upload.py`)

* PNG, JPEG, WebP only; decided by magic bytes, never by extension/content-type (SVG, GIF, HTML, polyglots refused).
* Size: 2 MB (cover 3 MB). Input at most 4000x4000 px, checked from the header before decoding
  (decompression-bomb guard); `Image.verify()` then re-open.
* Everything is re-encoded (EXIF/ICC/text chunks/trailing bytes dropped), auto-oriented.
  Logo: PNG fit 800x800 keeping transparency. Cover: JPEG q85 fit 1920x600. Signature: grayscale+alpha PNG,
  paper made transparent, cropped to ink (+8 px), fit 600x200; blank (too little ink) or mostly dark images refused.
* `data_url` must be `data:image/png;base64,`; its length is checked before decoding.
* File names are random UUIDs; user file names are never used. Replacing a file deletes the old one only after
  the new one is saved (on commit).

## PDFs (`kaksha/branding_assets.py`)

`get_logo_image(org, max_w, max_h)`, `get_signature_block(org, use, width)`, `authority_block`,
`authority_parts`, `pick_authority` (default for the use, else first active with that use, else none => the old
blank signature line), `branding_version(org)`.

Wired into: report cards (generic + board layouts: header logo, principal signature; falls back to the template's
own `principal_signature`, then a blank line), fee receipts (template logo, else identity logo; authority
replaces `ReceiptTemplate.signatory_*` only when one exists), student certificates (logo; authority replaces the
template's principal/head signature line), compliance TC/CC (logo + authority). ID cards: not wired (no logo
spot in the layout).

Report card downloads are cached; the cached file name now carries `_b<branding_version>` so a new logo or any
authority/signature change forces a re-render. Issued student certificates keep their existing cached file.
Authority name/designation go through `kaksha.pdf_text.safe_text`.

## Audit

`identity_logo_upload`, `identity_cover_upload`, `identity_logo_remove`, `identity_cover_remove`,
`authority_create`, `authority_update`, `authority_deactivate`, `authority_signature_capture`
(extra: field, authority_id, source `upload|drawn`, byte size; never image content).
