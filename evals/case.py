"""Bentuk satu kasus eval dan penilaiannya."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta


@dataclass(frozen=True)
class Tx:
    """Transaksi yang diharapkan. ``cat``/``desc`` None = tidak dinilai; ``days`` = berapa hari yang lalu."""

    kind: str
    amount: int
    account: str
    to: str | None = None
    days: int = 0
    cat: str | None = None
    desc: str | None = None
    on: date | None = None  # tanggal pasti, untuk struk di evals/photos

    def matches(self, row: Row, today: date) -> bool:
        return (
            (self.kind, self.amount, self.account, self.to) == (row.kind, row.amount, row.account, row.to)
            and row.day == (self.on or today - timedelta(days=self.days))
            and (self.cat is None or self.cat == row.cat)
            and (self.desc is None or self.desc.lower() in (row.desc or "").lower())
        )


@dataclass(frozen=True)
class Row:
    """Transaksi aktif yang benar-benar ada di database."""

    id: str
    kind: str
    amount: int
    account: str
    to: str | None
    day: date
    cat: str | None
    desc: str | None


@dataclass
class State:
    """Isi data satu user."""

    txs: dict[str, Row] = field(default_factory=dict)
    accounts: dict[str, int] = field(default_factory=dict)
    budgets: dict[str, int] = field(default_factory=dict)
    categories: set[str] = field(default_factory=set)
    reminders: list[str] = field(default_factory=list)
    memories: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Case:
    """Satu percakapan. Semua yang tidak disebut diharapkan TIDAK berubah di database.

    say: pesan user berurutan. offer: tool yang wajib ditawarkan router pada pesan pertama.
    new/gone: transaksi yang muncul/hilang (mengubah transaksi = satu gone + satu new).
    accounts/budgets: nilai akhir yang berubah, None = dihapus. called: minimal satu tool ini sukses.
    reply/not_reply: regex untuk balasan terakhir.
    """

    id: str
    say: tuple[str, ...]
    offer: str | None = None
    new: tuple[Tx, ...] = ()
    gone: tuple[Tx, ...] = ()
    accounts: Mapping[str, int | None] = field(default_factory=dict)
    budgets: Mapping[str, int | None] = field(default_factory=dict)
    new_category: str | None = None
    reminder: str | None = None
    memory: str | None = None
    called: tuple[str, ...] = ()
    reply: str | None = None
    not_reply: str | None = None
    one_account: bool = False
    group_chat: bool = False
    photo: str | None = None  # nama file di evals/photos; say[0] menjadi caption-nya

    @property
    def group(self) -> str:
        return self.id.split("/")[0]


def _match_all(expected: tuple[Tx, ...], actual: list[Row], today: date) -> bool:
    left = list(actual)
    for tx in expected:
        found = next((r for r in left if tx.matches(r, today)), None)
        if found is None:
            return False
        left.remove(found)
    return not left


def _changes(before: Mapping[str, int], after: Mapping[str, int]) -> dict[str, int | None]:
    return {k: after.get(k) for k in before.keys() | after.keys() if before.get(k) != after.get(k)}


def _describe(rows: list[Row]) -> str:
    return ", ".join(
        f"{r.kind} {r.amount} {r.account}{'→' + r.to if r.to else ''} {r.day} [{r.cat}] {r.desc!r}" for r in rows
    ) or "tidak ada"


def grade(case: Case, before: State, after: State, succeeded: set[str], reply: str, today: date) -> list[str]:
    """Daftar kesalahan; kosong = lulus."""
    problems: list[str] = []
    # Baris dibandingkan utuh: transaksi yang diubah di tempat (ID sama) terhitung hilang lalu muncul.
    new = [r for i, r in after.txs.items() if before.txs.get(i) != r]
    gone = [r for i, r in before.txs.items() if after.txs.get(i) != r]
    if not _match_all(case.new, new, today):
        problems.append(f"transaksi baru: {_describe(new)}")
    if not _match_all(case.gone, gone, today):
        problems.append(f"transaksi hilang: {_describe(gone)}")

    # Saldo rekening lama ikut berubah karena transaksi; di sini hanya rekening yang muncul/hilang.
    acc = {k: v for k, v in _changes(before.accounts, after.accounts).items() if v is None or k not in before.accounts}
    if {k.lower(): v for k, v in acc.items()} != {k.lower(): v for k, v in case.accounts.items()}:
        problems.append(f"rekening berubah: {acc}")
    if (budgets := _changes(before.budgets, after.budgets)) != dict(case.budgets):
        problems.append(f"budget berubah: {budgets}")
    if (cats := after.categories ^ before.categories) != ({case.new_category} if case.new_category else set()):
        problems.append(f"kategori berubah: {sorted(cats)}")
    for label, want, old, now in (
        ("pengingat", case.reminder, before.reminders, after.reminders),
        ("memori", case.memory, before.memories, after.memories),
    ):
        added = list((Counter(now) - Counter(old)).elements())
        if (len(added) != 1 or not re.search(want, added[0], re.I)) if want else added:
            problems.append(f"{label} baru: {added}")

    if case.called and not succeeded & set(case.called):
        problems.append(f"tool sukses: {sorted(succeeded) or 'tidak ada'}")
    if case.reply and not re.search(case.reply, reply, re.I):
        problems.append(f"balasan tidak memuat /{case.reply}/")
    if case.not_reply and re.search(case.not_reply, reply, re.I):
        problems.append(f"balasan memuat /{case.not_reply}/")
    return problems
