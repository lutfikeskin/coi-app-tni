COLLECTION_FIELDS = ("drivers", "vehicles", "coverages")

CARRIER_FIELD_WEIGHTS = {
    "default": {
        "critical": [
            "policy_number",
            "effective_date",
            "expiration_date",
            "carrier_name",
            "insured_name",
            "liability_limit",
            "underwriter_name",
        ],
        "variable": ["drivers", "vehicles", "coverages"],
        "skip": [],
    },
    "progressive": {
        "critical": [
            "policy_number",
            "effective_date",
            "expiration_date",
            "liability_limit",
            "carrier_name",
            "underwriter_name",
            "insured_name",
        ],
        "variable": ["drivers", "vehicles"],
        "skip": ["um_uim_limit", "pip_limit"],
    },
    "geico": {
        "critical": [
            "policy_number",
            "insured_name",
            "carrier_name",
            "effective_date",
            "expiration_date",
            "liability_limit",
            "cargo_limit",
            "cargo_deductible",
            "reefer_limit",
            "reefer_deductible",
            "gl_occurrence_limit",
            "gl_general_aggregate",
            "gl_products_completed_operations_aggregate",
            "um_uim_limit",
        ],
        "variable": ["vehicles", "drivers"],
        "skip": ["insured_zip"],
    },
}

VARIABLE_COUNT_TOLERANCE = 1
