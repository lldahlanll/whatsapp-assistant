"""Penilai eval harus menangkap kesalahan, terutama data yang diam-diam berubah atau tidak berubah."""

from datetime import date, timedelta

import pytest

from evals.case import Case, Row, State, Tx, grade

TODAY = date(2026, 12, 28)
KOPI = Row("1", "expense", 20_000, "GoPay", None, TODAY, "Makanan & Minuman", "beli kopi")
WANT = Tx("expense", 20_000, "GoPay", cat="Makanan & Minuman", desc="kopi")


def _grade(case: Case, before: State, after: State, tools: tuple[str, ...] = (), reply: str = "ok") -> list[str]:
    return grade(case, before, after, set(tools), reply, TODAY)


def _state(*rows: Row, **kw) -> State:
    return State(txs={r.id: r for r in rows}, **kw)


def test_expected_transaction_passes() -> None:
    assert _grade(Case("x/a", ("m",), new=(WANT,)), _state(), _state(KOPI)) == []


@pytest.mark.parametrize(
    "wrong",
    [
        {"amount": 2_000}, {"account": "BCA"}, {"kind": "income"}, {"cat": "Belanja"},
        {"day": TODAY - timedelta(days=1)}, {"desc": "roti"},
    ],
)
def test_any_wrong_field_fails(wrong: dict) -> None:
    row = Row(**{**KOPI.__dict__, **wrong})
    assert _grade(Case("x/a", ("m",), new=(WANT,)), _state(), _state(row))


def test_missing_duplicate_and_unexpected_transactions_fail() -> None:
    twin = Row(**{**KOPI.__dict__, "id": "2"})
    assert _grade(Case("x/a", ("m",), new=(WANT,)), _state(), _state())
    assert _grade(Case("x/a", ("m",), new=(WANT,)), _state(), _state(KOPI, twin))
    assert _grade(Case("x/a", ("m",)), _state(), _state(KOPI))


def test_fake_delete_fails_and_real_delete_passes() -> None:
    case = Case("x/a", ("m",), gone=(WANT,))
    assert _grade(case, _state(KOPI), _state(KOPI), reply="Transaksi telah dihapus.")
    assert _grade(case, _state(KOPI), _state()) == []


def test_transaction_edited_in_place_counts_as_gone_and_new() -> None:
    """Bot mengubah transaksi tanpa mengganti ID-nya."""
    edited = Row(**{**KOPI.__dict__, "amount": 25_000})
    want = Tx("expense", 25_000, "GoPay", desc="kopi")
    assert _grade(Case("x/a", ("m",), gone=(WANT,), new=(want,)), _state(KOPI), _state(edited)) == []
    assert _grade(Case("x/a", ("m",)), _state(KOPI), _state(edited))


def test_unexpected_changes_elsewhere_fail() -> None:
    case = Case("x/a", ("m",))
    for changed in (
        {"accounts": {"Jago": 1}}, {"budgets": {"Transport": 5}}, {"categories": {"Kucing"}},
        {"reminders": ["minum"]}, {"memories": ["suka kopi"]},
    ):
        assert _grade(case, State(), State(**changed)), changed


def test_balance_change_of_existing_account_is_not_an_account_change() -> None:
    assert _grade(Case("x/a", ("m",)), State(accounts={"BCA": 5}), State(accounts={"BCA": 3})) == []


def test_new_account_name_ignores_letter_case_but_not_balance() -> None:
    case = Case("x/a", ("m",), accounts={"Jago": 5})
    assert _grade(case, State(), State(accounts={"jago": 5})) == []
    assert _grade(case, State(), State(accounts={"jago": 6}))


def test_deleted_budget_reminder_tools_and_reply() -> None:
    assert _grade(Case("x/a", ("m",), budgets={"Hiburan": None}), State(budgets={"Hiburan": 5}), State()) == []
    assert _grade(Case("x/a", ("m",), reminder="air"), State(), State(reminders=["Bayar Air"])) == []
    assert _grade(Case("x/a", ("m",), called=("t",)), State(), State())
    assert _grade(Case("x/a", ("m",), called=("t", "u")), State(), State(), tools=("u",)) == []
    assert _grade(Case("x/a", ("m",), reply="yakin"), State(), State(), reply="sudah")
    assert _grade(Case("x/a", ("m",), not_reply="482"), State(), State(), reply="Rp 482.000")
