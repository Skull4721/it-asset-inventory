from app.domain import security
from app.domain.reconcile import normalize_tag, reconcile
from app.domain.security import (
    Role,
    csrf_matches,
    hash_password,
    new_csrf_token,
    password_problems,
    verify_password,
)

# ----------------------------------------------------------------- reconcile


def test_normalize_tag():
    assert normalize_tag("  ns-lt-0001 \n") == "NS-LT-0001"
    assert normalize_tag("ns lt 1") == "NSLT1"


def test_reconcile_sorts_scans_into_buckets():
    rec = reconcile(
        expected={"A1", "A2", "A3"},
        scanned={"a1", "A3 ", "B9", "ZZZ"},
        known={"A1", "A2", "A3", "B9"},
    )
    assert rec.found == ["A1", "A3"]
    assert rec.missing == ["A2"]
    assert rec.misplaced == ["B9"]
    assert rec.unknown == ["ZZZ"]
    assert rec.unexpected == ["B9", "ZZZ"]
    assert round(rec.progress, 3) == 0.667


def test_reconcile_empty_location_is_complete():
    rec = reconcile(set(), set(), set())
    assert rec.progress == 1.0
    assert rec.unexpected == []


def test_reconcile_nothing_scanned():
    rec = reconcile({"A1", "A2"}, set(), {"A1", "A2"})
    assert rec.missing == ["A1", "A2"]
    assert rec.progress == 0.0


# ----------------------------------------------------------------- passwords


def test_hash_and_verify_round_trip():
    stored = hash_password("correct horse battery")
    assert stored.startswith("scrypt$")
    assert verify_password("correct horse battery", stored)
    assert not verify_password("correct horse batterY", stored)


def test_same_password_gets_different_salts():
    assert hash_password("same-password-1") != hash_password("same-password-1")


def test_cost_parameters_are_stored_with_the_hash():
    stored = hash_password("pw-1234567890", n=2**11)
    assert stored.split("$")[1] == str(2**11)
    assert verify_password("pw-1234567890", stored)  # verifies with stored n, not current


def test_hash_uses_current_module_cost(monkeypatch):
    # conftest lowers the cost for speed; production code reads it at call time.
    monkeypatch.setattr(security, "_N", 2**12)
    assert hash_password("x" * 12).split("$")[1] == str(2**12)


def test_malformed_hashes_never_verify():
    for bad in ["", "plain", "md5$1$2$3$4$5", "scrypt$x$8$1$AAAA$BBBB", "scrypt$1024$8$1$!!$??"]:
        assert not verify_password("anything", bad)


def test_password_rules():
    assert password_problems("long-enough-pw") == []
    assert password_problems("short")
    assert password_problems(" padded-password ")


# ----------------------------------------------------------------- csrf + roles


def test_csrf_tokens():
    token = new_csrf_token()
    assert len(token) >= 40
    assert csrf_matches(token, token)
    assert not csrf_matches(token, token + "x")
    assert not csrf_matches(None, token)
    assert not csrf_matches(token, None)
    assert not csrf_matches("", "")


def test_role_ordering():
    assert Role.ADMIN.at_least(Role.TECHNICIAN)
    assert Role.TECHNICIAN.at_least(Role.TECHNICIAN)
    assert not Role.VIEWER.at_least(Role.TECHNICIAN)
    assert not Role.TECHNICIAN.at_least(Role.ADMIN)
