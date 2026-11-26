# Project Requirements: OmniStego (Multi-Media Steganography Suite)

## 1. Ringkasan Proyek
**OmniStego** adalah aplikasi berbasis web (dengan arsitektur *client-server* atau *local web app*) yang memungkinkan pengguna menyembunyikan pesan teks maupun file rahasia ke dalam berbagai jenis media digital (Gambar, Audio, Video, dan Teks) dengan perlindungan enkripsi tingkat lanjut, serta mengekstraknya kembali secara akurat.

---

## 2. Kebutuhan Fungsional (Functional Requirements)

### FR-01: Manajemen Kriptografi & Keamanan
- **FR-01.1:** Sistem wajib mengenkripsi pesan/file rahasia menggunakan algoritma **AES-256-GCM** sebelum disisipkan ke media.
- **FR-01.2:** Kunci enkripsi diturunkan dari *password* pengguna menggunakan **PBKDF2-HMAC-SHA256** (minimal 100.000 iterasi) dengan *random salt* 16-byte.
- **FR-01.3:** Sistem harus mendukung penyisipan berupa **Pesan Teks (UTF-8)** maupun **File Biner (dokumen, kunci, arsip kecil)**.

### FR-02: Modul Steganografi Gambar
- **FR-02.1:** Mendukung format input: `.png`, `.bmp`, `.jpg`, `.jpeg`, `.webp`.
- **FR-02.2:** Output wajib disimpan dalam format *lossless* (`.png` atau `.bmp`) untuk mencegah kerusakan bit akibat kompresi.
- **FR-02.3:** Menggunakan metode **LSB (Least Significant Bit)** yang dapat dikonfigurasi (1-bit atau 2-bit LSB) dengan distribusi pseudo-random berbasis *seed* dari *password* (Randomized LSB) agar tahan terhadap analisis steganalisis visual/histogram sederhana.
- **FR-02.4:** Menampilkan kalkulasi kapasitas maksimal (dalam Bytes/KB) dan metrik kualitas **PSNR (Peak Signal-to-Noise Ratio)**.

### FR-03: Modul Steganografi Audio
- **FR-03.1:** Mendukung format input: `.wav` (PCM 16-bit/24-bit) dan `.flac` (dikonversi ke PCM sementara saat pemrosesan).
- **FR-03.2:** Output disimpan dalam format `.wav` atau `.flac`.
- **FR-03.3:** Menggunakan teknik **LSB Audio Steganography** pada *data frames* sampel audio tanpa mengubah *header* RIFF/WAV.

### FR-04: Modul Steganografi Video
- **FR-04.1:** Mendukung format input: `.mp4`, `.avi`, `.mkv`.
- **FR-04.2:** Menyediakan dua mode penyisipan video:
  - **Mode Frame-LSB (Lossless Container):** Menyisipkan bit pada *frame* video tertentu dan menyimpannya dalam container `.mkv` / `.avi` menggunakan codec *lossless* (`FFV1` atau `png`) agar bit tetap utuh.
  - **Mode Metadata/Box Injection (MP4):** Menyisipkan *encrypted payload* ke dalam *custom atom/box* (`uuid` box) pada struktur file MP4 agar ukuran file tetap kecil dan format tetap `.mp4`.

### FR-05: Modul Steganografi Teks
- **FR-05.1:** Menyisipkan pesan rahasia ke dalam teks sampul (*cover text*) menggunakan karakter Unicode tak terlihat (**Zero-Width Characters**: `U+200B`, `U+200C`, `U+200D`, `U+2060`).
- **FR-05.2:** Teks hasil harus dapat di-*copy-paste* ke platform pesan instan tanpa menghilangkan karakter tersembunyi.

### FR-06: Antarmuka Pengguna (UI/UX)
- **FR-06.1:** Halaman utama memiliki dua tab utama: **Encode (Sisipkan)** dan **Decode (Ekstrak)**.
- **FR-06.2:** Fitur *Auto-Detect Media Type* saat pengguna mengunggah file (*drag-and-drop*).
- **FR-06.3:** Indikator bar persentase kapasitas terpakai (*Payload Size vs Max Media Capacity*).
- **FR-06.4:** Tombol *One-Click Download* untuk mengunduh hasil *stego-file* atau hasil ekstraksi.

---

## 3. Kebutuhan Non-Fungsional (Non-Functional Requirements)
- **NFR-01 (Performa):** Proses *encode/decode* untuk gambar (<10MB) dan audio (<30MB) harus selesai dalam waktu kurang dari **3 detik**.
- **NFR-02 (Privasi & Stateless):** Tidak ada file media maupun *password* pengguna yang disimpan secara permanen di server. Semua file sementara di direktori `/tmp` wajib dihapus otomatis setelah sesi selesai atau maksimal 15 menit.
- **NFR-03 (Kompatibilitas):** Dapat dijalankan secara lokal maupun di-deploy menggunakan **Docker**.

---

## 4. Rekomendasi Tech Stack
- **Backend & Core Engine:** Python 3.11+ dengan **FastAPI** (untuk REST API yang cepat dan asinkron).
- **Library Pemrosesan Media & Kripto:**
  - `cryptography` (AES-256-GCM & PBKDF2)
  - `Pillow` & `numpy` (Manipulasi matriks piksel gambar secara cepat dengan vektorisasi NumPy)
  - `wave` & `soundfile` (Manipulasi sampel audio PCM)
  - `opencv-python-headless` & `ffmpeg-python` (Pemrosesan frame dan container video)
- **Frontend:** HTML5, Tailwind CSS, dan Vanilla JS / Alpine.js (atau React/Vite) dengan desain modern *Cybersecurity Dark Theme*.

---

## 5. Struktur Direktori Proyek yang Diharapkan
```text
omnistego/
├── backend/
│   ├── app/
│   │   ├── main.py                 # Entry point FastAPI
│   │   ├── core/
│   │   │   ├── crypto.py           # Enkripsi AES-256-GCM & Key Derivation
│   │   │   └── bitstream.py        # Konversi byte <-> bit & header framing
│   │   ├── engines/
│   │   │   ├── image_stego.py      # Randomized LSB Image & PSNR calc
│   │   │   ├── audio_stego.py      # PCM WAV/FLAC LSB Steganography
│   │   │   ├── video_stego.py      # Frame LSB & MP4 Atom Injection
│   │   │   └── text_stego.py       # Zero-Width Unicode Steganography
│   │   └── api/
│   │       └── routes.py           # Endpoint /encode, /decode, /capacity
│   ├── tests/                      # Pytest unit & integration tests
│   └── requirements.txt
├── frontend/
│   ├── index.html
│   ├── styles.css
│   └── app.js
├── Dockerfile
├── docker-compose.yml
├── SKILL.md
└── REQUIREMENTS.md
```

---

## 6. Kriteria Penerimaan (Acceptance Criteria)
1. Pengguna dapat menyisipkan pesan teks dan file `.zip`/`.pdf` kecil ke dalam gambar `.png`, audio `.wav`, video `.mp4`/`.mkv`, dan teks Unicode.
2. File hasil steganografi tidak menunjukkan distorsi visual maupun *noise* audio yang mencurigakan.
3. Proses *decode* dengan *password* yang benar mengembalikan 100% data asli (*checksum SHA-256 identik*).
4. Proses *decode* dengan *password* yang salah atau pada file media biasa (tanpa pesan) menghasilkan pesan error yang aman dan informatif tanpa membuat server *crash*.