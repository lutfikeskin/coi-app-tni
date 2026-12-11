"""Fill a LOCAL development database with fictional trucking policies.

Six customers, eight policies and five certificate holders, written the way
real policies are (ontology coverage codes plus a baseline revision), so COIs,
history, renewal comparison and missing-value handling behave as in
production. Every name, address, VIN and license number is invented.

Refuses to run unless DATABASE_URL is a PostgreSQL database on this machine
(localhost, 127.0.0.1 or ::1), and refuses a database that already has
policies. Run from the repository root after ``alembic upgrade head``:

    python scripts/seed_local_demo.py
"""

from __future__ import annotations

import os
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy.engine import make_url

URL = os.environ.get("DATABASE_URL", "")
_parsed = make_url(URL) if URL else None
if (
    _parsed is None
    or not _parsed.drivername.startswith("postgresql")
    or _parsed.host not in {"localhost", "127.0.0.1", "::1"}
):
    raise SystemExit("Refusing: DATABASE_URL must be a PostgreSQL database on localhost.")

from sqlalchemy import create_engine

from core import business_time
from core.database import (
    AdditionalInterest,
    CoiHolder,
    Coverage,
    Customer,
    Driver,
    Policy,
    PolicyRelationship,
    Vehicle,
    get_session,
)
from policyextract.ontology.registry import CoverageFamily as F
from tests.baseline_fixtures import seed_policy_master_term_and_baseline

TODAY = business_time.today()


def d(days: int) -> date:
    return TODAY + timedelta(days=days)


def cov(code, family, name, **limits):
    return {"coverage_code": code, "family": family, "type": name, **limits}


AUTO_1M = [
    cov("AUTO_LIAB_CSL", F.AUTO_LIABILITY, "Auto Liability", combined_single_limit=1_000_000),
    cov("UM_CSL", F.UNINSURED_MOTORIST, "Uninsured Motorist", combined_single_limit=1_000_000),
    cov("HIRED_AUTO", F.AUTO_LIABILITY, "Hired Auto", combined_single_limit=1_000_000),
    cov("NON_OWNED_AUTO", F.AUTO_LIABILITY, "Non-Owned Auto", combined_single_limit=1_000_000),
]
GL = [
    cov("GL_OCCURRENCE", F.GENERAL_LIABILITY, "General Liability", per_occurrence=1_000_000),
    cov("GL_AGGREGATE", F.GENERAL_LIABILITY, "General Aggregate", aggregate=2_000_000),
    cov("GL_PRODUCTS_COMP_OPS", F.GENERAL_LIABILITY, "Products/Completed Ops", aggregate=2_000_000),
]


def cargo(limit, deductible, reefer=None):
    rows = [
        cov(
            "CARGO_LEGAL_LIAB",
            F.CARGO,
            "Motor Truck Cargo",
            per_occurrence=limit,
            deductible=deductible,
        )
    ]
    if reefer:
        rows.append(
            cov(
                "CARGO_REEFER", F.CARGO, "Reefer Breakdown", per_occurrence=reefer, deductible=2_500
            )
        )
    return rows


CUSTOMERS = {
    "ridgeline": "Ridgeline Freight LLC",
    "blueox": "Blue Ox Transport Inc",
    "sunbelt": "Sunbelt Hauling Co",
    "prairie": "Prairie Wind Logistics LLC",
    "granite": "Granite Peak Carriers Inc",
    "harbor": "Harbor Line Drayage LLC",
}

