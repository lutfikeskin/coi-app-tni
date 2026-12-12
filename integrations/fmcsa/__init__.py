"""Read-only FMCSA Socrata (SODA) open-data client."""

from integrations.fmcsa.client import (
    CARRIER_DATASET_ID,
    CENSUS_DATASET_ID,
    DATASET_SPECS,
    FILINGS_DATASET_ID,
    FILINGS_ORDER,
    MOTUS_CARRIER_DATASET_ID,
    MOTUS_FILINGS_DATASET_ID,
    OOS_DATASET_ID,
    REVOCATION_DATASET_ID,
    SAFETY_DATASET_ID,
    FmcsaApiError,
    FmcsaClient,
    escape_soql_like,
    escape_soql_string,
    filings_query_limit,
    normalize_dot,
    normalize_mc,
    normalize_name_query,
)
