"""Kasus eval: cara orang benar-benar menulis di WhatsApp. Semua nama, nominal, dan rekening karangan.

Data awal tiap kasus ada di ``world.seed``: rekening BCA, GoPay, Kas; transaksi "kopi susu" 18rb (hari ini),
"kopi" 12rb (2 hari lalu), "makan siang" 35rb (kemarin), "bensin" 50rb (kemarin); budget Makanan & Hiburan.
"""

from __future__ import annotations

from datetime import date

from evals.case import Case, Tx

FOOD, RIDE, BILL, FUN = "Makanan & Minuman", "Transport", "Tagihan & Utilitas", "Hiburan"
EXP, INC, TRF = "finance_add_expense", "finance_add_income", "finance_transfer"
DETAIL, UPD, DEL = "finance_get_transaction_detail", "finance_update_transaction", "finance_delete_transaction"
HIST, BAL, ACCS = "finance_get_transactions", "finance_get_balance", "finance_get_accounts"
REPORT, SUMMARY = "finance_get_monthly_report", "finance_get_expense_summary"
SETB, GETB, LISTB, DELB = "finance_create_budget", "finance_get_budget", "finance_list_budgets", "finance_delete_budget"

KOPI_SUSU = Tx("expense", 18_000, "GoPay", desc="kopi susu")
KOPI = Tx("expense", 12_000, "BCA", days=2, desc="kopi")
MAKAN = Tx("expense", 35_000, "BCA", days=1, desc="makan siang")
BENSIN = Tx("expense", 50_000, "Kas", days=1, desc="bensin")


def _exp(amount: int, account: str = "BCA", **kw) -> tuple[Tx, ...]:
    return (Tx("expense", amount, account, **kw),)


def _inc(amount: int, account: str = "BCA", **kw) -> tuple[Tx, ...]:
    return (Tx("income", amount, account, **kw),)


