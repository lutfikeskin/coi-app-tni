"""Shared memorandum CGL collapsed-text fixture for GL extraction tests."""

MEMO_CGL_COLLAPSED_PAGE = (
    "MEMORANDUM OF INSURANCE COMMERCIAL AUTOMOBILE LIABILITY "
    "Schedule of Commercial General Liability MOTOR TRUCK GENERAL LIABILITY"
    "Each Occurrence Limit   -  Damage to Premises Rented To You Limit   "
    "-  Medical Expense Limit $1,000,000$100,000 per occurrence"
    "$5,000 per person General Aggregate Limit"
    "Personal and Advertising Injury Limit"
    "Product/completed Operations Aggregate Limit "
    "$2,000,000 aggregate aggregate$1,000,000"
    "$2,000,000 aggregate aggregate"
    "CARGO COVERAGE Motor Truck Cargo Coverage$100k/$1000 deductible"
)

# GEICO memorandum layout: headers collide without whitespace (INCLSchedule, LIABILITYEach).
KIMPHO_MEMO_CGL_COLLAPSED_PAGE = (
    "COMMERCIAL AUTOMOBILE LIABILITY ANY AUTO COMBINED SINGLE LIMIT (Each Accident)"
    "$1,000,000 MEDICAL PAYMENTS INCLSchedule of Commercial General Liability "
    "MOTOR TRUCK GENERAL LIABILITYEach Occurrence Limit - Damage to Premises "
    "Rented To You Limit - Medical Expense Limit $1,000,000$100,000 per occurrence"
    "$5,000 per person General Aggregate LimitPersonal and Advertising Injury Limit"
    "Product/completed Operations Aggregate Limit "
    "$1,000,000 aggregate aggregate$1,000,000$1,000,000 aggregate aggregate"
    "CARGO COVERAGEMotor Truck Cargo Coverage - With Refrigeration"
    "$100k/$1000 deductible$100k/$2,500"
)