POLICIES = [
    {
        "key": "ridgeline_prior",
        "customer": "ridgeline",
        "number": "CA-4471-2025",
        "carrier": "Progressive",
        "naic": "24260",
        "type": "commercial_auto",
        "eff": d(-383),
        "exp": d(-18),
        "premium": "$41,200.00",
        "address": ("4410 Industrial Pkwy", "Joliet", "IL", "60436"),
        "vehicles": [
            (2021, "Freightliner", "Cascadia", "3AKJHHDR5MSMA1041", "Tractor", 80000),
            (2019, "Kenworth", "T680", "1XKYD49X5KJ2280173", "Tractor", 80000),
            (2020, "Utility", "3000R", "1UYVS2539LU9100452", "Reefer trailer", None),
        ],
        "drivers": [
            ("Marcus Delgado", "D410-7732-9901", False),
            ("Tanya Whitfield", "W321-5510-4087", False),
        ],
        "coverages": AUTO_1M + cargo(100_000, 1_000, reefer=100_000),
        "pd": [(0, 2_500), (1, 2_500)],
        "interests": [
            (
                "First Plains Equipment Finance",
                "900 Commerce Ave, Des Moines, IA 50309",
                "Loss Payee",
            )
        ],
    },
    {
        "key": "ridgeline",
        "customer": "ridgeline",
        "number": "CA-4471-2026",
        "carrier": "Progressive",
        "naic": "24260",
        "type": "commercial_auto",
        "eff": d(-18),
        "exp": d(347),
        "premium": "$44,850.00",
        "address": ("4410 Industrial Pkwy", "Joliet", "IL", "60436"),
        "vehicles": [
            (2021, "Freightliner", "Cascadia", "3AKJHHDR5MSMA1041", "Tractor", 80000),
            (2019, "Kenworth", "T680", "1XKYD49X5KJ2280173", "Tractor", 80000),
            (2023, "Volvo", "VNL 860", "4V4NC9EH6PN6117290", "Tractor", 80000),
            (2020, "Utility", "3000R", "1UYVS2539LU9100452", "Reefer trailer", None),
            (2022, "Great Dane", "Everest", "1GRAA0621NW7203318", "Reefer trailer", None),
        ],
        "drivers": [
            ("Marcus Delgado", "D410-7732-9901", False),
            ("Tanya Whitfield", "W321-5510-4087", False),
            ("Ray Kowalski", "K600-2201-7345", True),
        ],
        "coverages": AUTO_1M + GL + cargo(150_000, 1_000, reefer=150_000),
        "pd": [(0, 2_500), (1, 2_500), (2, 5_000)],
        "interests": [
            (
                "First Plains Equipment Finance",
                "900 Commerce Ave, Des Moines, IA 50309",
                "Loss Payee",
            ),
            (
                "Crossroads Brokerage LLC",
                "77 Transit Way, Columbus, OH 43215",
                "Additional Insured",
            ),
        ],
    },
    {
        "key": "blueox",
        "customer": "blueox",
        "number": "NL-88213",
        "carrier": "Northland Insurance",
        "naic": "24015",
        "type": "commercial_auto",
        "eff": d(-405),
        "exp": d(-40),
        "premium": "$18,960.00",
        "address": ("1822 Stockyard Rd", "Omaha", "NE", "68107"),
        "vehicles": [
            (2018, "Peterbilt", "579", "1XPBDP9X4JD4471902", "Tractor", 80000),
            (2017, "Wabash", "DuraPlate", "1JJV532D9HL1034477", "Dry van trailer", None),
        ],
        "drivers": [("Earl Jennings", "J552-9018-3346", False)],
        "coverages": AUTO_1M[:1] + cargo(250_000, 2_500),
        "pd": [(0, 1_000)],
        "interests": [],
    },
    {
        "key": "sunbelt",
        "customer": "sunbelt",
        "number": "GW-3390127",
        "carrier": "Great West Casualty",
        "naic": "11371",
        "type": "commercial_auto",
        "eff": d(-120),
        "exp": d(245),
        "premium": "$67,300.00",
        "address": ("2250 Loop 820 E", "Fort Worth", "TX", "76112"),
        "vehicles": [
            (2022, "International", "LT625", "3HSDZAPR3NN4112980", "Tractor", 80000),
            (2022, "International", "LT625", "3HSDZAPR5NN4112981", "Tractor", 80000),
            (2020, "Mack", "Anthem", "1M1AN4GY9LM0098215", "Tractor", 80000),
            (2021, "Fontaine", "Revolution", "13N148201M1543307", "Flatbed trailer", None),
            (2021, "Fontaine", "Revolution", "13N148203M1543308", "Flatbed trailer", None),
        ],
        "drivers": [
            ("Luis Ortega", "O118-4452-6609", False),
            ("Denise Carter", "C904-3317-2256", False),
            ("Jamal Hughes", "H227-8864-1170", False),
            ("Pete Rawlins", "R775-0021-9938", False),
        ],
        "coverages": [
            cov(
                "AUTO_LIAB_CSL", F.AUTO_LIABILITY, "Auto Liability", combined_single_limit=2_000_000
            )
        ]
        + GL
        + cargo(100_000, 1_000),
        "pd": [(0, 5_000), (1, 5_000), (2, 5_000)],
        "interests": [
            ("Lone Star Truck Credit", "4100 Alta Mesa Blvd, Fort Worth, TX 76133", "Lienholder")
        ],
    },
    {
        "key": "prairie",
        "customer": "prairie",
        "number": "CN-551902",
        "carrier": "Canal Insurance",
        "naic": None,
        "type": "commercial_auto",
        "eff": d(-305),
        "exp": d(60),
        "premium": None,
        "address": ("315 County Rd 12", "Salina", "KS", None),
        "vehicles": [(2016, "Freightliner", "Columbia", "1FUJGLDR6GLGT3390", "Tractor", 80000)],
        "drivers": [("Owen Brandt", None, False)],
        "coverages": [
            cov("AUTO_LIAB_CSL", F.AUTO_LIABILITY, "Auto Liability", combined_single_limit=750_000)
        ]
        + cargo(100_000, 1_000),
        "pd": [],
        "interests": [],
    },
    {
        "key": "granite",
        "customer": "granite",
        "number": "TRV-GL-20931",
        "carrier": "Travelers",
        "naic": "25658",
        "type": "general_liability",
        "eff": d(-60),
        "exp": d(305),
        "premium": "$6,420.00",
        "address": ("88 Quarry Ln", "Barre", "VT", "05641"),
        "vehicles": [],
        "drivers": [],
        "coverages": GL,
        "pd": [],
        "interests": [
            ("Keystone Lumber Supply", "12 Mill St, Montpelier, VT 05602", "Additional Insured")
        ],
    },
    {
        "key": "harbor",
        "customer": "harbor",
        "number": "PRG-77024419",
        "carrier": "Progressive",
        "naic": "24260",
        "type": "commercial_auto",
        "eff": d(-340),
        "exp": d(25),
        "premium": "$22,780.00",
        "address": ("1 Terminal Island Way", "Long Beach", "CA", "90802"),
        "vehicles": [
            (2019, "Freightliner", "Cascadia Day Cab", "3AKJGEDV1KSKD7736", "Tractor", 80000),
            (2020, "Freightliner", "Cascadia Day Cab", "3AKJGEDV3LSLM2281", "Tractor", 80000),
        ],
        "drivers": [
            ("Hector Ruiz", "R450-6632-8810", False),
            ("Mei Tanaka", "T802-1195-4471", False),
        ],
        "coverages": AUTO_1M[:1]
        + [
            cov(
                "TRAILER_INTERCHANGE_COMP",
                F.PHYSICAL_DAMAGE,
                "Trailer Interchange Comp",
                per_occurrence=40_000,
                deductible=1_000,
            ),
            cov(
                "TRAILER_INTERCHANGE_COLL",
                F.PHYSICAL_DAMAGE,
                "Trailer Interchange Coll",
                per_occurrence=40_000,
                deductible=1_000,
            ),
        ],
        "pd": [(0, 1_000), (1, 1_000)],
        "interests": [],
    },
    {
        "key": "blueox_cargo",
        "customer": "blueox",
        "number": "NL-88213-C",
        "carrier": "Northland Insurance",
        "naic": "24015",
        "type": "cargo",
        "eff": d(-40),
        "exp": d(325),
        "premium": "$3,150.00",
        "address": ("1822 Stockyard Rd", "Omaha", "NE", "68107"),
        "vehicles": [],
        "drivers": [],
        "coverages": cargo(250_000, 2_500),
        "pd": [],
        "interests": [],
    },
]

