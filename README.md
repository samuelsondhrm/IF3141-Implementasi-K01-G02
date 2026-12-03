# IF3141-Implementasi-K01-G02

**Sistem Informasi Operasional Terintegrasi berbasis Odoo Community** untuk **Unlimited Billiard & Cafe**.
IF3141 Sistem Informasi · Kelas K01 · Kelompok G02.

## Identitas Kelompok

Kelompok **G02**, kelas **K01**.

| Nama | NIM |
|---|---|
| Samuelson Dharmawan Tanuraharja | 13524001 |
| Nicholas Wise Saragih Sumbayak | 13524037 |
| Syaqina Octavia Rizha | 13524088 |
| Michael James Liman | 13524106 |
| Ega Luthfi Rais | 13524115 |
| Rasyad Satyatma | 13524142 |

## Deskripsi

Unlimited Billiard & Cafe sudah memiliki POS yang mencatat waktu bermain dan pesanan. Namun data POS itu terputus dari stok Kitchen, pembelian, dan rekap kas. Akibatnya Manajer harus merekonsiliasi secara manual sebelum penggajian, stok tidak diketahui secara *real-time*, dan selisih kas tidak bisa ditelusuri ke *shift* tertentu. **Sistem Informasi Operasional Terintegrasi berbasis Odoo Community** (solusi SL-01) menyatukan pencatatan itu dalam satu basis data. Fungsi POS lama (*open table* per menit, tagihan gabungan) dipindahkan ke platform baru, bukan diciptakan dari nol.

Sistem dibangun di atas Odoo 17.0 Community dengan modul standar `point_of_sale`, `pos_restaurant`, `pos_loyalty`, `pos_mrp`, `purchase_stock`, `contacts`, dan `l10n_id`. Pesanan F&B per meja, resep (BoM kit), pembelian dengan persetujuan Manajer, sesi kas, program poin, dan laporan memakai fitur bawaan yang dikonfigurasi. Kebutuhan yang tidak tersedia di Odoo dibuat sebagai satu modul kustom, `custom_addons/unlimited_billiard` (versi `17.0.3.0.1`, mengikuti M4 revisi final), yang juga memuat seluruh data awal dan akun demo. Modul ini berisi:

