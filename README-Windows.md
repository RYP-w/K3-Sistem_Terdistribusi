# Panduan Windows

## 1. Pasang kebutuhan

1. Pasang **Docker Desktop** untuk Windows, lalu buka dan tunggu sampai statusnya berjalan.
2. Pastikan Docker Compose tersedia dengan membuka PowerShell dan menjalankan:

```powershell
docker --version
docker compose version
```

3. Pasang Python 3.11 atau 3.12 jika belum ada. Periksa dengan:

```powershell
py --version
```

## 2. Buka folder project

Buka PowerShell di folder `flashsale_distributed_starter` (folder yang berisi `controller.py` dan `docker-compose.yml`).

Buat virtual environment dan pasang dependency controller:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements-controller.txt
```

Jika PowerShell memblokir aktivasi environment, Anda bisa jalankan controller memakai `.venv\Scripts\python.exe` tanpa aktivasi.

## 3. Jalankan

```powershell
python controller.py
```

Pilih `4` untuk menjalankan simulasi. Pada run pertama, Docker akan menarik image Redis/MongoDB dan membangun image Python jika dibutuhkan.

## 4. Menghentikan container

Dari PowerShell pada folder project:

```powershell
docker compose stop
```