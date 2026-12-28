# Eval asisten AI

115 percakapan WhatsApp sehari-hari (karangan) untuk mengukur bot: mencatat, mengubah, menghapus, mengecek, budget,
pengingat, dan obrolan yang **tidak** boleh mengubah data.

Yang dinilai adalah **isi database** sesudah percakapan, bukan kata-kata bot. Semua yang tidak disebut di kasus harus
tetap sama, jadi klaim palsu ("sudah dicatat") dan pencatatan yang tidak diminta sama-sama gagal.

Kasus `struk/*` memakai foto struk buatan di `evals/photos` (toko dan nominal karangan).

## Lapis 1: router, tanpa LLM
Bagian dari `pytest` (`tests/test_evals`). Mengecek tool yang dibutuhkan ditawarkan pada pesan pertama. Celah yang
sudah diketahui ada di `ROUTER_GAPS` (xfail strict): setelah router diperbaiki, test meminta kasusnya dihapus dari sana.

## Lapis 2: LLM asli
```bash
docker compose -f docker-compose.test.yml up -d --wait
export TEST_DATABASE_URL=postgresql+asyncpg://postgres@127.0.0.1:55432/postgres PYTHONPATH=$PWD/src:$PWD
python -m evals --env-file /path/ke/.env.docker --compare evals/baseline.json   # semua kasus
python -m evals --env-file /path/ke/.env.docker hapus keluar/kopi               # sebagian
```
- Dari `--env-file` hanya `NINEROUTER_*` yang dipakai. Database selalu database sekali pakai di `TEST_DATABASE_URL`.
- Satu putaran penuh sekitar 3 menit dan **500 ribu token**, dari kuota 9router yang sama dengan bot live. Saat model
  pertama kena batas, 9router pindah ke model lain (termasuk Claude); laporan menyebut model yang menjawab.
- Jawaban LLM berubah-ubah. Selisih 1-3 kasus belum berarti apa-apa; ulangi kelompoknya sebelum menyimpulkan.
- Hasil lengkap (percakapan, tool, token) ada di `evals/results/`, tidak masuk git.

## Baseline
`baseline.json`, 2026-12-28: **115/115 (100%)**, naik dari 64/84 sebelum perbaikan klaim palsu, beberapa transaksi
dalam satu pesan, hapus, dan koreksi. Gabungan beberapa putaran per kelompok; yang dijalankan dua kali memakai hasil terakhir.
Perbarui bila perubahan bot memang menaikkan angkanya.

## Menambah kasus
Tambahkan `Case` di `cases.py`. Sumber terbaik: pesan nyata yang dijawab salah, dengan nama dan nominal diganti.
