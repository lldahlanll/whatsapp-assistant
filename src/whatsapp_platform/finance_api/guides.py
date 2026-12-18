"""Isi panduan aplikasi HP. Dikirim lewat API supaya ikut berubah saat perintah bot berubah, tanpa update aplikasi.

Setiap perintah di sini harus juga tertulis di panduan `!finance help` (dicek tes).
"""

from whatsapp_platform.finance_api.schemas import Guide, GuideExample

GUIDES: dict[str, Guide] = {
    "budget": Guide(
        title="Cara atur budget",
        examples=[
            GuideExample(label="Atur atau ubah budget", command="!finance budget makan 1jt"),
            GuideExample(label="Cek progres satu budget", command="!finance budget makan"),
            GuideExample(label="Lihat semua budget bulan ini", command="!finance budget"),
            GuideExample(label="Hapus budget", command="!finance budget hapus makan"),
            GuideExample(label="Kategori baru untuk budget", command="!finance kategori tambah keluar Kopi"),
        ],
        notes=[
            "Ganti nama kategori dan nominalnya sebelum mengirim.",
            "Budget berulang otomatis tiap bulan sampai dihapus.",
            "Bot mengirim peringatan saat pemakaian melewati 80% dan 100%.",
            'Bisa juga dengan bahasa biasa, misalnya "budget makan bulan ini 1 juta".',
        ],
    ),
}
