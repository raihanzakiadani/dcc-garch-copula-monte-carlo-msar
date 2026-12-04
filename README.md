# IDX risk pipeline - otomatisasi GitHub Actions + Shiny tanpa republish

Pipeline harian (Selasa-Sabtu 06.37 WIB, cadangan 16.37 WIB) yang mengambil data, memvalidasi, memperbarui `raw_data.xlsx`, menjalankan
model (DAILY incremental setiap hari, FULL tiap minggu dengan close Jumat, jalan Sabtu 06.37 WIB), lalu menerbitkan satu paket artefak versi-bertanda yang diikuti
dashboard Shiny **tanpa republish**.

> **Audit Desember 2026:** `docs/AUDIT_2026-12.md` menjelaskan kenapa sejak 14 Okt tidak ada update otomatis, data yang salah,
> format tanggal/desimal, dan apa yang diubah. `docs/STATUS.md`: apa yang sudah/belum teruji.

## 1. Arsitektur

```mermaid
flowchart LR
  subgraph GH[GitHub Actions - pipeline.yml]
    P[plan: mode dari hari WIB] --> F[fetch state terakhir yang valid]
    F --> C[capture PHEI - 1 hari saja]
    C --> I[ingest: IDX, Sheet-Yahoo, Westmetall, PHEI, Investing, MPOC]
    I -->|FAILED| X[STOP - produksi tidak berubah]
    I --> M{mode}
    M -->|DAILY| H[Hybrid daily filtering - parameter tetap]
    M -->|FULL Sabtu pagi (close Jumat)| Q[joint -> N shard saham -> merge via Hybrid FULL]
    H -->|validasi gagal| Q
    H --> V[validasi artefak memakai validator dashboard]
    Q --> V
    V --> B[bundle tar.gz + manifest sha256]
    B --> R1[(Release data-VERSION  - immutable)]
    R1 --> R2[(Release data-latest/manifest.json - dipindah TERAKHIR)]
  end
  R2 --> S[Shiny: resolve_data_root per sesi - cek sha256 - ganti versi atomik]
```

Titik penyimpanan: **GitHub Releases** (alasan di `docs/STATUS.md` bagian 4). State harian tidak di-commit ke git, jadi tidak ada
commit bot, tidak ada loop workflow, dan riwayat git tidak membengkak.

## 2. Struktur

```
.github/workflows/  pipeline.yml  phei-capture.yml  rollback.yml  ci.yml
config/             pipeline.json (aturan sumber/validasi)  r_packages.txt  r_snapshot.txt
ingest/             Python: providers, merge idempoten, run_ingest, capture_phei
apps_script/        yahoo_feed.gs (Google Sheet -> CSV untuk USDIDR & Brent)
R/                  run_pipeline.R (orkestrator)  bundle.R  common.R
pipeline/           15092026.R  Hybrid_Incremental_Update.R   (refactor non-interaktif; metodologi tidak diubah)
app/                app.R (patch 3 baris)  app_retrieval.R
scripts/            release.py  ci_run.sh  plan_mode.py  audit_log.py  install_deps.R  clean_raw_data.py
seed/               raw_data.xlsx Anda sampai 3 Des 2026 (duplikat 18 Agu-17 Sep dibuang, baris PERTAMA dipertahankan seperti 15092026.R asli,
                    tanggal dd/mm/yyyy) + model RDS Anda (dipakai sekali, saat belum ada rilis)
tests/ docs/        pytest + uji R; diff terhadap file asli: docs/*.diff
```

## 0. Tes bagian data saja (lakukan ini PERTAMA)
**Actions → fetch-test → Run workflow**, pilih `check`:
- `seed` (±1 mnt): memeriksa format `seed/raw_data.xlsx` Anda: tanggal berurutan tanpa duplikat, tidak ada hari kerja yang bolong, nilai kosong = teks `NA`
  (tidak ada sel kosong), kolom sesuai config. Jalankan setelah Anda mengganti seed dengan data yang sudah dilengkapi sampai hari ini.
- `probe` (±2 mnt, tidak menulis apa pun): menjangkau tiap sumber dan menampilkan OK/FAIL, baris, tanggal terbaru, dan kolom
  **"can it fill the gap?"**: apakah riwayat sumber itu cukup panjang untuk menutup gap dari tanggal data terakhir Anda sampai hari ini.
- `ingest` (±5 mnt): menjalankan ingestion sungguhan pada **salinan** `seed/raw_data.xlsx` dan menampilkan SEMUA baris baru (dari hari setelah data
  terakhir sampai hari kerja terakhir yang sudah final), status tiap instrumen, dan sel yang ditulis `NA`. Hasilnya bisa diunduh dari **Artifacts**
  (3 hari). Produksi tidak tersentuh.