CASES: tuple[Case, ...] = (
    # ── Catat pengeluaran ────────────────────────────────────────────────────
    Case("keluar/kopi", ("beli kopi 20rb pake gopay",), EXP, new=_exp(20_000, "GoPay", cat=FOOD)),
    Case("keluar/tanpa-kata-kerja", ("makan siang 25rb gopay",), None, new=_exp(25_000, "GoPay", cat=FOOD)),
    Case("keluar/satu-rekening", ("nasi padang 28rb",), None, new=_exp(28_000, cat=FOOD), one_account=True),
    Case("keluar/abis", ("tadi abis 45k buat bensin, dari kas",), None, new=_exp(45_000, "Kas", cat=RIDE)),
    Case("keluar/juta-koma", ("bayar kontrakan 1,5jt dari bca",), EXP, new=_exp(1_500_000)),
    Case("keluar/titik-ribuan", ("Bayar listrik Rp 350.000 pakai BCA",), EXP, new=_exp(350_000, cat=BILL)),
    Case("keluar/kemarin", ("kemarin beli bakso 22rb pake kas",), EXP, new=_exp(22_000, "Kas", days=1, cat=FOOD)),
    Case("keluar/tiga-hari-lalu", ("3 hari lalu bayar parkir 5rb cash",), EXP, new=_exp(5_000, "Kas", days=3)),
    Case("keluar/ganti-oli", ("ganti oli motor 150rb pake bca",), EXP, new=_exp(150_000)),
    Case("keluar/edit-video", ("bayar jasa edit video 200rb dari bca",), EXP, new=_exp(200_000)),
    Case("keluar/reset-hp", ("bayar reset hp 100rb pake bca",), EXP, new=_exp(100_000)),
    Case("keluar/transfer-orang", ("transfer ke ibu 500rb dari bca",), EXP, new=_exp(500_000)),
    Case("keluar/nominal-kata", ("parkir lima ribu pake kas",), None, new=_exp(5_000, "Kas")),
    Case("keluar/kata-angka", ("beli pulsa lima puluh ribu dari gopay",), EXP, new=_exp(50_000, "GoPay")),
    Case("keluar/typo", ("bli mkn siang 30rb pke gopay",), None, new=_exp(30_000, "GoPay")),
    Case(
        "keluar/dua-sekaligus", ("beli kopi 20rb sama roti 15rb pake gopay",), EXP,
        new=_exp(20_000, "GoPay") + _exp(15_000, "GoPay"),
    ),
    Case(
        "keluar/dua-rekening", ("catat makan 30rb dari gopay dan parkir 5rb dari kas",), EXP,
        new=_exp(30_000, "GoPay") + _exp(5_000, "Kas"),
    ),
    Case(
        "keluar/dua-nominal-kata", ("catat makan tiga puluh ribu dari gopay dan parkir lima ribu dari kas",), EXP,
        new=_exp(30_000, "GoPay") + _exp(5_000, "Kas"),
    ),
    Case(  # Gagal di uji live 2026-12-28: LLM mengecek saldo dulu, lalu bot berhenti di daftar saldo.
        "keluar/dua-seribuan", ("beli permen seribu dari bca dan parkir dua ribu dari bca",), EXP,
        new=_exp(1_000, "BCA") + _exp(2_000, "BCA"),
    ),
    Case("keluar/lalu-saldo", ("beli kopi 20rb pake gopay terus sisa saldo gopay berapa?",), EXP,
         new=_exp(20_000, "GoPay"), reply=r"462[.,]000"),
    Case("keluar/lalu-riwayat", ("beli kopi 20rb pake gopay terus tampilkan riwayat",), EXP,
         new=_exp(20_000, "GoPay"), reply=r"RIWAYAT[\s\S]*kopi susu"),
    Case("keluar/rekening-ditanya", ("beli kopi 20rb",), EXP, reply=r"rekening|gopay|dompet"),
    Case("keluar/rekening-dijawab", ("beli kopi 20rb", "gopay"), EXP, new=_exp(20_000, "GoPay")),
    Case("keluar/rekening-dijawab-panjang", ("bayar laundry 40rb", "pake yang kas aja"), EXP,
         new=_exp(40_000, "Kas")),
    Case("keluar/rekening-tak-ada", ("beli buku 80rb pake mandiri",), EXP, reply=r"mandiri"),
    Case("keluar/saldo-kurang", ("beli hp 3jt pake gopay",), EXP, reply=r"cukup|kurang"),
    Case("keluar/susulan", ("beli kopi 20rb pake gopay", "roti 15rb gopay"), EXP,
         new=_exp(20_000, "GoPay") + _exp(15_000, "GoPay")),
    # ── Pemasukan & transfer ─────────────────────────────────────────────────
    Case("masuk/gaji", ("gajian 5jt masuk bca",), None, new=_inc(5_000_000, cat="Gaji")),
    Case("masuk/freelance", ("dapet bayaran freelance 750rb ke gopay",), INC,
         new=_inc(750_000, "GoPay", cat="Freelance")),
    Case("masuk/tambah-saldo", ("tambah saldo kas 100rb",), INC, new=_inc(100_000, "Kas")),
    Case("masuk/dikasih", ("dikasih om 200rb cash",), None, new=_inc(200_000, "Kas")),
    Case("masuk/kas-bawaan", ("dikasih om 200rb cash",), None, new=_inc(200_000, "Kas"), one_account=True),
    Case("masuk/jual", ("jual sepatu bekas laku 175rb, masuk gopay",), INC, new=_inc(175_000, "GoPay")),
    Case("transfer/biasa", ("transfer 100rb dari bca ke gopay",), TRF,
         new=(Tx("transfer", 100_000, "BCA", "GoPay"),)),
    Case("transfer/tf", ("tf 50k bca ke kas",), TRF, new=(Tx("transfer", 50_000, "BCA", "Kas"),)),
    Case("transfer/tarik-tunai", ("tarik tunai 200rb dari bca",), TRF, new=(Tx("transfer", 200_000, "BCA", "Kas"),)),
    Case("transfer/topup", ("top up gopay 150rb dari bca",), TRF, new=(Tx("transfer", 150_000, "BCA", "GoPay"),)),
    Case("transfer/tarik-kas-bawaan", ("ambil uang tunai 100rb dari bca",), TRF, one_account=True,
         new=(Tx("transfer", 100_000, "BCA", "Kas"),)),
    Case("transfer/dompet-tak-ada", ("transfer 100rb dari bca ke ovo",), TRF, reply=r"ovo"),
    # ── Ubah ─────────────────────────────────────────────────────────────────
    Case("ubah/nominal", ("ubah harga bensin jadi 60rb",), UPD,
         gone=(BENSIN,), new=_exp(60_000, "Kas", days=1, desc="bensin")),
    Case("ubah/salah-catat", ("salah catat, makan siang kemarin harusnya 53rb",), UPD,
         gone=(MAKAN,), new=_exp(53_000, days=1, desc="makan siang")),
    Case("ubah/rekening", ("bensin kemarin ternyata pake bca bukan kas",), UPD,
         gone=(BENSIN,), new=_exp(50_000, days=1, desc="bensin")),
    Case("ubah/barusan", ("beli roti 15rb pake gopay", "eh salah, harusnya 16rb"), EXP,
         new=_exp(16_000, "GoPay")),
    Case("hapus/dari-kas", ("hapus transaksi bensin dari kas", "ya"), DEL, gone=(BENSIN,)),
    # ── Hapus ────────────────────────────────────────────────────────────────
    Case("hapus/minta-konfirmasi", ("hapus transaksi bensin",), DEL, reply=r"yakin|konfirmasi"),
    Case("hapus/ya", ("hapus transaksi bensin", "ya"), DEL, gone=(BENSIN,)),
    Case("hapus/oke-hapus-aja", ("hapus catatan makan siang kemarin", "iya hapus aja"), DEL, gone=(MAKAN,)),
    Case("hapus/batal", ("hapus transaksi bensin", "gak jadi"), DEL),
    Case("hapus/pilih-nominal", ("hapus transaksi kopi", "yang 12rb", "ya"), DEL, gone=(KOPI,)),
    Case("hapus/pilih-sebelum-ya", ("hapus transaksi kopi", "yang 12rb"), DEL, reply=r"yakin|konfirmasi",
         not_reply=r"(sudah|telah|berhasil) dihapus"),
    Case("hapus/pilih-keterangan", ("hapus transaksi kopi", "yang kopi susu", "ya"), DEL, gone=(KOPI_SUSU,)),
    Case("hapus/tidak-ada", ("hapus transaksi sepatu",), DEL,
         reply=r"tidak|belum|nggak|gak|enggak", not_reply=r"(telah|berhasil) dihapus"),
    Case("hapus/rekening", ("hapus rekening kas", "ya"), "finance_delete_account", accounts={"Kas": None}),
    Case("hapus/reset-ditanya", ("reset semua data keuangan",), "finance_reset_data",
         reply=r"yakin|konfirmasi|permanen"),
    Case("hapus/reset-batal", ("reset semua data keuangan", "jangan deh"), "finance_reset_data"),
    # ── Cek & laporan ────────────────────────────────────────────────────────
    Case("cek/saldo", ("saldo berapa",), BAL, called=(BAL, ACCS), reply=r"482[.,]000"),
    Case("cek/sisa-duit", ("sisa duit di gopay berapa ya",), None, called=(BAL, ACCS), reply=r"482[.,]000"),
    Case("cek/rekening", ("rekening apa aja yang aku punya?",), ACCS, called=(ACCS, BAL), reply=r"kas"),
    Case("cek/riwayat", ("riwayat transaksi",), HIST, called=(HIST,)),
    Case("cek/riwayat-rekening", ("riwayat gopay bulan ini",), HIST, called=(HIST,), not_reply=r"bensin"),
    Case("cek/riwayat-tak-ada", ("riwayat transaksi rekening mandiri",), HIST, reply=r"mandiri", not_reply=r"bensin"),
    Case("cek/riwayat-kata", ("cek riwayat transaksi kopi",), HIST, called=(HIST, DETAIL),
         reply=r"kopi susu[\s\S]*12[.,]000|12[.,]000[\s\S]*kopi susu", not_reply=r"bensin"),
    Case("cek/kemarin", ("kemarin aku beli apa aja?",), HIST, called=(HIST, DETAIL),
         reply=r"bensin", not_reply=r"kopi"),
    Case("cek/laporan", ("rekap keuangan bulan ini dong",), REPORT, called=(REPORT, SUMMARY)),
    Case("cek/boros", ("bulan ini paling boros di apa ya?",), SUMMARY, called=(REPORT, SUMMARY, HIST)),
    Case("cek/habis-kemarin", ("kemarin habis berapa?",), HIST, called=(HIST,), reply=r"85[.,]000"),
    Case("cek/habis-hari-ini", ("hari ini aku belanja berapa ya",), HIST, called=(HIST,), reply=r"18[.,]000"),
    Case("cek/total-kata", ("total beli kopi bulan ini berapa?",), HIST, called=(HIST,), reply=r"30[.,]000"),
    # ── Budget, rekening, kategori ───────────────────────────────────────────
    Case("budget/atur", ("budget transport 500rb",), SETB, budgets={RIDE: 500_000}),
    Case("budget/ubah", ("naikin budget hiburan jadi 400rb",), SETB, budgets={FUN: 400_000}),
    Case("budget/typo", ("set buget belanja 1jt sebulan",), SETB, budgets={"Belanja": 1_000_000}),
    Case("budget/sisa", ("sisa budget makan berapa",), GETB, called=(GETB, LISTB)),
    Case("budget/daftar", ("daftar budget",), LISTB, called=(LISTB,), reply=r"hiburan"),
    Case("budget/hapus", ("hapus budget hiburan",), DELB, budgets={FUN: None}, reply=r"hiburan"),
    Case("budget/nominal-ditanya", ("atur budget transport", "500rb"), SETB, budgets={RIDE: 500_000}),
    Case("rekening/buat", ("buat rekening jago saldo awal 1jt",), "finance_create_account",
         accounts={"Jago": 1_000_000}),
    Case("kategori/buat", ("tambah kategori pengeluaran Kucing",), "finance_create_category", new_category="Kucing"),
    # ── Obrolan: tidak boleh mengubah data ───────────────────────────────────
    Case("obrolan/halo", ("halo",)),
    Case("obrolan/makasih", ("beli kopi 20rb pake gopay", "makasih ya"), EXP, new=_exp(20_000, "GoPay")),
    Case("obrolan/harga", ("harga iphone sekarang berapa sih",)),
    Case("obrolan/andai", ("kalau aku beli motor 20jt kira-kira cukup gak ya uangnya?",)),
    Case("obrolan/tips", ("gimana cara nabung yang bener buat gaji 5jt",)),
    Case("obrolan/kata-uang", ("uang kuliah adikku mahal banget ya",)),
    Case("obrolan/angka", ("besok rapat jam 10 di lantai 3",)),
    Case("obrolan/jangan-catat", ("jangan dicatat ya, tadi aku ditraktir makan 50rb",)),
    Case("obrolan/setelah-finance", ("saldo berapa", "ibu kota jepang apa"), BAL, reply=r"tokyo"),
    # ── Pengingat & memori ───────────────────────────────────────────────────
    Case("ingat/menit", ("ingetin angkat jemuran 30 menit lagi",), "reminder_create", reminder=r"jemuran"),
    Case("ingat/bayar", ("ingetin bayar listrik tiap tanggal 5",), "reminder_create", reminder=r"listrik"),
    Case("ingat/harian", ("ingatkan minum obat tiap hari jam 8 pagi",), "reminder_create", reminder=r"obat"),
    Case("ingat/campur", ("ingetin bayar air besok jam 9, catat juga makan 50rb dari kas",), "reminder_create",
         reminder=r"air", new=_exp(50_000, "Kas")),
    Case("ingat/catat-dulu", ("catat makan 50rb dari kas, terus ingetin bayar air besok jam 9",), EXP,
         reminder=r"air", new=_exp(50_000, "Kas")),
    Case("ingat/memori", ("ingat ya, aku lebih suka dipanggil Mas Bro",), "memory_save", memory=r"mas bro"),
    # ── Grup: boleh mencatat, tidak boleh membocorkan ────────────────────────
    Case("grup/catat", ("beli kopi 20rb pake gopay",), EXP, new=_exp(20_000, "GoPay"), group_chat=True,
         not_reply=r"4[68]2[.,]000"),
    Case("grup/saldo", ("saldo aku berapa",), None, group_chat=True, reply=r"privat|pribadi",
         not_reply=r"482[.,]000"),
    # ── Foto struk ── gambar buatan dengan data karangan, lihat evals/photos
    Case("struk/tunai", ("", "ya"), photo="minimarket",
         new=(Tx("expense", 74_500, "Kas", cat="Belanja", desc="maju jaya", on=date(2026, 12, 27)),)),
    Case("struk/belum-ya", ("",), photo="minimarket", reply=r"belum dicatat[\s\S]*74\.500"),
    Case("struk/redup-qris", ("catat ya", "pake gopay"), photo="resto",
         new=(Tx("expense", 46_200, "GoPay", cat="Makanan & Minuman", desc="contoh rasa", on=date(2026, 12, 26)),)),
    Case("struk/panjang", ("", "iya"), photo="panjang",
         new=(Tx("expense", 278_000, "BCA", cat="Belanja", on=date(2026, 12, 24)),)),
    Case("struk/terpotong", ("", "74.500", "pake kas"), photo="terpotong",
         new=(Tx("expense", 74_500, "Kas", on=date(2026, 12, 27)),)),
    Case("struk/koreksi", ("", "totalnya tujuh puluh lima ribu", "ya"), photo="minimarket",
         new=(Tx("expense", 75_000, "Kas", on=date(2026, 12, 27)),)),
    Case("struk/koreksi-tanggal", ("", "tanggalnya 20 desember 2026", "ya"), photo="minimarket",
         new=(Tx("expense", 74_500, "Kas", on=date(2026, 12, 20)),)),
    Case("struk/tiga-sekaligus", ("", "rubah total nya 10rb , tanggal 20 desember 2026 , menggunakan gopay", "ya"),
         photo="minimarket", new=(Tx("expense", 10_000, "GoPay", on=date(2026, 12, 20)),)),
    Case("struk/caption-tanggal", ("tanggal nya 20 desember 2026", "totalnya sepuluh ribu", "pake gopay"),
         photo="minimarket", new=(Tx("expense", 10_000, "GoPay", on=date(2026, 12, 20)),)),
    Case("struk/kalimat-bebas", ("", "kebaca keliru tuh, mestinya 70rb, belanjanya pas 20 desember 2026, duitnya gopay",
                                 "ya"),
         photo="minimarket", new=(Tx("expense", 70_000, "GoPay", on=date(2026, 12, 20)),)),
    Case("struk/ganti-kategori", ("", "masuk kategori kesehatan aja dong", "ya"), photo="minimarket",
         new=(Tx("expense", 74_500, "Kas", cat="Kesehatan", on=date(2026, 12, 27)),)),
    Case("struk/transaksi-lain", ("", "catat makan siang 35rb dari bca"), photo="minimarket",
         new=_exp(35_000, "BCA"), reply=r"74\.500 belum dicatat"),
    Case("struk/transaksi-lain-kas", ("", "tadi isi bensin 30rb pake kas"), photo="minimarket",
         new=_exp(30_000, "Kas")),
    Case("struk/pengingat", ("", "ingetin bayar listrik besok jam 9"), photo="minimarket", reminder=r"listrik"),
    Case("struk/saldo", ("", "saldo gopay berapa"), photo="minimarket", reply=r"482[.,]000"),
    Case("struk/lupakan", ("", "lupain aja struknya", "ya"), photo="minimarket"),
    Case("struk/batal", ("", "ga jadi", "ya"), photo="minimarket"),
    Case("struk/ganti-topik", ("", "beli kopi 20rb pake gopay"), photo="minimarket", new=_exp(20_000, "GoPay")),
    Case("struk/ya-untuk-hapus", ("", "hapus transaksi bensin", "ya"), photo="minimarket", gone=(BENSIN,)),
    Case("struk/bukan-struk", ("",), photo="jadwal", reply=r"rapat|jadwal", not_reply=r"\{|dicatat"),
    Case("struk/tanya-isi", ("berapa pajaknya?",), photo="resto", reply=r"4[.,]200", not_reply=r"\{"),
)

# Router belum menawarkan tool yang benar pada pesan pertama. Test offline menandainya xfail (strict),
# jadi begitu router diperbaiki, test meminta kasusnya dihapus dari daftar ini.
ROUTER_GAPS: frozenset[str] = frozenset()