HOLDERS = [
    (
        "HH EXPRESS INC",
        "6741 Ringgold Rd, Ste C",
        "Chattanooga",
        "TN",
        "37412",
        "certs@hhexpress.example",
    ),
    (
        "Crossroads Brokerage LLC",
        "77 Transit Way",
        "Columbus",
        "OH",
        "43215",
        "compliance@crossroads.example",
    ),
    ("First Plains Equipment Finance", "900 Commerce Ave", "Des Moines", "IA", "50309", ""),
    (
        "Keystone Lumber Supply",
        "12 Mill St",
        "Montpelier",
        "VT",
        "05602",
        "ap@keystonelumber.example",
    ),
    ("Midland Distribution Center", "5500 Warehouse Dr", "Indianapolis", "IN", "46241", ""),
]


def main() -> None:
    engine = create_engine(URL)
    session = get_session(engine)
    try:
        if session.query(Policy).count():
            raise SystemExit("The local database already has policies; not seeding twice.")
        customers = {}
        for key, name in CUSTOMERS.items():
            customer = Customer(full_name=name)
            session.add(customer)
            customers[key] = customer
        session.flush()
        made = {}
        for spec in POLICIES:
            street, city, state, zip_code = spec["address"]
            name = CUSTOMERS[spec["customer"]]
            policy = Policy(
                customer_id=customers[spec["customer"]].id,
                policy_number=spec["number"],
                insured_name=name,
                business_name=name,
                carrier_name=spec["carrier"],
                naic_number=spec["naic"],
                policy_type=spec["type"],
                status="active" if spec["exp"] >= TODAY else "expired",
                premium=spec["premium"],
                effective_date=spec["eff"],
                expiration_date=spec["exp"],
                insured_address=street,
                insured_city=city,
                insured_state_code=state,
                insured_zip=zip_code,
            )
            session.add(policy)
            session.flush()
            vehicles = []
            for year, make, model, vin, vtype, gvw in spec["vehicles"]:
                vehicle = Vehicle(
                    policy_id=policy.id,
                    year=year,
                    make=make,
                    model=model,
                    vin=vin,
                    vehicle_type=vtype,
                    gvw=gvw,
                )
                session.add(vehicle)
                vehicles.append(vehicle)
            session.flush()
            for full_name, license_number, excluded in spec["drivers"]:
                session.add(
                    Driver(
                        policy_id=policy.id,
                        full_name=full_name,
                        license_number=license_number,
                        is_excluded=excluded,
                    )
                )
            for row in spec["coverages"]:
                session.add(Coverage(policy_id=policy.id, **row))
            for index, deductible in spec["pd"]:
                vid = vehicles[index].id
                session.add(
                    Coverage(
                        policy_id=policy.id,
                        vehicle_id=vid,
                        coverage_code="COMP",
                        family=F.PHYSICAL_DAMAGE,
                        type="Comprehensive",
                        deductible=deductible,
                    )
                )
                session.add(
                    Coverage(
                        policy_id=policy.id,
                        vehicle_id=vid,
                        coverage_code="COLL",
                        family=F.PHYSICAL_DAMAGE,
                        type="Collision",
                        deductible=deductible,
                    )
                )
            for iname, address, itype in spec["interests"]:
                session.add(
                    AdditionalInterest(
                        policy_id=policy.id, name=iname, address=address, interest_type=itype
                    )
                )
            session.flush()
            session.refresh(policy)
            families = {row["family"] for row in spec["coverages"]}
            policy.has_auto_liability = F.AUTO_LIABILITY in families
            policy.has_general_liability = F.GENERAL_LIABILITY in families
            seed_policy_master_term_and_baseline(session, policy)
            made[spec["key"]] = policy
        session.add(
            PolicyRelationship(
                policy_id=made["ridgeline"].id,
                related_policy_id=made["ridgeline_prior"].id,
                relationship_type="renewal",
                confidence="confirmed",
            )
        )
        for name, street, city, state, zip_code, email in HOLDERS:
            session.add(
                CoiHolder(
                    tenant_id=1,
                    name=name,
                    name_key=name.lower(),
                    address=street,
                    city=city,
                    state=state,
                    zip=zip_code,
                    email=email,
                )
            )
        session.commit()
        print(
            f"Seeded {len(CUSTOMERS)} customers, {len(POLICIES)} policies, {len(HOLDERS)} holders."
        )
    finally:
        session.close()
        engine.dispose()


if __name__ == "__main__":
    main()