Tidak butuh R. Perlu secret `SRC_YAHOO_SHEET_CSV` untuk USDIDR dan Brent.

## 0b. Melengkapi data sampai hari ini sebelum deploy
1. Lengkapi `raw_data.xlsx` Anda sampai hari kerja terakhir, dengan format yang sama (semua hari kerja ada; libur = nilai terakhir dibawa; kosong = teks `NA`).
   Rapikan dengan `python scripts/clean_raw_data.py FILE.xlsx --out seed/raw_data.xlsx` (buang tanggal ganda, urutkan, tanggal dd/mm/yyyy, angka-teks jadi angka).
   Seed hanya dipakai bila belum ada rilis `data-latest`; setelah itu sumber kebenaran adalah rilis terbaru.
2. Ganti `seed/raw_data.xlsx` dengan file itu, lalu jalankan `fetch-test` dengan `check = seed`. Perbaiki semua **Errors**.
3. IBPRCPI: PHEI hanya menampilkan 2 hari terakhir. Bila `seed/phei_history.csv` tidak punya nilai pada tanggal data terakhir, rantai
   IBPRCPI dimulai ulang dari print PHEI pertama berikutnya (hari itu = level terakhir), dengan peringatan. Lebih presisi: tambahkan baris
   `TANGGAL-DATA-TERAKHIR,NILAI,last` (nilai dari phei.co.id).
4. Push ke GitHub. Pipeline lalu mengisi mulai hari kerja setelah data terakhir sampai hari kerja terakhir yang sudah final.

## 1b. Di mana data disimpan
| Apa | Lokasi |
|---|---|
| Data awal Anda (sampai 3 Des 2026) dan model RDS Anda | file di repo: `seed/raw_data.xlsx`, `seed/*.rds`, `seed/phei_history.csv` (dipakai sekali, run pertama) |
| Tes `fetch-test` | tidak menyimpan apa pun; mode `ingest` melampirkan hasil sebagai artifact 3 hari |
| Data produksi yang terus bertambah (`raw_data.xlsx`, model, hasil) | **GitHub Releases** repo Anda: `data-latest` (penunjuk) dan `data-<versi>` (isi). Bukan file di git |
| Riwayat harian PHEI (halaman hanya menampilkan 1 hari) | Release `phei-history` |
| Feed Yahoo (USDIDR, Brent) | Google Sheet Anda, tab `feed` (diterbitkan sebagai CSV) |

PHEI: IBPRCPI hanya bisa disambung bila PHEI ditangkap **setiap hari kerja** (workflow menjalankannya otomatis). Hari yang terlewat membuat IBPRCPI
berstatus FAILED sampai Anda mengisinya, tidak pernah diisi tebakan.

## 3. Setup dari repository kosong

1. Buat repo **privat** (data turunan Bloomberg: cek lisensi sebelum membuatnya publik). Upload seluruh isi folder ini.
2. *Settings → Actions → General → Workflow permissions* = **Read and write**.
3. Tidak ada variable wajib. Nama repo yang diizinkan ada di `config/pipeline.json` (`repository`); `EXPECTED_REPOSITORY` hanya override
   (fork/repo lain tetap ditolak). Opsional: `FULL_SHARDS`, `FULL_MAX_PARALLEL`, `FULL_RUNNER_LABEL`, `RUNNER_LABEL`.
4. Secrets: **satu wajib**: `SRC_YAHOO_SHEET_CSV` (URL CSV terbitan Google Sheet feed Yahoo; cara membuatnya di `docs/SHEETS_FEED.md`).
   `GITHUB_TOKEN` otomatis. Opsional `PROXY_URL` bila IP GitHub diblokir sumber.
5. Run pertama tidak butuh FULL: `seed/` berisi `raw_data.xlsx` Anda (sampai 3 Des 2026) dan model RDS Anda. Jadwal berikutnya
   langsung menerbitkan data harian. Untuk mencoba tanpa menerbitkan: **Actions → pipeline → Run workflow**, `mode=DAILY`, `dry_run=true`.
