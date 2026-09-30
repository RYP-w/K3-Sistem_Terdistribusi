# Distributed Flash Sale System (Initial Setup)

untuk awal awal belum ada proteksi sama tools nggak jelas ya guys, hhe

## Komponen saat ini

- `controller/controller.py` — CLI untuk mengubah worker, barang/stok, jumlah order, start/stop simulasi.
- `simulator/load_generator.py` — membuat sejumlah order dan memasukkannya ke Redis queue.
- `worker/worker.py` — worker Python yang terus berjalan, mengambil order dari Redis, lalu menjalankan V1 Naive: GET → CHECK → SET.
- `redis` — penyimpan stok dan queue sederhana.
- `docker-compose.yml` — menjalankan Redis dan worker dengan jumlah replica yang dapat diubah.

## Kenapa queue memakai Redis List dulu?

Tahap ini sengaja meminimalkan komponen. Redis List (`RPUSH`/`BLPOP`) dipakai sebagai antrean sederhana. Nanti dapat diganti/ditambah Redis Streams ketika proyek masuk tahap stream processing.

## Prasyarat

### Arch Linux

- Docker Engine
- Docker Compose plugin
- Python 3.12+

Pastikan ini bekerja:

```bash
docker --version
docker compose version
python --version
```

### Windows

- Docker Desktop (dengan Docker Compose)
- Python 3.12+

Pastikan perintah berikut bekerja di PowerShell:

```powershell
docker --version
docker compose version
python --version
```

Kode controller tidak bergantung pada shell tertentu; ia memanggil `docker compose` melalui Python `subprocess`, sehingga alur CLI sama di Linux dan Windows.

## Instal dependency Python

### Arch Linux

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-controller.txt
```

### Windows PowerShell

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-controller.txt
```

## Menjalankan

Dari root proyek:

```bash
python controller/controller.py
```

Menu:

```text
[1] Change Count Worker
[2] Set Barang dan Stok
[3] Set Jumlah Order Masuk
[4] Start Simulation
[5] Show Status
[6] Stop Workers
[0] Exit
```

Contoh eksperimen pertama:

```text
Worker = 8
Stock  = 100
Orders = 500
```

Lalu pilih `Start Simulation`.

Controller akan:

1. Menyalakan Redis.
2. Menyetel stok awal.
3. Menghapus queue dan hasil eksperimen sebelumnya.
4. Menyalakan jumlah worker sesuai konfigurasi.
5. Menjalankan load generator.
6. Menunggu semua order menghasilkan result.
7. Menampilkan hasil.

## Mengapa worker terus berjalan?

Worker adalah proses long-running:

```text
start
  ↓
wait for order
  ↓
process
  ↓
wait again
  ↓
...
```

Load generator berbeda: ia mengirim N order lalu selesai. Jadi satu kali load generator dijalankan dapat diperlakukan sebagai satu sesi flash-sale/eksperimen.

## Catatan V1 Naive

Kode V1 sengaja mempunyai celah waktu:

```text
GET stock
   ↓
CHECK stock > 0
   ↓
(delay)
   ↓
SET stock = stock - 1
```

Dengan beberapa worker yang mengakses stok yang sama, dua worker dapat membaca angka yang sama sebelum salah satunya menulis. Delay kecil pada worker hanya untuk membuat kondisi balapan lebih mudah diamati pada komputer lokal.

Jangan menganggap hasil `oversell` akan selalu muncul pada setiap run. Race condition bersifat timing-dependent. Ulangi eksperimen beberapa kali dan bandingkan hasilnya.

## Perintah Docker manual

Menyalakan Redis:

```bash
docker compose up -d redis
```

Menjalankan 4 worker:

```bash
docker compose up -d --build --scale worker=4 worker
```

Menjalankan 8 worker:

```bash
docker compose up -d --build --scale worker=8 worker
```

Menghentikan worker:

```bash
docker compose stop worker
```

Menghentikan dan menghapus container proyek:

```bash
docker compose down
```

## Batasan tahap awal

Hasil order belum disimpan di MongoDB. Hasil hanya disimpan sementara di Redis untuk keperluan pengukuran awal. Ini sengaja agar fondasi eksperimen V1 dapat dipahami sebelum menambah komponen sistem terdistribusi berikutnya.
