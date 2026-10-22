# Panduan Arch Linux

## 1. Pasang Docker dan Compose

Pada Arch Linux, pasang paket yang diperlukan:

```bash
sudo pacman -S docker docker-compose python python-pip
```

Aktifkan Docker:

```bash
sudo systemctl enable --now docker
```

Periksa ketersediaan Docker dan Compose:

```bash
docker --version
docker compose version
```

Jika perintah `docker compose` belum dikenali, pastikan paket Compose sudah terpasang. Jika akses Docker ditolak, tambahkan akun ke grup `docker` lalu login ulang:

```bash
sudo usermod -aG docker "$USER"
```

Keanggotaan grup `docker` memberi hak istimewa tinggi pada sistem, jadi lakukan hanya pada mesin yang Anda kelola. Sebagai alternatif, jalankan perintah Docker menggunakan `sudo` dan sesuaikan izin pemanggilan Docker jika diperlukan.

## 2. Buat virtual environment Python

Buka terminal di folder `flashsale_distributed_starter`:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements-controller.txt
```

## 3. Jalankan

```bash
python controller.py
```

Pilih `4` untuk memulai simulasi. Pada run pertama Docker perlu mengunduh image dan membangun image Python.

## 4. Menghentikan container

```bash
docker compose stop
```
