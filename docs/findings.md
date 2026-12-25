# Eversource data access: findings

Date of the tests: 2026-12-24.
Test account: one residential customer in Eastern Massachusetts with one electric account and one gas account.

These notes record what the Eversource website exposes and how a program can read it.
Every item under "Confirmed" was tested with plain HTTP requests from Python.
No browser was necessary.

This route is unofficial.
Eversource can change it without notice.

## Summary

- A username and a password are sufficient to read usage, charges, and the supply rate.
- The JSON endpoints accept an Okta access token alone. They do not need site cookies.
- The meters on the test account are not smart meters. The data has one record for each billing cycle.
- The published delivery rates plus the supply rate reproduce the delivery part of the last bill to the cent.

## Terms

- Supply: the cost of the electricity itself. A supplier sets this rate. "Generation" is another name for it.
- Delivery: the cost to move the electricity to the home. Eversource sets this rate by tariff.
- Total rate: the supply rate plus the delivery rate, in dollars per kWh.
- Customer charge: a fixed delivery fee for each month. It does not depend on usage.
- Rate class: the tariff category of an account, for example R1 for residential service without electric heat.
- AMI: advanced metering infrastructure, which is the utility term for smart meters.

## Sign-in

Eversource uses Okta for identity.
The sign-in host `eversource-external.okta.com` is not behind the Akamai bot filter that protects `www.eversource.com`.

Public values from the login page:

| Item | Value |
|---|---|
| Okta host | `https://eversource-external.okta.com` |
| Issuer | `https://eversource-external.okta.com/oauth2/ausrjxam6icWYMIj41t7` |
| Client ID | `0oarjx5m8i3r1586a1t7` |
| Redirect URI | `https://www.eversource.com/security/account/Login` |
| Scopes | `openid email profile` |

The login page embeds these values in a `data-config` attribute on the element with the ID `App-LogIn`.
If these values change, the package can read them from the page again.

### Token flow (confirmed)

1. Send `POST /api/v1/authn` to the Okta host with a JSON body that contains `username` and `password`.
   The response has `status: SUCCESS` and a one-time `sessionToken`. The session token expires after about five minutes.
2. Send `GET {issuer}/v1/authorize` with these parameters: `client_id`, `response_type=code`, `scope`, `redirect_uri`, `state`, `nonce`, `code_challenge`, `code_challenge_method=S256`, `sessionToken`, and `prompt=none`.
   Do not follow the redirect. Read the `code` parameter from the `Location` header.
3. Send `POST {issuer}/v1/token` as a form with `grant_type=authorization_code`, `client_id`, `redirect_uri`, `code`, and `code_verifier`.
   The response has an `access_token` and an `id_token`. The access token is valid for 3600 seconds and its audience is `api://mfe`.

The response has no refresh token.
To get a new access token, do the three steps again.

### Second factor

The test account has no second factor enrolled.
Okta returned `SUCCESS` with an empty factor list.
The site reports the status `MFA_ENROLL`, which means that enrollment is offered but not required.

If the account enrolls a second factor, step 1 returns `MFA_REQUIRED` and unattended sign-in stops.
This case was not tested.

### Site cookie session (confirmed, optional)

Server-rendered pages under `/cg/customer/` need a cookie session.
The access token alone gets a redirect to `/cg/customer/Redirect/RedirectToSSO`.

1. Send `GET https://www.eversource.com/security/account/login` and keep the cookies.
   Read `formToken` and `antiForgeryHeaderName` from the `data-config` attribute of `App-LogIn`.
2. Send `POST /security/account/MSLogin` as multipart form data with the fields `WebId`, `Password`, `RememberID`, `ReturnUrl`, and `MfaRememberMeData`.
   Send the form token in the header that `antiForgeryHeaderName` names, which is `__RequestVerificationToken`.
3. A JSON response with `IsSuccess: true` sets the cookies `.TOKENCOOKIE`, `.Eversource_Azure`, and `ASP.NET_SessionId`.

With a desktop Chrome `User-Agent` header, these requests passed the Akamai filter.
`POST /security/account/MFALogin` is a different endpoint. It expects an encrypted user ID and it is not necessary.

## JSON endpoints

All paths are on `https://www.eversource.com`.
"Token" means the header `Authorization: Bearer <access_token>`.

| Endpoint | Auth that works | Returns |
|---|---|---|
| `GET /account/api/account?getServiceAccountsAndMeterDetails=true&isActiveOnly=false&isLegacyIncluded=false` | Token | Accounts, with meters and flags |
| `GET /billing/api/usage/usage?...` | Token | 36 billing periods, supply rate, Green Button keys |
| `GET /billing/api/usage/DownloadData/download/csv?downloadCsvAttachmentKey=<key>` | Token and cookies (token alone not tested) | Green Button CSV |
| `GET /billing/api/usage/DownloadData/download/xml?downloadXmlAttachmentKey=<key>` | Token and cookies (token alone not tested) | Green Button XML in ESPI format |
| `GET /cg/customer/api/accountbilling/getBillingCardData/<billingAccount>` | Token, or cookies | Payment status and amounts |
| `GET /cg/customer/api/accountbilling/getAccountInformationData/<billingAccount>` | Cookies (token alone not tested) | Supplier name, programs |
| `GET /cg/customer/api/accountbilling/getOpowerWidgetData/<billingAccount>` | Cookies (token alone not tested) | A JWT and entity ID for `ever.opower.com` |
| `GET /cg/customer/api/account?pageNumber=1&pageSize=5` | Cookies only. Token alone returns 500 | Accounts with amount due and due date |

