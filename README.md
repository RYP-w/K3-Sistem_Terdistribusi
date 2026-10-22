# simulasi pemrosesan order flash sale terdistribusi menggunakan inventory sharding untuk analisis performa performa worker

## File
### Service dan logika aplikasi

- `controller.py` — CLI utama untuk membaca dan menyimpan konfigurasi, mengelola
  lifecycle Docker Compose, menyiapkan Redis/MongoDB, menjalankan service, mengirim
  beban order, menunggu hasil, dan menampilkan metrik simulasi.
- `gateway.py` — HTTP API berbasis Flask. Memeriksa health check dan memvalidasi
  order sebelum memasukkannya secara idempoten ke Redis Stream `orders:incoming`.
- `dispatcher.py` — Consumer Redis Stream yang merutekan setiap order ke stream
  shard yang sesuai. Pemilihan shard memakai rotasi dan memprioritaskan shard yang
  masih memiliki stok.
- `worker.py` — Consumer untuk stream shard. Worker mengambil lease shard,
  memperbarui lease, mengurangi stok secara atomik, menangani order yang gagal
  atau berhasil, lalu menyimpan satu log akhir per order ke MongoDB.
- `load_generator.py` — Pembuat beban HTTP yang mengirim banyak order secara
  paralel ke Gateway, menggunakan sesi keep-alive per thread dan retry untuk
  request yang gagal.
- `inventory.py` — Utilitas pembagian stok total ke sejumlah shard dan inisialisasi
  metadata simulasi serta stok shard di Redis.
- `common.py` — Helper koneksi Redis, pembuatan consumer group Redis Stream, dan
  penungguan sampai Redis siap digunakan.
- `db.py` — Helper koneksi MongoDB, akses collection log order, pembuatan index
  unik `order_id`, dan penghapusan log untuk simulasi baru.

### Konfigurasi dan deployment

- `config.json` — Konfigurasi simulasi yang dapat diubah, meliputi jumlah worker,
  nama dan stok item, jumlah order, konkurensi pengiriman, serta URL Gateway.
- `docker-compose.yml` — Mendefinisikan service Redis, MongoDB, Gateway,
  Dispatcher, dan Worker; termasuk network port, volume persisten, health check,
  environment variable, dependency, dan restart policy.
- `Dockerfile` — Membuat image Python untuk service aplikasi dengan Python 3.12,
  dependency dari `requirements.txt`, dan source file Python.
- `requirements.txt` — Dependency Python yang dibutuhkan service di dalam
  container: Flask, Redis, PyMongo, dan Requests.
- `requirements-controller.txt` — Dependency Python yang dibutuhkan controller
  lokal untuk mengakses Docker-related service, Redis, MongoDB, dan Gateway.
- `.dockerignore` — Menentukan file lokal seperti virtual environment, cache,
  hasil simulasi, dan metadata editor yang tidak perlu dikirim ke Docker build
  context.
- `.gitignore` — Mengecualikan virtual environment, cache Python, metadata
  editor, file sistem, dan folder `.FILE` dari Git.

Alur pemrosesan utama adalah:
`load_generator.py` mengirim order ke `gateway.py` → `dispatcher.py` memilih
stream shard → `worker.py` memproses stok dan menulis log melalui `db.py`.
`controller.py` mengatur seluruh siklus tersebut, sedangkan `docker-compose.yml`
menyediakan Redis dan MongoDB beserta service aplikasinya.


## Nilai awal

- Worker: `4`
- Item: `Tas`
- Stok awal: `15000`
- Jumlah order: `20000`
- Kuantitas per order: `1`

## Menjalankan

Ikuti file panduan OS yang sesuai:

- `README-Windows.md`
- `README-Arch-Linux.md`
