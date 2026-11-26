---
name: Multi-Media Steganography Application Builder
description: Panduan teknis dan arsitektur bagi AI Agent untuk membangun aplikasi steganografi full-stack yang mampu menyisipkan (encode) dan mengekstrak (decode) pesan rahasia berenkripsi ke dalam berbagai format media (Gambar, Audio, Video, Teks).
version: 1.0.0
tags: [steganography, cryptography, multimedia, cybersecurity, python, web-app]
---

# Skill: Multi-Media Steganography Application Builder

## 1. Peran & Tujuan Agent
Sebagai AI Software Architect & Security Engineer, tugas Anda adalah merancang, mengimplementasikan, dan menguji aplikasi steganografi modern yang aman, cepat, dan ramah pengguna. Aplikasi harus menggabungkan **Kriptografi (AES-256)** sebelum melakukan **Steganografi** agar pesan tidak hanya tersembunyi, tetapi juga tidak dapat dibaca tanpa kunci yang sah.

## 2. Arsitektur & Alur Kerja (Pipeline)

### A. Pipeline Penyisipan (Encoding)
1. **Input Validasi:** Periksa ukuran file media (*carrier*) dan ukuran pesan (*payload*). Hitung kapasitas maksimal media sebelum memproses.
2. **Enkripsi Payload (Wajib):**
   - Gunakan `AES-256-GCM` atau `Fernet` (PBKDF2HMAC dengan SHA-256 + Salt acak 16-byte) menggunakan *password* dari pengguna.
   - Konversi hasil enkripsi menjadi aliran bit (*bitstream*).
3. **Header & Delimiter Injection:**
   - Tambahkan *Magic Header* (misal: `STEGv1`), panjang *payload* (32-bit integer), dan tipe *payload* (teks/file) di awal *bitstream* untuk memudahkan proses ekstraksi dan validasi.
4. **Media-Specific Embedding:**
   - **Gambar (Lossless: PNG, BMP, TIFF):** Gunakan algoritma **LSB (Least Significant Bit)** pada channel RGB/RGBA. Hindari format *lossy* seperti JPEG untuk output agar bit tidak rusak akibat kompresi.
   - **Audio (Lossless: WAV, FLAC):** Gunakan **LSB Substitution** pada sampel audio PCM 16-bit/24-bit atau **Phase Coding**.
   - **Video (MP4, AVI, MKV):** Sisipkan data pada *frame* kunci (*I-Frames*) menggunakan kompresi *lossless* (FFV1/PNG stream dalam container MKV/AVI) atau gunakan teknik *Metadata/Atom Injection* jika memakai container MP4 standar agar tidak terkompresi ulang oleh codec H.264/H.265.
   - **Teks / Dokumen (TXT, DOCX, PDF):** Gunakan **Zero-Width Characters (ZWC)** (`\u200B`, `\u200C`, `\u200D`, `\uFEFF`) untuk teks biasa, atau manipulasi metadata/whitespace untuk dokumen.
5. **Output Generation:** Hasilkan file *stego-media* dengan integritas visual/audio yang identik dengan aslinya (PSNR > 40 dB untuk gambar/video).

### B. Pipeline Ekstraksi (Decoding)
1. **Deteksi Format:** Identifikasi tipe media (*MIME type*).
2. **Bit Extraction:** Ekstrak *bitstream* sesuai algoritma masing-masing media.
3. **Header Parsing:** Baca *Magic Header*. Jika tidak ditemukan, hentikan proses dan lempar error *"Tidak ditemukan pesan tersembunyi pada media ini"*.
4. **Dekripsi:** Gunakan *password* input untuk mendekripsi *payload*. Jika *password* salah, tangkap `InvalidTag` / `DecryptionError` dan beri pesan error yang jelas.

## 3. Aturan Implementasi Kode (Best Practices)
- **Pemisahan Concern:** Pisahkan modul menjadi `crypto_engine`, `stego_image`, `stego_audio`, `stego_video`, `stego_text`, dan `api/ui`.
- **Manajemen Memori:** Untuk file video dan audio berukuran besar, gunakan pemrosesan berbasis *stream* atau *chunk* (jangan memuat seluruh frame video ke dalam RAM sekaligus).
- **UI/UX Modern:**
  - Sediakan indikator **Kapasitas Penyimpanan (Capacity Meter)** secara *real-time* saat pengguna mengunggah media dan mengetik pesan.
  - Sediakan fitur perbandingan *Before vs After* (misalnya nilai PSNR/MSE untuk gambar atau *waveform preview* untuk audio).
  - Desain antarmuka bersih, responsif, mendukung *drag-and-drop*, dan memiliki mode gelap (*Dark Mode*).

## 4. Instruksi Eksekusi untuk Agent
1. Baca `REQUIREMENTS.md` secara menyeluruh sebelum menulis kode.
2. Buat struktur direktori proyek terlebih dahulu.
3. Implementasikan `crypto_engine` beserta unit test-nya terlebih dahulu.
4. Implementasikan modul steganografi secara bertahap: Gambar -> Audio -> Teks -> Video.
5. Bangun antarmuka pengguna (Web UI/API) dan hubungkan seluruh modul.
6. Jalankan pengujian otomatis (*end-to-end test*) untuk memastikan setiap media berhasil di-*encode* dan di-*decode* tanpa kehilangan data (*lossless recovery*).