The account and usage endpoints return 401 with cookies alone.
They need the token.

### Account list

`/account/api/account` returns `webId` and a list named `accountSwitcherItems`.
Useful fields in each item:

- `billingAccountIdentifier`: the account number, as an integer.
- `type`: `electric` or `gas`.
- `sourceDomain`: a billing system code. The test values were `U4` for electric and `U1` for gas.
- `companyCode` and `billingAccountRegion`: the test values were `ME21` for electric and `EGGM` for gas.
- `showNonAmiMessage`: the value `true` means that the meter is not a smart meter.
- `isGreenButtonConnectEligible`, `isOpowerWidgetEligible`, `isResidential`, `isClosed`, `status`.
- `serviceMeterDetails`: a list with `serviceaccountid`, `serviceaccounttype`, `meternumber`, `metertype`, and `premiseaddress`.

### Usage history

Query parameters for `/billing/api/usage/usage`:

| Parameter | Source | Required |
|---|---|---|
| `webId` | `webId` from the account list | Yes |
| `billingAccount` | `billingAccountIdentifier` | Yes |
| `sourceDomain` | `sourceDomain` | Yes |
| `monthOfData` | The website sends `36` | Yes |
| `serviceAccount` | `serviceaccountid` of the first meter that has a meter number | No |
| `serviceType` | `serviceaccounttype`. If that field is empty, use the account `type` | No |
| `meterNumber` | `meternumber` with spaces removed | No |

A request with only the four required parameters returned the same data in the test.

Fields in each item of `usageDetails`:

- `usageEndDate`: the read date that ends the billing period.
- `numberOfDays`: the length of the billing period.
- `usageConsumption` and `unitOfMeasure`: `KWH` for electric and `Therms` for gas.
- `usageCharge`: the total charge for the period in dollars. It includes supply, delivery, and the customer charge.
- `usagePerDay`, `chargePerDay`, `averageDailyTemperature`.
- `month`, `year`, `graphMonth`.

Do not use `usageStartDate`.
In the test it contained the time of the request, not the start of the period.
Compute the start as `usageEndDate` minus `numberOfDays`.

`readSourceCode` and `readType` were empty, so the data does not show whether a read was estimated.

Top-level fields:

- `standardServiceRate`: the supply rate as a string, in dollars per kWh. The test value was `0.2399000`. It was `null` for the gas account.
- `isGreenButtonEligible`, `greenButtonDataCSV`, `greenButtonDataXML`: the two key values are valid only for the session that requested them. An earlier attempt with old keys returned 500.
- `shareWithProviderURL`: a link to `usagelink.eversource.com`.

### Green Button files

The CSV has a short header and then one row for each billing period.
Its columns are `Account`, `Read Date`, `Usage`, `Number of Days`, `Usage per day`, `Charge`, and `Average Temperature`.
It has the same data as `usageDetails`.
The XML is an ESPI Atom feed with the same monthly granularity.
Neither file adds a cost breakdown.

## Supply rate

Two sources agree.

1. `standardServiceRate` in the usage response, read with the token.
2. The server-rendered page `/cg/customer/supplier`, read with the cookie session.

The supplier page has a table with these element selectors:

| Selector | Meaning |
|---|---|
| `#supplierDetails p#supplierName b` | Supplier name |
| `#supplierRate` | Rate of the current supplier |
| `#supplierCharge` | Supply charge on the last bill |
| `.standerdSupplierRate` | Eversource Basic Service rate, for comparison |
| `.standerdSupplierCharge` | Supply charge of the last bill at the Basic Service rate |

The page prints the unit as `¢/kWh`, but the values are dollars per kWh.
Proof: the page shows a supply charge that equals the usage in kWh times 0.2399, in dollars.

Both columns are supply rates.
Basic Service is the default Eversource supply, not the delivery rate.

The page states "Data shown is reflected as of your last bill".
A supplier rate change is visible one bill late.

## Delivery rates

Page: `https://www.eversource.com/residential/account-billing/manage-bill/about-your-bill/rates-tariffs/electric-delivery-rates`

The page is public and needs no sign-in.
Its content depends on a town selection that the site stores in cookies.
Without the selection, the page shows the text "Please enter your town above" and no tables.

### Town selection (confirmed)

1. Send `GET` to the rates page once and keep the cookies.
2. Send `GET /esapi/search/towns/typeahead/<text>?max=50` with the header `Content-Type: application/json`.
   The response is a list of objects with `Id` and `Title`, for example `"Title": "Boston, MA"`.