| Fitur | Model / komponen | FR |
|---|---|---|
| Empat peran bisnis (Owner baca-saja, Admin, Kitchen, Manajer Operasional); batas Owner ditegakkan di server; audit perubahan peran; Manajer tidak bisa memberi hak Administrator teknis | `security/ub_security.xml`, `models/akses.py`, `ub.audit.akses` | FR-14, FR-11 |
| **Simpan Pesanan**: butir tersimpan di server dan bahan resep langsung dipotong (per butir, tepat sekali) sebelum tiket dikirim dan sebelum bayar; tambah/kurang qty memotong/mengembalikan selisihnya; batal setelah diolah tidak mengembalikan bahan | `ub.item.pesanan`, `ub.mutasi.stok`, `static/src/simpan_pesanan.*` | FR-01, FR-03 |
| Tiket Kitchen: record per tiket (butir baru/batal), status kirim + retry aman, cetak ulang bertanda **CETAK ULANG**, konfirmasi olah oleh Kitchen; printer disimulasikan (gambar) | `ub.tiket.kitchen`, `controllers/kitchen_ticket.py` | FR-02, FR-03 |
| Sesi meja: tombol *Mulai/Selesai Sesi*, status meja di denah, tarif per segmen jam WIB, rincian segmen dibekukan saat sesi ditutup, satu sesi aktif per meja (index DB), tutup sesi aman diulang, pembayaran ditolak bila sesi belum beres; batas jam tarif dan cakupan member diatur Manajer di pricelist (**Aturan Sewa Meja**) dengan validasi tumpang tindih; *popup* tutup sesi menampilkan rincian per periode tarif | `ub.sesi.meja`, `ub.sesi.meja.segmen`, `static/src/sesi_meja_button.*`, `static/src/denah_status_meja.*` | FR-08, FR-09, FR-13 |
| Kas per *shift*: kas awal wajib, selisih kas wajib keterangan, transaksi sesi tertutup terkunci, koreksi Manajer sebagai catatan kompensasi, rekap tunai/EDC/QRIS; sesi yang dikoreksi Manajer berstatus **Dikoreksi** di sesi dan di Rekap Kas per Shift | ekstensi `pos.session`, `ub.koreksi.kas`, `ub.laporan.kas` | FR-10 |
| Penerimaan barang: Kitchen mencatat qty, Admin mencocokkan faktur (nomor, qty, harga per baris) lalu validasi; harga pokok AVCO; PO ditolak Manajer dengan alasan kembali ke Draf | ekstensi `stock.picking`, `stock.move`, `purchase.order` | FR-07, FR-06 |
| *Stock opname* Kitchen (terkunci setelah diajukan, validasi tepat sekali); setiap bahan wajib ditandai **Dihitung** sebelum diajukan (tombol **Tandai Semua Dihitung** tersedia dan pemakaiannya tercatat di *chatter*). Serah terima *shift*: penanda bermasalah, catatan penerima, penanda *Tanpa Serah Terima Terkonfirmasi*, final terkunci dengan keterangan pasca-final lewat *chatter* | `ub.stock.opname`, `ub.serah.terima.shift` | FR-04, FR-05 |
| Audit harga: perubahan aturan harga dan harga/diskon di luar aturan (wajib alasan Manajer) tercatat *immutable* | `ub.audit.harga`, menu **Operasional › Audit Harga**, `static/src/alasan_harga.*` | FR-13, FR-14 |
| Pelanggan & keanggotaan: persetujuan data di semua jalur (menu, POS, API), nomor ponsel unik, keanggotaan per pembayaran (perpanjangan disambung), poin 1/Rp10.000 dibulatkan ke bawah dan dibukukan sekali, riwayat poin; anonimisasi lewat permintaan → keputusan Manajer, *cron* retensi (nonaktif sampai durasi ditetapkan) | `ub.keanggotaan`, ekstensi `res.partner`, `ub.riwayat.poin`, `ub.permintaan.anonimisasi` | FR-12 |
| Laporan Owner/Manajer: rekap kas per shift, penjualan, pembelian, selisih *stock opname*, keanggotaan, saldo & riwayat poin (filter + export) | menu **Unlimited Billiard › Laporan** | FR-11 |

## Cara Menjalankan

Prasyarat: Docker Desktop (sudah berjalan) dan Git.

1. Clone repo, lalu buat `.env` dan ubah `POSTGRES_PASSWORD` di dalamnya:
   ```bash
   git clone https://github.com/samuelsondhrm/IF3141-Implementasi-K01-G02.git
   cd IF3141-Implementasi-K01-G02
   cp .env.example .env        # Windows: copy .env.example .env
   ```
   Hasil: folder repo terbentuk dan `.env` berisi kredensial database.

   ![Langkah 1](docs/readme/step1.png)

2. Pasang modul (sekali, ±2 menit). Perintah ini sekaligus menyalakan database:
   ```bash
   docker compose run --rm web odoo -d odoo_app -i unlimited_billiard --without-demo=all --stop-after-init
   ```
   Hasil: log diakhiri `Modules loaded.` dan `Registry loaded`, tanpa baris `ERROR`.

   ![Langkah 2](docs/readme/step2.png)

3. Jalankan Odoo:
   ```bash
   docker compose up -d
   ```
   Hasil: container `db` (*healthy*) dan `web` berstatus *Up* di port 8069.

   ![Langkah 3](docs/readme/step3.png)

4. Buka http://localhost:8069 dan masuk dengan salah satu akun di bawah, misalnya `rina.admin` / `unlimited123`.

   ![Halaman login](docs/readme/step4_login.png)

   Hasil: Admin masuk ke **Point of Sale** dan melihat kasir **Kasir Admin**. Tekan *New Session* untuk membuka sesi kas dan denah meja.

   ![Dashboard Point of Sale](docs/readme/step4_dashboard.png)

