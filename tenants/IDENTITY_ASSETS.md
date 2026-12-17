# School identity assets (logo, cover, signing authorities)

Code: `tenants/views_assets.py`, `serializers_assets.py`, `urls_assets.py`, models in `tenants/models.py`
(migrations `tenants/0006_identity_assets`, `0007_theme_color`), image safety in `kaksha/image_upload.py`, PDF helpers in
`kaksha/branding_assets.py`, theme maths `kaksha/theme_color.py`. Tests: `tests/identity/`.

## Model

| Thing | Where | Notes |
|---|---|---|
| Logo | `academics.SchoolSettings.logo` (existing field, every PDF already read it) | PUBLIC path `school/logo/<uuid>.png` |
| Cover | `tenants.OrganizationBranding.cover` (new, OneToOne org) | PUBLIC path `branding/cover/<uuid>.jpg` |
| Theme colour | `OrganizationBranding.theme_color` | `#rrggbb` lowercase, null = default navy `#1e3a8a` |
| Change times | `OrganizationBranding.logo_updated_at / cover_updated_at / updated_by` | |
| Authority | `tenants.SchoolAuthority` (TenantScoped) | name, designation, `signature` (PRIVATE `signatures/yyyy/mm/<uuid>.png`), `signed_by`, `signed_at`, `consent_confirmed_at`, `is_active`, `uses`, `default_uses` |

`uses` is a list from `report_card, certificate, receipt, id_card` (`id_card` is used on the back of ID cards).
`default_uses` is the subset of `uses` for which the authority is THE default; `is_default` (API) is
`bool(default_uses)`. Setting a default removes those uses from every other authority of the school, so there
is at most one default per (organization, use). DELETE only deactivates (`is_active=false`, defaults cleared).

## Endpoints (all under `/tenants/`)

Writes: `school_admin` (a group owner acting in a school counts); logo, cover and theme colour may also be
changed by `super_admin` (with a school selected). Signing authorities stay `school_admin` only. Authority reads: `school_admin` and
`super_admin` (group viewers too, but without signature URLs). Identity reads: any signed-in role of the
school. Everything is tenant-scoped (`IsSameTenant` + queryset filter; other school's id => 404).
Upload/draw/remove calls share throttle scope `identity_upload` (20/min, env `THROTTLE_IDENTITY_UPLOAD`).

* `GET /tenants/branding/` (public, pre-login): `organization` now also has `logo_url`, `cover_url`
  (absolute URLs or `null`) and `theme_color`, `theme_foreground`. Logo/cover/colour are public on purpose;
  signatures never appear.
* `GET /tenants/my-organization/`: `organization.logo_url`, `cover_url`, `theme_color`, `theme_foreground` added.
* `GET /tenants/identity/` -> `{logo_url, cover_url, logo_updated_at, cover_updated_at, theme_color,
  theme_foreground, theme_contrast}`
* `PUT|PATCH /tenants/identity/` multipart (or JSON for the colour) with `logo`, `cover` and/or `theme_color` -> same
  body as GET. Everything is validated before anything is saved.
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

## Theme colour

`theme_color` is `'#RRGGBB'` or `null` (default brand navy). `theme_foreground` (`#ffffff` or `#0f172a`) is whichever
has the better WCAG contrast on it; `theme_contrast` is that ratio. With no colour chosen, `theme_color` is `null`
and foreground/contrast describe the default navy. Write `theme_color`: `""`/`null` resets. Strict `^#[0-9a-fA-F]{6}$`
(no trimming; stored lowercase). Rejected with `400 {"detail"}`: bad format; luminance above 0.85
("This colour is too light for text on it. Pick a darker colour."); luminance below 0.01 (too dark); contrast below 3.0
against the best foreground. Writes are `school_admin` only and audited as `identity_theme_color_update`
(extra: `{"field": "theme_color"}`, never the value; unchanged values write nothing). All maths and validation live in
the pure module `kaksha/theme_color.py`.

PDFs use `kaksha.branding_assets.get_theme(org, default=...)` -> `.primary .foreground .tint .dark .ink` (reportlab
colours; `*_hex` strings; `.custom` = the school chose a colour). `default` is each document's previous accent, so
a school that has not chosen a colour sees no change at all. `.ink` is the colour when readable as text on white, else
a darker shade (a yellow theme gives dark-yellow headings and a yellow header band with dark text). Text on a band
always uses `.foreground`. Used by: student certificates (page border, header/footer rules, headings, label tint),
TC/CC (border, rule, title, table tint), ID cards (header band, name accent, bottom strip, back-of-card band),
report cards generic + CBSE/ICSE/State (header rule, section headers, table header rows, stripes) and fee receipts
(header band, rule, label tint). Semantic colours (red DUPLICATE / CANCELLED / REVOKED) are unchanged. The theme is
part of `branding_version`, so cached report cards re-render on a colour change.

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

Report card downloads are cached; the cached file name carries `_b<branding_version>` so a new logo, theme colour or
any authority/signature change forces a re-render. `branding_version` is a 10 hex char hash (file names are length
limited) of: logo/settings update time, newest authority update, authority count, theme colour.

### Issued certificates follow the CURRENT branding (decision)

Student certificate downloads always show the school's current logo, `certificate` signing authority and theme.
Only the presentation changes; the certificate itself (number, student, dates, text, `content_data`,
`rendered_content`, verification code and QR) is read from the immutable issued record and never edited, and the
public verification endpoint is untouched. Mechanics (`student_certificates/pdf_generator.get_current_pdf`): the PDF
is cached as `<number>_b<token>.pdf` where token = `branding_version` (+ `x` once revoked). On a token mismatch (or a
legacy un-versioned file) it renders again into a NEW file, writes only the `pdf_file` cache pointer (`update`, so
`updated_at` and all issued fields stay as issued), then deletes the superseded file; if rendering fails the old file
and pointer are kept and the download returns 500. A re-render of an existing file writes audit `certificate_rerendered`
(extra `{"count": 1}`); the first render does not. Revoked certificates are stamped REVOKED on every render (and a
revocation itself triggers a re-render); TC/CC are not cached (rendered on every request) and keep their CANCELLED stamp.
Authority name/designation go through `kaksha.pdf_text.safe_text`.

## Audit

`identity_logo_upload`, `identity_cover_upload`, `identity_logo_remove`, `identity_cover_remove`,
`identity_theme_color_update`, `certificate_rerendered`, `authority_create`, `authority_update`,
`authority_deactivate`, `authority_signature_capture`
(extra: field, authority_id, source `upload|drawn`, byte size; never image content).
