# AbsenQR — Sistem Manajemen Tugas & Absensi Digital Berbasis QR Code

Aplikasi web (Python + Flask + SQLite) yang berjalan penuh di **localhost**.

## Fitur
**Absensi QR**
- QR sesi **dinamis**: berganti otomatis tiap 10–300 detik (token HMAC), jadi tangkapan layar yang dibagikan cepat kedaluwarsa.
- Mahasiswa absen lewat scanner kamera di aplikasi, atau kamera bawaan HP (tautan konfirmasi).
- Kartu QR pribadi mahasiswa (bertanda tangan) yang bisa dipindai dosen sebagai cadangan.
- Status otomatis Hadir / Terlambat; koreksi manual (Izin, Sakit, Alpa) dengan catatan.
- Geofence opsional (radius dari titik kelas, rumus haversine).
- Layar dosen *live*: QR, hitung mundur, dan daftar hadir real-time.
- Sesi bisa ditutup, dibuka ulang, dihapus; rekap per sesi diunduh CSV.

**Manajemen tugas**
- Tugas per kelas: tenggat, prioritas, nilai maksimal, izin/larang pengumpulan terlambat.
- Mahasiswa mengumpulkan teks dan/atau file (maks 10 MB, ekstensi dibatasi), bisa kirim ulang sebelum dinilai.
- Dosen menilai + umpan balik; notifikasi otomatis ke dosen dan mahasiswa.

**Kelas, laporan, admin**
- Kelas dengan kode bergabung; dosen juga bisa menambah mahasiswa via NIM/username.
- Dashboard per peran (admin, dosen, mahasiswa), grafik Chart.js.
- Rekap matriks absensi dan nilai tugas → **Excel (.xlsx)**, CSV, cetak.
- Admin: CRUD pengguna, impor CSV massal, reset password, nonaktifkan akun, log aktivitas (audit).

**Keamanan**: hash password (scrypt), CSRF di semua form & API, kontrol akses berbasis peran per objek, pembatasan percobaan login, file upload diacak namanya, redirect `next` divalidasi.

## Menjalankan
```bash
python -m venv .venv
# Windows: .venv\Scripts\activate      Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
python run.py --seed        # --seed hanya perlu pertama kali (mengisi data demo)
```
Buka http://localhost:5000

| Peran | Username | Password |
|---|---|---|
| Admin | `admin` | `admin123` |
| Dosen | `dosen1` / `dosen2` | `dosen123` |
| Mahasiswa | `mhs1` … `mhs12` | `mhs123` |

Ganti password akun demo sebelum dipakai sungguhan, atau mulai tanpa `--seed` lalu buat akun sendiri.

## Mencoba dengan HP (satu Wi-Fi dengan laptop)
```bash
python run.py --host 0.0.0.0 --https
```
- Buka alamat LAN yang tercetak di terminal (mis. `https://192.168.1.10:5000`) dari HP. Peringatan sertifikat itu normal (self-signed), lanjutkan saja.
- **Kamera di browser hanya aktif di `localhost` atau HTTPS.** Karena itu `--https` diperlukan agar scanner dalam aplikasi bisa dipakai dari HP.
- Tanpa HTTPS tetap bisa: scan QR layar dosen memakai **kamera bawaan HP**, lalu tekan *Konfirmasi kehadiran*; atau tempel tautan di kolom input manual.
- Saat dosen membuka layar QR lewat `localhost`, isi QR otomatis memakai IP LAN laptop. Bisa dipaksa dengan variabel `PUBLIC_BASE_URL`.
- Izinkan firewall untuk port 5000 jika HP tidak bisa terhubung.

## Alur singkat
1. Dosen: **Kelas → Kelas baru**, bagikan kode bergabung (atau tambah mahasiswa via NIM).
2. Dosen: **Buka absensi** → proyeksikan layar QR.
3. Mahasiswa: **Scan absen** → pindai QR. Dosen melihat daftar hadir bertambah langsung.
4. Dosen: **Tugas baru**; mahasiswa mengumpulkan; dosen menilai.
5. **Rekap & laporan** → unduh Excel.

## Struktur
```
run.py  seed.py  requirements.txt
app/
  __init__.py        app factory, filter template, error page
  config.py          konfigurasi (env: SECRET_KEY, TZ_OFFSET_HOURS, PUBLIC_BASE_URL, ALLOW_REGISTRATION, DATABASE_URL)
  models.py          User, Course, Enrollment, AttendanceSession, Attendance, Task, Submission, Notification, AuditLog
  services.py        token QR, check-in, geofence, rekap (logika inti, mudah dites)
  utils.py timeutil.py
  routes/            auth, main, courses, attendance, tasks, reports, admin
  templates/ static/
tests/               21 tes (pytest)
instance/            DB SQLite, upload, secret key (dibuat otomatis)
```

## Tes
```bash
python -m pytest -q
```
Mencakup token QR (rotasi & kedaluwarsa), check-in, geofence, alur scan lewat API/HTTP, hak akses antar peran, kunci login, upload & penilaian, ekspor, serta render semua halaman untuk tiga peran.

## Catatan
- Server bawaan Flask hanya untuk pengembangan/localhost. Untuk produksi: gunakan gunicorn/waitress di belakang HTTPS, set `SECRET_KEY`, ganti SQLite ke PostgreSQL/MySQL lewat `DATABASE_URL`, matikan registrasi bila perlu.
- Waktu disimpan UTC dan ditampilkan WIB (ubah dengan `TZ_OFFSET_HOURS`).
- Pembatas percobaan login disimpan di memori proses (reset saat server restart).
- Reset ulang total: hapus folder `instance/`.