Langkah 2 harus dijalankan **sebelum** `docker compose up -d`. Container `web` membuat database `odoo_app` kosong begitu menyala, sehingga instalasi yang berjalan bersamaan bisa gagal. Untuk mengulang dari awal dengan data demo yang bersih: `docker compose down -v`, lalu ulangi langkah 2–3.

## Akun Demo

Semua akun memakai kata sandi **`unlimited123`** (hanya untuk lingkungan demo; diset saat instalasi, tidak di-reset saat upgrade). Setiap akun bisnis memegang satu grup di kategori **Unlimited Billiard & Cafe** (Settings › Users).

| Aktor | Login | Nama | Grup | Akses utama |
|---|---|---|---|---|
| A-01 Admin (siang) | `rina.admin` | Rina Kartika | Admin | POS (Simpan Pesanan, Order, bayar), pelanggan & permintaan anonimisasi, draf PO, cocokkan faktur & validasi *Receipt*, cetak ulang tiket |
| A-01 Admin (malam) | `dimas.admin` | Dimas Pratama | Admin | sama dengan Rina |
| A-02 Kitchen (siang) | `ujang.kitchen` | Ujang Suherman | Kitchen | *stock opname*, serah terima, tiket & konfirmasi olah, isi qty diterima, pantau stok/*Replenishment* |
| A-02 Kitchen (malam) | `fajar.kitchen` | Fajar Nugraha | Kitchen | sama dengan Ujang |
| A-03 Manajer Operasional | `bayu.manajer` | Bayu Santoso | Manajer Operasional | semua akses operasional + *Approve*/tolak PO, validasi *stock opname*, koreksi sesi kas, keputusan anonimisasi, ubah aturan harga (jam & tarif), ubah harga POS dengan alasan, baca Audit Harga, master data, peran pengguna bisnis |
| A-04 Owner | `hendra.owner` | Hendra Wijaya | Owner (baca-saja) | hanya **Unlimited Billiard › Laporan** (baca, filter, export); tidak bisa mengubah data dan tidak bisa membaca stok/pemakaian bahan |
| Akun nonaktif (uji FR-14) | `lina.admin` | Lina Marlina | tidak bisa login |
| Administrator teknis | `admin` | — | kata sandi `admin`, hanya untuk pemeliharaan |

Pelanggan demo: Andi Saputra (member aktif), Sinta Maharani (member kedaluwarsa), Rizky Ramadhan (bukan member), Pelanggan Umum.

## Alur Pesanan (Simpan → Order → Bayar)

1. Admin memilih meja, menekan **Mulai Sesi**, lalu menambah menu.
2. **Simpan Pesanan** mengirim pesanan ke server. Notifikasi "Pesanan tersimpan" baru muncul setelah server menjawab; saat itu bahan resep sudah dipotong (lihat **Unlimited Billiard › Operasional › Mutasi Bahan POS**). Bila koneksi putus, POS menampilkan "Pesanan belum tersimpan … stok BELUM dipotong" dan tiket tidak dikirim.
3. **Order** selalu menyimpan dulu, baru mengirim tiket ke Kitchen. Bila tiket gagal, perubahan tidak ditandai terkirim; tekan **Order** lagi (tiket yang sama dipakai ulang, stok tidak berubah).
4. Kitchen membuka **Unlimited Billiard › Operasional › Tiket Kitchen** dan menekan **Tandai Sudah Diolah**. Pengurangan/hapus butir sebelum diolah mengembalikan bahan; setelah diolah tidak.
5. **Selesai Sesi** menampilkan rincian periode tarif (jam, menit, tarif, biaya) dan total untuk diperiksa sebelum dikonfirmasi; setelah dikonfirmasi baris Sewa Meja ditambahkan beserta rincian segmen tarif. Bila koneksi putus setelah sesi ditutup, tombol berubah menjadi **Tagihkan Sewa**. Pembayaran ditolak server bila sesi masih berjalan, sewa belum/berlebih ditagih, atau pembayaran kurang.

