"""Constants for the CovaU HA integration."""

from __future__ import annotations

from datetime import timedelta

DOMAIN = "covau_ha"

CONF_ACCOUNT_NO = "account_no"
CONF_PASSWORD = "password"

CONF_SCAN_INTERVAL = "scan_interval"
CONF_GST_INCLUSIVE = "gst_inclusive"
CONF_STATISTICS_MODE = "statistics_mode"
CONF_STATISTICS_BACKFILL_DAYS = "statistics_backfill_days"
CONF_FIT_PEAK_WINDOW = "fit_peak_window"
CONF_FIT_LOW_WINDOW = "fit_low_window"
CONF_FIT_LOW_RATE = "fit_low_rate"

STATISTICS_MODE_OFF = "off"
STATISTICS_MODE_DAILY = "daily"
STATISTICS_MODE_HOURLY = "hourly"
STATISTICS_MODES = (
    STATISTICS_MODE_OFF,
    STATISTICS_MODE_DAILY,
    STATISTICS_MODE_HOURLY,
)

BASE_URL = "https://www.myaccount.covau.com.au"

DEFAULT_USAGE_DAYS = 31
REQUEST_TIMEOUT = 30
INTERVAL_REQUEST_DELAY_SECONDS = 0.25

DEFAULT_SCAN_INTERVAL_MINUTES = 30
MIN_SCAN_INTERVAL_MINUTES = 15
MAX_SCAN_INTERVAL_MINUTES = 1440
DEFAULT_GST_INCLUSIVE = True
DEFAULT_STATISTICS_MODE = STATISTICS_MODE_HOURLY
DEFAULT_STATISTICS_BACKFILL_DAYS = 14
MIN_STATISTICS_BACKFILL_DAYS = 1
MAX_STATISTICS_BACKFILL_DAYS = 31
DEFAULT_FIT_PEAK_WINDOW = ""
DEFAULT_FIT_LOW_WINDOW = ""
DEFAULT_FIT_LOW_RATE = 0.0

ACCOUNT_UPDATE_INTERVAL = timedelta(minutes=DEFAULT_SCAN_INTERVAL_MINUTES)
RATE_DETAILS_UPDATE_INTERVAL = timedelta(hours=12)
STATISTICS_IMPORT_INTERVAL = timedelta(hours=6)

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
    "paymentNumber",
    "invoiceNumber",
    "latestInvoiceId",
    "transId",
    "transDesc",
    "seqPartyId",
    "covauToken",
    "covauRefreshToken",
    "covauRememberMe",
}