6. FULL pertama berjalan otomatis Sabtu pagi berikutnya (atau manual `mode=FULL`, `dry_run=false`).
7. Jadwal (UTC di file, WIB di bawah). GitHub menunda run terjadwal (di repo ini terukur 5-12 jam) dan kadang membuangnya, jadi:
   - `37 23 * * 1-5` = **06.37 WIB Selasa-Sabtu**: run utama, dihitung dini hari sehingga model siap pagi. Satu baris tanggal baru
     ditulis kalau SEMUA close hari itu sudah final: IDX 16.00 WIB, tetapi USDIDR, Brent, emas, batu bara, CPO, dan nikel baru close
     antara 00.00 dan 05.00 WIB (emas 17.00 New York). Karena itu run 06.37 membawa hari kerja kemarin secara lengkap (Sabtu membawa Jumat).
   - `37 9 * * 1-6` = **16.37 WIB Senin-Sabtu**: cadangan bila run pagi hilang atau telat; biasanya `UP_TO_DATE` dan selesai ±2 menit (tanpa R).
   - **Sabtu** (hari WIB saat run benar-benar mulai, yaitu run yang membawa close Jumat): DAILY jalan dulu, lalu FULL terpecah
     (36 shard, maks. 20 paralel), maksimal sekali per Sabtu. Ubah hari lewat `full_pipeline_weekday_wib` di `config/pipeline.json` (5 = Jumat).
   - `keepalive` (Minggu): mengaktifkan ulang jadwal agar GitHub tidak mematikannya setelah 60 hari tanpa commit.
   - `phei-capture` 19.37 WIB: cadangan penangkapan PHEI.

**FULL ±24 jam vs batas 6 jam per job GitHub-hosted:** FULL dipecah per saham menjadi N job pendek (default `full.default_shards` = 36
di `config/pipeline.json`, override dengan variable `FULL_SHARDS`), atau satu job di runner self-hosted (`FULL_RUNNER_LABEL`).
Kalibrasi jumlah shard dari tabel "Shard timings" run FULL pertama (`docs/RUNTIME.md`).

## 4. Deploy Shiny (satu kali)

1. Repo ini publik, jadi **tidak perlu token**: `app_retrieval.R` secara default mengikuti rilis `data-latest` repo ini.
   Deploy `app/app.R` + `app/app_retrieval.R` (mis. `rsconnect::deployApp("app")`). Paket tambahan yang dipakai: `jsonlite`, `digest`.
2. Opsional `.Renviron` di `app/`: `DATA_REFRESH_SECONDS=300` (frekuensi cek), `DATA_REPO=owner/repo-lain`, atau `DATA_REPO=local`
   untuk memakai file di folder app saja. Bila repo dijadikan privat: tambahkan `DATA_GITHUB_TOKEN` (PAT fine-grained, Contents: Read-only).
3. Sesi baru dan sesi yang **sedang terbuka** memeriksa pointer `data-latest` (maks. tiap 300 dtk), mengunduh bundel, memverifikasi sha256
   bundel + tiap file + RDS terbaca, baru berpindah (sesi terbuka mendapat notifikasi). Gagal/korup/offline → tetap di versi valid terakhir.

**Verifikasi tanpa republish:** catat `data$raw_max_date` di `manifest.json` rilis `data-latest`; setelah run terjadwal berikutnya
buka dashboard (atau tunggu ≤5 mnt di sesi yang terbuka) dan pastikan tanggal data terbaru berubah, padahal Anda tidak deploy apa pun.

## 5. Operasional

- **Manual run:** Actions → pipeline → Run workflow (pilih DAILY/FULL; `dry_run` default true).
- **Membaca log:** ringkasan ada di halaman run (Summary): status, tanggal data, instrumen gagal, hasil cek definisi; artefak
  `audit-<run_id>` berisi `audit/run.json`, `ingest_result.json`, `run_result.json`, log hybrid, audit CSV per saham.
- **Status:** `SUCCESS`, `PARTIAL_SUCCESS` (terbit, tapi ada peringatan/instrumen opsional gagal, atau `DATA_ONLY`: data baru terbit
  dengan model lama karena model belum bisa di-update DAILY sampai FULL berikutnya; job tetap hijau dengan annotation),
  `UP_TO_DATE` (tidak ada hari baru; tidak ada estimasi, tidak ada tulis ulang), `FAILED` (job merah, produksi tidak berubah, issue dibuka).
- **Pulihkan versi lama:** Actions → rollback → isi `tag` (mis. `data-2026...-123`, lihat tab Releases). Bundel diverifikasi sha256 dulu.
  Fetch otomatis juga mundur ke versi sebelumnya bila versi terbaru korup.
- **Jangan di-commit/publikasikan:** `.env`, `.Renviron`, token, `work/`, `dist/`, `audit/`, backup model.

## 6. Pengujian
`python -m pytest tests` dan `REPO_ROOT=$PWD Rscript tests/R/test_hybrid.R` (20 cek). Lihat `docs/STATUS.md` untuk batasannya.