## Perintah Lain

| Keperluan | Perintah |
|---|---|
| Lihat log | `docker compose logs -f web` |
| Berhenti (data tetap) | `docker compose down` |
| Berhenti dan **menghapus data** | `docker compose down -v` |
| Upgrade modul setelah `git pull` | backup dulu (`scripts/export_db.sh`), `docker compose stop web`, `docker compose run --rm web odoo -d odoo_app -u unlimited_billiard --stop-after-init`, lalu `docker compose up -d` |
| Jalankan test modul | `docker compose run --rm web odoo -d odoo_test -i unlimited_billiard --test-enable --test-tags /unlimited_billiard --stop-after-init --without-demo=all` |
| Backup / restore database | `scripts/export_db.sh`, `scripts/import_db.sh` (Windows: `.cmd`) |

Catatan:

- Gunakan `docker compose run --rm web odoo ...`, bukan `exec`, karena hanya `run` yang memakai koneksi database dari `.env`.
- Test *tour* browser (`tests/test_ui_qa.py`, skenario Handoff 03 TC-OPN-04, TC-PRICE-04/05, TC-SHF-03, TC-TBL-03) butuh Chrome. Image `odoo:17` tidak memuatnya, jadi ketujuh test itu tercatat *skipped*. Untuk menjalankannya, build `docker build -t ub-odoo-chrome:17 -f scripts/odoo-chrome.Dockerfile scripts`, lalu jalankan argumen `odoo ...` yang sama lewat image itu: `docker run --rm --network <nama-project>_default -e HOST=db -e USER=<POSTGRES_USER> -e PASSWORD=<POSTGRES_PASSWORD> -v ./config:/etc/odoo -v ./custom_addons:/mnt/extras-addons ub-odoo-chrome:17 odoo -d odoo_test ...` (`docker compose up -d db` dulu).
- Untuk menjalankan test kedua kalinya pada `odoo_test` yang sama, ganti `-i` dengan `-u`. Di Git Bash Windows, awali dengan `MSYS_NO_PATHCONV=1` agar `/unlimited_billiard` tidak diubah menjadi path Windows.
- Uji coba tanpa menyentuh database kerja: tambahkan `-p <nama_lain>` (mis. `docker compose -p ubuji run --rm web odoo -d ub_uji ...`) supaya volume dan database terpisah.
- **Upgrade dari 17.0.1.x** (migrasi `migrations/17.0.2.0.0`): akun demo dipindah ke satu grup bisnis (hak berlebih lama, mis. Owner = Inventory/Purchase Administrator, dicabut), ACL lama dihapus, akun demo tanpa email/kata sandi dilengkapi, kata sandi yang sudah ada tidak diubah. Pesanan lunas lama tidak dipotong ulang; pesanan draf lama dipotong bahannya saat disimpan/dibayar berikutnya (jumlahnya tercatat di log upgrade). Nomor ponsel ganda pada data lama ditandai `ub_duplikat_legacy`, tidak digabung otomatis.
- **Upgrade dari 17.0.2.x** (migrasi `migrations/17.0.3.0.0`): jam Aturan Sewa Meja keempat pricelist bawaan diisi (10.30–14.30 Early Time, member sampai 19.00) hanya bila belum diatur, sehingga tagihan tidak berubah; baris *stock opname* lama ditandai Dihitung.
- **Upgrade dari 17.0.3.0.0** (migrasi `migrations/17.0.3.0.1`): logo Unlimited Billiard & Cafe (`static/img/logo.png`) dipasang sebagai logo perusahaan utama (struk POS, laporan PDF, login, email), menimpa logo yang ada.

## Batasan Implementasi

