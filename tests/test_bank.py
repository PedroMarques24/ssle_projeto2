import pytest

from ssle2.bank import Ledger, LedgerError


def test_deposit_updates_balance():
    ledger = Ledger()
    result = ledger.apply({"op": "deposit", "account": "europe", "amount": 20}, "t1")
    assert ledger.balance("europe") == 120
    assert result["replay"] is False


def test_withdraw_rejects_negative_balance():
    ledger = Ledger()
    with pytest.raises(LedgerError):
        ledger.apply({"op": "withdraw", "account": "asia", "amount": 200}, "t1")
    assert ledger.balance("asia") == 100


def test_transfer_is_atomic():
    ledger = Ledger()
    with pytest.raises(LedgerError):
        ledger.apply({"op": "transfer", "source": "europe", "destination": "asia", "amount": 500}, "t1")
    assert ledger.balance("europe") == 100
    assert ledger.balance("asia") == 100
    ledger.apply({"op": "transfer", "source": "europe", "destination": "asia", "amount": 30}, "t2")
    assert ledger.balance("europe") == 70
    assert ledger.balance("asia") == 130


def test_transaction_ids_apply_exactly_once():
    ledger = Ledger()
    first = ledger.apply({"op": "deposit", "account": "europe", "amount": 10}, "t1")
    replayed = ledger.apply({"op": "deposit", "account": "europe", "amount": 10}, "t1")
    assert first["replay"] is False
    assert replayed["replay"] is True
    assert ledger.balance("europe") == 110
    assert len(ledger.applied) == 1


def test_invalid_operations_are_rejected():
    ledger = Ledger()
    for op in (
        {"op": "steal", "account": "europe", "amount": 1},
        {"op": "deposit", "account": "europe", "amount": 0},
        {"op": "deposit", "account": "europe", "amount": -5},
        {"op": "transfer", "source": "europe", "destination": "europe", "amount": 1},
    ):
        with pytest.raises(LedgerError):
            ledger.apply(op, "tx")


def test_digest_reflects_state():
    a, b = Ledger(), Ledger()
    assert a.digest() == b.digest()
    a.apply({"op": "deposit", "account": "africa", "amount": 1}, "t1")
    assert a.digest() != b.digest()
