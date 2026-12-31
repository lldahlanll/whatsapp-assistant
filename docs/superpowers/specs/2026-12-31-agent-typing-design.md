# Desain: status mengetik selama `!agent` bekerja

Tanggal: 2026-12-31. Status: selesai, sudah dicoba pemilik di HP.

**Tujuan.** Selama riset berjalan, chat menampilkan "sedang mengetik..." sampai hasil datang, supaya terasa natural.

**Perilaku**

- Menyala saat riset berjalan (bukan saat antre), berhenti sebelum hasil/kegagalan dikirim atau setelah dibatalkan.
- Sinyal diperbarui tiap 10 detik, karena HP penerima menghapusnya sendiri setelah beberapa puluh detik dan setiap
  kali ada pesan masuk dari bot. Balasan AI biasa memakai mekanisme yang sama.
- Sinyal yang gagal terkirim tidak mengganggu riset atau balasan.
- Pesan "Tugas #12 diterima" tetap ada karena memuat nomor untuk membatalkan.

**Pilihan.** Sinyal berkala (dipilih); sinyal sekali di awal (hilang di tengah riset lama); pesan progres (chat ramai).

**Efek samping.** Bot online selama status tampil, sehingga HP pemilik nomor bot tidak mendapat notifikasi selama itu.

**Langkah**

1. `application/services/typing_indicator.py`: `TypingIndicator(gateway, chat_jid, refresh_seconds=10)`, context manager.
2. `NeonizeGateway`: catat chat yang mengetik sebagai himpunan, bukan hitungan, supaya sinyal ulang tidak dihitung
   dobel. Jika riset dan balasan AI berada di chat yang sama, sinyal berkala berikutnya menyalakannya lagi.
3. `AIMessageHandler` dan `AgentService` memakai `TypingIndicator`; `AgentWorker.stop()` ikut mematikannya.
4. Tes unit tiap langkah, lalu dicoba di HP sebelum push.
