# Dynamic subscription pricing engine

Price = f(modules x notification system x students), all editable by the platform admin.
**Billing is not enforced**: `amount_payable` stays 0 while `PricingConfig.billing_enforced` is
False, but every number is calculated and shown (`total`, `would_be_payable`).

Code: `tenants/pricing_engine.py` (maths + loaders), `tenants/views_pricing.py` (endpoints),
models in `tenants/models.py`, data in migrations `0008_dynamic_pricing` (schema) and
`0009_seed_pricing_and_notification_features` (seed + feature backfill).
`tenants/pricing.py::calculate_pricing(n)` is kept (pure, no database, same response shape).

## Formula (per school, per month)

```
per_student = base                         (PricingConfig.base_price_per_student_month, default 10)
            + sum(price of each ENABLED, ACTIVE, non-core module)
            + notification tier price      (only if the 'notifications' feature is on for the school)
lines       = students x each of the above (zero-priced modules/tier produce no line)
            | students x custom_price_per_student   (replaces base + modules + tier when set)
overage     = for whatsapp, sms, voice:  max(used - allowance_per_student x students, 0) x rate
annual      = -annual_discount_percent% of the non-overage lines   (only when cycle=annual)
minimum     = top-up line if subtotal < minimum_monthly
subtotal    = sum of lines above
gst         = round(subtotal x gst_rate), capped at gst_cap (null cap = no cap)
rounding    = optional line so total is a whole rupee ('nearest_rupee' | 'up_rupee')
total       = subtotal + gst (+ rounding)       == sum of every line['amount']
amount_payable = total if billing_enforced else 0;  would_be_payable = total
```

* Money is `Decimal`, each line rounded half-up to 0.01. Deterministic; total always equals the sum of its lines.
* Defaults reproduce today: 100 students = 1000 + GST 50 (capped) = 1050; 14 students = 140 + 25.20.
* "Enabled" = `tenants.features.effective_features` (plan flags + per-school overrides; open without a
  subscription; closed when expired/cancelled/suspended). Channel keys `notify_whatsapp|sms|voice`
  are off whenever `notifications` is off.
* In-app and push usage is reported but never charged. Allowances are per student per month
  (decimals allowed, e.g. 0.1 voice minutes); voice `count` in the ledger is treated as **minutes**.
* Annual cycle: figures stay per month; `annual_equivalent` = total x 12.

## Usage ledger contract

`notifications.UsageLedger(organization, period 'YYYY-MM', channel, event_type, count, est_cost)`.
Read lazily through `pricing_engine.get_usage_model()` (None when the model/app does not exist) and
summed over `event_type`. Uses `all_objects` so the request's current school never hides rows. A missing
table (model shipped, migration not applied) is caught in a savepoint and means zero usage.
Tests stub `get_usage_model`; both the stub and the real model are covered.

## Endpoints (all under /tenants/)

| Endpoint | Who | Notes |
|---|---|---|
| `GET/PATCH/PUT pricing/config/` | super_admin | validated (no negatives, GST rate 0-0.5, discount 0-90, ...), audited. `billing_enforced` is read-only through the API |
| `CRUD pricing/modules/` | super_admin | `feature_key` must be a module key; audited |
| `CRUD pricing/notification-tiers/` | super_admin | `none` cannot be renamed/deactivated/deleted; a tier in use returns 409 on delete |
| `POST pricing/preview/` | super_admin | what-if quote `{students, modules|null, tier, custom_price_per_student, usage, annual}` from the saved prices |
| `GET organizations/<id>/quote/?period=YYYY-MM&cycle=annual` | super_admin | itemised quote + plan + features + modules |
| `PATCH organizations/<id>/subscription-pricing/` | super_admin | `{notification_tier: key|null, custom_price_per_student: n|null}`; returns the new quote; audited |
| `GET my-organization/quote/` | the school's own admin (and group admin acting in it) | same payload; others get 403 |
| `GET pricing/public/?students=&tier=&modules=a,b&annual=1` | anyone | active, non-core module prices and active tiers only; optional `quote` (usage omitted) |
| `POST signup/` | anyone | accepts optional `notification_tier`; response gains `pricing` |
| `GET groups/<id>/billing/?period=` | group owner/viewer, super_admin | each school quoted by the engine; rows keep the legacy keys + `breakdown`; `total.breakdown.by_kind` |
| `GET my-organization/` | authenticated | `pricing` keeps the legacy keys and gains `breakdown` |

## Migrations and safety

Every existing school's quote is unchanged until prices are edited: base 10, all module prices 0,
no school on a tier. The seed also creates tiers none/basic/standard/premium with indicative allowances and rates.
The feature backfill switches `notifications` and its three channels on for plans (and schools, via overrides)
that already had all twelve previous modules; partial plans are left alone (a missing key means off).
