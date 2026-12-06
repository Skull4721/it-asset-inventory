"""Deterministic demo data: a three-site veterinary group with about 150 assets.

All names, emails and serial numbers are invented. Data goes through the same service
functions the web app uses, so the change log and assignment history are realistic.
"""

from __future__ import annotations

import random
import string
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.lifecycle import Status, WipeMethod
from app.domain.security import Role
from app.models import Asset, AssetType, Department, Location, Person
from app.services import assets as asset_service
from app.services import inventory as inventory_service
from app.services import people as people_service
from app.services import users as user_service

DEMO_USERS: list[tuple[str, str, Role]] = [
    ("admin", "admin-demo-pass", Role.ADMIN),
    ("tech", "tech-demo-pass", Role.TECHNICIAN),
    ("viewer", "viewer-demo-pass", Role.VIEWER),
]

LOCATIONS = [
    ("NS", "Northside Animal Emergency Hospital"),
    ("WG", "Westgate Veterinary Clinic"),
    ("RV", "Riverside Veterinary Specialists"),
]
DEPARTMENTS = [
    "Emergency & Critical Care",
    "Surgery",
    "Diagnostic Imaging",
    "Laboratory",
    "Front Desk",
    "Practice Management",
]
# code, name, refresh years, tag prefix, warranty years
TYPES = [
    ("laptop", "Laptop", 4, "LT", 3),
    ("desktop", "Desktop", 5, "DT", 3),
    ("monitor", "Monitor", 7, "MN", 3),
    ("printer", "Printer", 6, "PR", 1),
    ("phone", "Phone", 3, "PH", 1),
    ("network", "Network device", 7, "NW", 5),
    ("tablet", "Tablet", 3, "TB", 1),
]
MODELS = {
    "laptop": [
        ("Dell", "Latitude 5440", 1150),
        ("Lenovo", "ThinkPad T14 Gen 3", 1290),
        ("HP", "EliteBook 840 G9", 1240),
    ],
    "desktop": [
        ("Dell", "OptiPlex 7010", 860),
        ("HP", "EliteDesk 800 G6", 910),
        ("Dell", "Precision 3660 (X-ray workstation)", 2350),
    ],
    "monitor": [("Dell", "P2422H", 210), ("LG", "27BN65Q", 260), ("Dell", "U2723QE", 520)],
    "printer": [
        ("HP", "LaserJet Pro M404dn", 330),
        ("Brother", "HL-L6200DW", 290),
        ("Zebra", "ZD421 label printer", 480),
    ],
    "phone": [("Yealink", "T54W desk phone", 180), ("Apple", "iPhone 13 (on-call)", 630)],
    "network": [
        ("Ubiquiti", "UniFi U6 Pro access point", 160),
        ("Cisco Meraki", "MX68 firewall", 900),
        ("Netgear", "GS308 switch", 70),
    ],
    "tablet": [("Apple", "iPad 9th gen (check-in kiosk)", 330), ("Samsung", "Galaxy Tab A8", 230)],
}
# Per-location counts of each type: (NS, WG, RV) = 60 + 45 + 45 = 150 assets.
MIX = {
    "laptop": (16, 11, 12),
    "desktop": (12, 9, 9),
    "monitor": (12, 9, 9),
    "printer": (5, 4, 4),
    "phone": (8, 6, 6),
    "network": (4, 3, 3),
    "tablet": (3, 3, 2),
}
FIRST = [
    "Avery",
    "Jordan",
    "Riley",
    "Morgan",
    "Casey",
    "Taylor",
    "Jamie",
    "Quinn",
    "Reese",
    "Dakota",
    "Skyler",
    "Rowan",
    "Emerson",
    "Hayden",
    "Parker",
    "Sawyer",
    "Finley",
    "Logan",
    "Kendall",
    "Blake",
    "Cameron",
    "Drew",
    "Elliot",
    "Harper",
    "Jesse",
]
LAST = [
    "Alvarez",
    "Brennan",
    "Castillo",
    "Dawson",
    "Ellis",
    "Fischer",
    "Garrison",
    "Holloway",
    "Ibarra",
    "Jansen",
    "Kowalski",
    "Lindqvist",
    "Mercer",
    "Nakamura",
    "Okafor",
    "Pruitt",
    "Quintero",
    "Ramsey",
    "Sorensen",
    "Tran",
    "Underwood",
    "Vance",
    "Whitaker",
    "Yoder",
]
PEOPLE_PER_LOCATION = (18, 13, 13)
ASSIGNABLE_TYPES = {"laptop", "desktop", "phone", "tablet", "monitor"}


