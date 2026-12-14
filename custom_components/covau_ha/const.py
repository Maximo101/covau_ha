"""Constants for the CovaU HA integration."""

from __future__ import annotations

from datetime import timedelta

DOMAIN = "covau_ha"

CONF_ACCOUNT_NO = "account_no"
CONF_PASSWORD = "password"

BASE_URL = "https://www.myaccount.covau.com.au"

DEFAULT_USAGE_DAYS = 31
REQUEST_TIMEOUT = 30

ACCOUNT_UPDATE_INTERVAL = timedelta(minutes=30)
RATE_DETAILS_UPDATE_INTERVAL = timedelta(hours=12)

# Session cookies set on /wp-json/covau/v1/login. aiohttp's cookie jar
# carries these automatically once set - listed here for reference
# and for diagnostics redaction.
SESSION_COOKIE_NAMES = {
    "covauToken",
    "covauRefreshToken",
    "seqPartyId",
    "covauRememberMe",
}

SENSITIVE_KEYS = {
    "OssLogin",
    "Password",
    "password",
    "account_no",
    "accountNo",
    "accountNumber",
    "customerName",
    "postalAddress",
    "phoneStd",
    "phoneNo",
    "mobileStd",
    "mobileNo",
    "emailAddress",
    "address",
    "suburb",
    "postCode",
    "siteAddress",
    "siteId",
    "site_id",
    "siteIdentifier",
    "seqProductItemId",
    "nmi",
    "NMI",
    "mirn",
    "MIRN",
    "contactName",
    "contactFirstName",
    "contactLastName",
    "contactPhoneNo",
    "contactEmailAddress",
    "seqPartyId",
    "covauToken",
    "covauRefreshToken",
    "covauRememberMe",
}