3. Send `GET /esapi/personalization/regions/segmentslotter/by-town/<Id>`.
   The response body is `true`. The response sets the cookies `.REGION`, `.SEGMENT`, and `.PERSONALIZATION`.
4. Send `GET` to the rates page again with the `.PERSONALIZATION` and `.REGION` cookies.
   Do not send `.SEGMENT`. See "Stored copies of the rates page".

The site has five region segments: `ct`, `ema`, `wma`, `nh`, and `egma`.

### Page structure for Eastern Massachusetts

The page has three tables, one for each group of rate classes:

- R1 and R2: residential, no electric heat.
- R1HP and R2HP: residential with a heat pump. Distribution and transmission have different summer and winter values.
- R3 and R4: residential with electric heat.

R2, R2HP, and R4 are assistance rates with a 42% discount on the total bill.

Each table has the columns "Delivery Component" and "Current Rate".
Each value is either dollars "per month" or dollars "per kWh".
A sentence before each table gives the dates, for example "These rates are effective September 1, 2026 - December 31, 2026".
The page states that delivery rates change on January 1 and July 1, but the dates above show that other changes occur.

Two rows are alternatives, not additions.
The Energy Efficiency Charge has one row for "Greater Boston, Cambridge and South Shore" and one row for "Cape Cod and Martha's Vineyard".
An account pays only the row for its area.

### R1 values on the test date

| Component | Rate |
|---|---|
| Customer Charge | $10.00 per month |
| Distribution Energy Charge | $0.09837 per kWh |
| Revenue Decoupling Charge | $0.00539 per kWh |
| Distributed Solar Charge | $0.00583 per kWh |
| Renewable Energy Charge | $0.00050 per kWh |
| Net Metering Recovery Surcharge | $0.00625 per kWh |
| Provisional System Planning Factor | $0.00008 per kWh |
| Electric Vehicle Program Factor | $0.00104 per kWh |
| Transition Energy Charge | -$0.00077 per kWh |
| Transmission Charge | $0.04673 per kWh |
| Energy Efficiency Charge (Greater Boston, Cambridge and South Shore) | $0.02292 per kWh |
| Electric Sector Modernization Plan | $0.00001 per kWh |
| Sum of the per-kWh rows | $0.18635 per kWh |

The Transition Energy Charge is negative. The page prints it as `- $0.00077`.

### Comparison with a real bill

The figures in this example are invented. The test on a real bill used the same calculation.

Example bill: 400 kWh, $180.50, 30 days.

| Part | Calculation | Amount |
|---|---|---|
| Supply | 400 × 0.2399 | $95.96 |
| Delivery | 400 × 0.18635 + 10.00 | $84.54 |
| Total | | $180.50 |

The result equals the billed amount exactly.
This result proves the rate class (R1), the energy efficiency area, and the meaning of each field.

Total rate on the test date: 0.2399 + 0.18635 = $0.42625 per kWh, plus $10.00 per month.

### Related pages (not read yet)

- Archive of past delivery rates: `.../electric-delivery-rates/electric-delivery-rates-archive`
- Summary of electric rates: `.../rates-tariffs/summary-of-electric-rates`

## Limits

- Granularity: one record for each billing cycle. Hourly and daily data do not exist for a meter that is not a smart meter.
- Register readings: the endpoints return consumption for each period. The reading on the meter dial is only on the bill PDF, which was not fetched.
- Rate class: no tested endpoint returns the rate class or the energy efficiency area. The user must supply them. The bill comparison shows if they are correct.
- Supply rate lag: the supply rate is the rate of the last bill.
- Bills that span a rate change: for a period that has two delivery rates, the bill comparison will show a small difference.
- Gas: the gas account returns usage in therms and charges, but no supply rate. Gas delivery rates were not examined.
- Other states and regions: only Eastern Massachusetts was tested. Connecticut, New Hampshire, and Western Massachusetts pages can have a different structure.
- Akamai: the filter on `www.eversource.com` let scripted requests through. Frequent polling can change that.

## Stored copies of the rates page

Observed on 2026-12-24 and 2026-12-25.
If the request has the `.SEGMENT` cookie, the site serves a stored copy of the rates page for that value.
The copy can be the version with no town selected, and it can stay for hours.
If the request has no `.SEGMENT` cookie, the site builds the page from the `.PERSONALIZATION` cookie.
The `meta` element `es:GeneratedOn` shows when a page was built.

## Not tested

- Sign-in for an account with a second factor.
- `ever.opower.com` data endpoints. They are unlikely to help, because the meter has no interval data.
- Bill PDF download. The site uses Kubra (`secure8.i-doxs.net`) for bills.
- UsageLink (`usagelink.eversource.com`), which is the UtilityAPI service that Eversource closed to individuals.

## Test scripts

The throwaway scripts from these tests were in `/tmp/recon` on the test machine.
They are not part of the package.
That folder also held copies of account responses, so do not commit it.