def _serial(rng: random.Random, make: str) -> str:
    return make[:2].upper() + "".join(rng.choices(string.ascii_uppercase + string.digits, k=9))


def seed(db: Session, today: date, rng_seed: int = 4721) -> dict[str, int]:
    rng = random.Random(rng_seed)

    users = [user_service.create_user(db, None, u, p, r) for u, p, r in DEMO_USERS]
    admin, tech = users[0], users[1]

    locations = [Location(code=c, name=n) for c, n in LOCATIONS]
    departments = [Department(name=n) for n in DEPARTMENTS]
    types = {
        code: AssetType(code=code, name=name, refresh_years=yrs) for code, name, yrs, *_ in TYPES
    }
    db.add_all([*locations, *departments, *types.values()])
    db.commit()

    # People
    names = [(f, la) for f in FIRST for la in LAST]
    rng.shuffle(names)
    people_by_loc: dict[int, list[Person]] = {loc.id: [] for loc in locations}
    i = 0
    for loc, count in zip(locations, PEOPLE_PER_LOCATION, strict=True):
        for _ in range(count):
            first, last = names[i]
            i += 1
            dept = rng.choice(departments)
            person = people_service.create_person(
                db,
                tech,
                full_name=f"{first} {last}",
                email=f"{first}.{last}{i}@example-vet.test".lower(),
                department_id=dept.id,
                location_id=loc.id,
            )
            people_by_loc[loc.id].append(person)

    # Assets
    prefix = {code: p for code, _, _, p, _ in TYPES}
    warranty_years = {code: w for code, *_, w in TYPES}
    specs = []
    for type_code, per_loc in MIX.items():
        for loc, count in zip(locations, per_loc, strict=True):
            for n in range(1, count + 1):
                make, model, base_cost = rng.choice(MODELS[type_code])
                purchased = today - timedelta(days=rng.randint(20, int(7.5 * 365)))
                specs.append(
                    {
                        "type_code": type_code,
                        "tag": f"{loc.code}-{prefix[type_code]}-{n:04d}",
                        "serial": _serial(rng, make),
                        "asset_type_id": types[type_code].id,
                        "make": make,
                        "model": model,
                        "location_id": loc.id,
                        "department_id": rng.choice(departments).id,
                        "purchase_date": purchased,
                        "purchase_cost_cents": int(base_cost * rng.uniform(0.92, 1.08)) * 100
                        + rng.choice([0, 49, 99]),
                        "warranty_end": purchased + timedelta(days=365 * warranty_years[type_code]),
                        "notes": None,
                    }
                )
    # A handful of warranties ending soon, so the 30/60/90 day alerts have content.
    eligible = [s for s in specs if s["type_code"] in {"laptop", "desktop", "network"}]
    for k, spec in enumerate(rng.sample(eligible, 9)):
        spec["purchase_date"] = today - timedelta(days=3 * 365 - 10 * (k + 1))
        spec["warranty_end"] = today + timedelta(days=8 + 9 * k)

    created: list[tuple[Asset, str]] = [
        (asset_service.create_asset(db, tech, spec), spec["type_code"]) for spec in specs
    ]

    # Old kit gets retired, and some of that has already been disposed of properly.
    retired = 0
    disposed = 0
    for asset, type_code in created:
        refresh = types[type_code].refresh_years
        age_years = (today - asset.purchase_date).days / 365 if asset.purchase_date else 0
        if age_years > refresh + 1.5 and rng.random() < 0.7:
            asset_service.change_status(
                db, tech, asset, Status.RETIRED, today=today, note="replaced in refresh cycle"
            )
            retired += 1
            if rng.random() < 0.5:
                method = (
                    WipeMethod.NO_STORAGE
                    if type_code in {"monitor", "network"}
                    else rng.choice([WipeMethod.NIST_PURGE, WipeMethod.PHYSICAL_DESTRUCTION])
                )
                asset_service.change_status(
                    db,
                    admin,
                    asset,
                    Status.DISPOSED,
                    today=today,
                    wipe_method=method.value,
                    disposal_reference=f"ECYCLE-{today.year}-{rng.randint(1000, 9999)}",
                )
                disposed += 1

    # Check out most end-user hardware to people at the same site.
    deployed = 0
    for asset, type_code in created:
        if asset.status != Status.IN_STOCK.value or type_code not in ASSIGNABLE_TYPES:
            continue
        if rng.random() < 0.72:
            person = rng.choice(people_by_loc[asset.location_id])
            if asset.department_id != person.department_id:  # cost moves with the user
                data = {k: getattr(asset, k) for k in asset_service.ASSET_COLUMNS}
                asset_service.update_asset(
                    db, tech, asset, data | {"department_id": person.department_id}
                )
            asset_service.check_out(db, tech, asset, person, note="issued at onboarding")
            deployed += 1

    # Some hardware is out for repair, still assigned to its user.
    in_service = [a for a, _ in created if a.status == Status.DEPLOYED.value]
    for asset in rng.sample(in_service, 5):
        asset_service.change_status(
            db,
            tech,
            asset,
            Status.IN_REPAIR,
            today=today,
            note=rng.choice(
                ["cracked screen", "battery swelling", "keyboard failure", "will not boot"]
            ),
        )

    # Past physical audits: most active assets were seen in the last ~10 months, some not
    # for well over a year (or never).
    for asset, _ in created:
        if asset.status in (Status.RETIRED.value, Status.DISPOSED.value):
            continue
        roll = rng.random()
        if roll < 0.85:
            asset.last_seen_on = today - timedelta(days=rng.randint(30, 300))
        elif roll < 0.95:
            asset.last_seen_on = today - timedelta(days=rng.randint(400, 700))
    db.commit()

    # People who left; a few still have hardware out, which shows on the alerts page.
    leavers = 0
    for loc in locations:
        holders = [
            p
            for p in people_by_loc[loc.id]
            if db.scalar(select(Asset.id).where(Asset.assigned_person_id == p.id))
        ]
        returned, not_returned = rng.sample(holders, 2)
        # A clean offboarding: hardware checked in before the leaving date is recorded.
        for asset in people_service.current_assets(db, returned.id):
            if asset.status == Status.DEPLOYED.value:
                asset_service.check_in(db, tech, asset, note="returned at exit interview")
            else:
                asset_service.check_in(db, tech, asset, note="collected from repair desk")
        people_service.mark_left(db, tech, returned, today - timedelta(days=rng.randint(20, 90)))
        # And one that slipped through: still holding hardware after leaving.
        people_service.mark_left(db, tech, not_returned, today - timedelta(days=rng.randint(3, 30)))
        leavers += 2

    # A finished audit at Westgate and an in-progress one at Riverside.
    wg, rv = locations[1], locations[2]
    done = inventory_service.start(db, tech, wg)
    for tag in done.expected_tags:
        if rng.random() < 0.93:
            inventory_service.scan(db, tech, done, tag)
    inventory_service.complete(db, tech, done, today)

    live = inventory_service.start(db, tech, rv)
    for tag in rng.sample(live.expected_tags, int(len(live.expected_tags) * 0.6)):
        inventory_service.scan(db, tech, live, tag)
    inventory_service.scan(db, tech, live, "NS-MN-0003")  # wandered over from Northside
    inventory_service.scan(db, tech, live, "RV-OLD-0117")  # sticker from a previous system

    return {
        "users": len(users),
        "locations": len(locations),
        "people": sum(len(v) for v in people_by_loc.values()),
        "assets": len(created),
        "deployed": deployed,
        "retired": retired,
        "disposed": disposed,
        "leavers": leavers,
        "inventory audits": 2,
    }