- Berjalan lokal di Docker. Rancangan produksi (VPS, M3 TW-05/AR-02) belum di-*deploy*, jadi QR-03 (POS luring) dan QR-04 (kinerja cetak) belum diuji. Saat luring, POS tidak bisa menyimpan pesanan ke server, sehingga stok tidak dipotong dan tiket tidak dikirim sampai koneksi kembali.
- Printer Kitchen disimulasikan: tiket disimpan sebagai gambar di **Unlimited Billiard › Operasional › Tiket Kitchen**. Alamat printer diset ke `localhost:8069`; bila `ODOO_PORT` diubah, ubah juga *Proxy IP* Printer Kitchen.
- Tombol **Alasan Harga** (termasuk penolakan tanpa alasan dan diskon oleh Admin) dan *popup* rincian periode tarif teruji lewat *browser tour* (butuh image uji ber-Chrome, lihat catatan test). Patch JS POS lain (Simpan Pesanan, tiket, consent pelanggan, tagih ulang sewa) baru dicek sintaks sebagai ES module dan API Odoo 17-nya; perilaku servernya teruji lewat test otomatis, tampilannya lewat uji manual di handoff QA.
- Alasan pembatalan butir dari POS dicatat sebagai teks standar ("Dikurangi/dihapus dari pesanan POS") beserta akun dan waktunya; POS bawaan tidak meminta alasan per butir.
- Kas seharusnya = kas awal + penerimaan tunai bersih (setelah kembalian) ± kas masuk/keluar. Koreksi Manajer adalah catatan kompensasi beralasan yang menandai sesi **Dikoreksi**; transaksi dan jurnal sesi tertutup tidak diubah dan tidak ada jurnal akuntansi baru.
- Perubahan jam aturan sewa berlaku untuk sesi yang ditutup setelah disimpan; tagihan yang sudah ditutup memakai snapshot tarifnya. Perubahan nilai tarif terjadwal memakai tanggal mulai baris pricelist.
- Tanpa modul `pos_hr`, persetujuan Manajer atas harga di luar aturan dilakukan dengan Manajer sendiri mengubah harga dari akunnya dan mengisi alasan (tombol **Alasan Harga**); POS tidak menyediakan PIN Manajer di sesi Admin. Pesanan yang harganya sudah disetujui Manajer tetap bisa dibayar oleh Admin.
- Pengaturan POS *restrict price control* hanya menonaktifkan tombol **Price** bagi Admin; tombol **% Disc** bawaan Odoo 17 tetap aktif, tetapi diskon dari Admin ditolak server saat pesanan disimpan atau dibayar (pesanan kembali bisa diedit).
- UC-14 langkah 9 meminta setiap bahan dihitung. Tombol **Tandai Semua Dihitung** adalah kompromi untuk demo: bahan yang belum diisi dianggap sama dengan stok sistem, dan akun serta jumlah bahannya dicatat di *chatter* opname.
- Durasi retensi data pelanggan belum ditetapkan: parameter `unlimited_billiard.retensi_bulan` = 0 (nonaktif). Anonimisasi tidak menjangkau backup database/filestore di luar Odoo.
- Refund pesanan memakai jalur retur stok bawaan Odoo; poin refund dikurangi tanpa membuat saldo negatif.

## Kesimpulan dan Saran

### Kesimpulan

