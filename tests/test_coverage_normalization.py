import math

from policyextract.ontology.normalization import (
    coerce_limit_int,
    is_slash_limit_value,
    parse_slash_limits,
)


def test_coerce_limit_int_treats_non_finite_float_as_missing():
    assert coerce_limit_int(float("nan")) is None
    assert coerce_limit_int(float("inf")) is None
    assert coerce_limit_int(-float("inf")) is None
    assert coerce_limit_int(1000000.0) == 1000000


def test_coerce_limit_int_rejects_multi_limit_slash_values():
    assert coerce_limit_int("$500,000/$1,000,000") is None
    assert coerce_limit_int("$5,000/any one person") == 5000


def test_is_slash_limit_value_detects_two_part_limits():
    assert is_slash_limit_value("$500,000/$1,000,000") is True
    assert is_slash_limit_value("$5,000/any one person") is False
    assert is_slash_limit_value("$100,000") is False


def test_parse_slash_limits_splits_occurrence_and_aggregate():
    assert parse_slash_limits("$500,000/$1,000,000") == (500000, 1000000)
    assert parse_slash_limits("not a limit") == (None, None)


def test_coerce_limit_int_handles_numpy_nan_when_available():
    try:
        import numpy as np
    except Exception:
        return

    assert math.isnan(float(np.nan))
    assert coerce_limit_int(np.nan) is None
