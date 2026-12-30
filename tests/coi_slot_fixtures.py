"""Synthetic revision-backed policies for Create COI and the browser suite."""

import json
from datetime import timedelta

from core import business_time
from core.database import Coverage, Customer, Policy
from tests.baseline_fixtures import seed_policy_master_term_and_baseline


def seed_lines(
    session, *, prefix="DEMO", slots=("auto", "gl", "cargo"), customer=None, auto_vehicles=()
):
    if customer is None:
        customer = Customer(full_name=f"{prefix} Freight LLC")
        session.add(customer)
        session.flush()
    today = business_time.today()
    policies = {}
    for index, slot in enumerate(slots, 1):
        kind = slot.rstrip("0123456789")
        policy_type, codes = {
            "auto": ("commercial_auto", [("AUTO_LIAB_CSL", {"combined_single_limit": 1250000})]),
            "gl": (
                "general_liability",
                [
                    ("GL_OCCURRENCE", {"per_occurrence": 500000}),
                    ("GL_DAMAGE_RENTED_PREMISES", {"per_occurrence": 75000}),
                    ("MED_PAY", {"per_person": 3500}),
                    ("GL_PERSONAL_ADV_INJURY", {"per_occurrence": 450000}),
                    ("GL_AGGREGATE", {"aggregate": 1000000}),
                    ("GL_PRODUCTS_COMP_OPS", {"aggregate": 950000}),
                ],
            ),
            "cargo": (
                "motor_truck_cargo",
                [("CARGO_LEGAL_LIAB", {"per_occurrence": 150000, "deductible": 1500})],
            ),
            "umbrella": (
                "umbrella",
                [("UMBRELLA", {"per_occurrence": 3000000, "aggregate": 4000000})],
            ),
            "wc": (
                "workers_comp",
                [
                    ("EL_EACH_ACCIDENT", {"per_accident": 250000}),
                    ("EL_DISEASE_EACH_EMPLOYEE", {"per_person": 350000}),
                    ("EL_DISEASE_POLICY", {"aggregate": 550000}),
                ],
            ),
            "ntl": ("commercial_auto", [("NTL", {"combined_single_limit": 800000})]),
        }[kind]
        policy = Policy(
            customer_id=customer.id,
            insured_name=customer.full_name.replace(" LLC", ", LLC")
            if kind == "gl"
            else customer.full_name,
            insured_address="20 Example Lane",
            insured_city="Austin",
            insured_state_code="TX",
            insured_zip="78701",
            carrier_name=f"Carrier {chr(64 + index)}",
            naic_number=str(index) * 5,
            policy_type=policy_type,
            policy_number=f"{prefix}-{slot.upper()}",
            effective_date=today - timedelta(days=index * 7),
            expiration_date=today + timedelta(days=300 + index * 7),
            status="active",
            policy_status="active",
        )
        if kind == "gl":
            policy.extraction_extras = json.dumps(
                {
                    "product_extensions": {
                        "general_liability.coverage_trigger": "claims_made",
                        "general_liability.aggregate_applies_per": "project",
                        "general_liability.endorsements": {"waiver_of_subrogation": True},
                    }
                }
            )
        policy.coverages = [Coverage(coverage_code=code, **limits) for code, limits in codes]
        if slot == "auto":
            policy.vehicles.extend(auto_vehicles)
        session.add(policy)
        session.flush()
        seed_policy_master_term_and_baseline(
            session,
            policy,
            product_extensions=json.loads(policy.extraction_extras or "{}").get(
                "product_extensions"
            ),
        )
        policies[slot] = policy
    session.flush()
    return policies