1. **Data operasional tidak lagi terputus.** Pesanan meja, sewa meja, parkir, dan pembayaran tercatat dalam satu POS yang memotong stok bahan sesuai resep saat butir disimpan, tepat sekali per butir. Pembelian, penerimaan barang, dan laporan memakai basis data yang sama, sehingga Manajer tidak perlu merekonsiliasi penjualan dengan pemakaian bahan secara manual (PR-03).
2. **Selisih kas dapat ditelusuri per *shift*.** Setiap sesi kasir mencatat kas awal, kas akhir, dan selisihnya atas nama kasir yang bertugas (FR-10).
3. **Stok Kitchen menjadi *real-time* dan serah terima menjadi baku.** *Stock opname* dengan validasi Manajer, serah terima *shift* untuk bahan kritis, dan peringatan stok minimum yang langsung membuat draf PO menjawab PR-05.
4. **Tarif dan keanggotaan berjalan otomatis.** Sesi meja menghitung biaya per menit dan memilih tarif Early Time atau member sendiri, sehingga promo jam siang dan manfaat member konsisten tanpa ubah harga manual (PE-01).
5. **Hak akses per peran** (Admin, Kitchen, Manajer Operasional, Owner baca-saja) ditegakkan di server, termasuk untuk panggilan RPC, sehingga tindakan sensitif seperti mengubah harga, memvalidasi *stock opname*, menyetujui PO, dan menganonimkan pelanggan tidak bisa dilewati lewat antarmuka.

Pendekatan *hybrid* (memakai fitur standar Odoo dan hanya mengustom yang menjawab akar masalah) membuat seluruh FR-01 s.d. FR-14 dapat direalisasikan dengan satu modul kustom. Masalah ketergantungan pada Manajer (PR-01) dan *booking*/daftar tunggu (PR-04) berada di luar lingkup sistem.

### Saran

1. *Deploy* ke VPS sesuai rancangan produksi dan uji POS luring (QR-03) serta kinerja cetak (QR-04) di perangkat kasir sebenarnya.
2. Hubungkan printer Kitchen fisik melalui IoT Box atau *proxy* ESC/POS untuk menggantikan tiket yang saat ini disimpan sebagai gambar.
3. Tetapkan durasi retensi data pelanggan bersama Owner, lalu isi parameter `unlimited_billiard.retensi_bulan`.
4. Kembangkan modul *booking* meja dan daftar tunggu (PR-04) sebagai tahap berikutnya, memanfaatkan data sesi meja yang sudah ada.
5. Atur bahasa antarmuka ke Bahasa Indonesia dan format Rupiah tanpa desimal saat *go-live* (sebelum ada transaksi), karena jumlah desimal mata uang tidak bisa dikurangi setelah ada jurnal.

## Troubleshooting

- **Port 8069 terpakai**: ubah `ODOO_PORT` di `.env`, lalu `docker compose up -d`.
- **`variable is missing a value`**: `.env` belum dibuat atau belum diisi.
- **`Failed to initialize database` saat langkah 2**: `docker compose up -d` sempat dijalankan lebih dulu. Jalankan `docker compose down -v`, lalu ulangi dari langkah 2.
- **Setelah `git pull`, Odoo kosong / database hilang**: sejak volume Docker diberi awalan nama folder, clone lama masih menyimpan data di volume `odoo-db-data` dan `odoo-web-data`. Pindahkan sekali saja (ganti `if3141-implementasi-k01-g02` dengan nama folder repo dalam huruf kecil, cek dengan `docker volume ls`; di Git Bash awali tiap perintah dengan `MSYS_NO_PATHCONV=1`):
  ```bash
  docker compose down
  docker run --rm -v odoo-db-data:/lama -v if3141-implementasi-k01-g02_odoo-db-data:/baru postgres:16-alpine sh -c "cp -a /lama/. /baru/"
  docker run --rm -v odoo-web-data:/lama -v if3141-implementasi-k01-g02_odoo-web-data:/baru postgres:16-alpine sh -c "cp -a /lama/. /baru/"
  docker compose up -d
  ```
  Bila data lama tidak diperlukan, cukup ulangi langkah 2–3. Setelah data terverifikasi, volume lama boleh dihapus: `docker volume rm odoo-db-data odoo-web-data`.
- **Modul tidak muncul**: pastikan langkah 3 dijalankan, atau aktifkan Developer Mode lalu **Apps › Update Apps List**.
- **Skrip `.sh` error `\r`**: pastikan file memakai LF (`.gitattributes` sudah mengaturnya; clone ulang bila perlu).
