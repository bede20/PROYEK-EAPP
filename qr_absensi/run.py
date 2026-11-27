"""Jalankan server lokal.

  python run.py                 -> http://localhost:5000
  python run.py --seed          -> isi data demo lalu jalankan
  python run.py --https         -> HTTPS (sertifikat sementara) agar kamera HP bisa dipakai lewat IP LAN
  python run.py --host 0.0.0.0  -> bisa diakses perangkat lain di jaringan yang sama
"""
import argparse

from app import create_app
from app.utils import lan_ip

app = create_app()

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=5000)
    p.add_argument("--https", action="store_true", help="aktifkan HTTPS dengan sertifikat self-signed")
    p.add_argument("--seed", action="store_true", help="isi data demo")
    p.add_argument("--no-debug", action="store_true")
    a = p.parse_args()

    if a.seed:
        from app.seed_data import seed
        with app.app_context():
            seed()

    scheme = "https" if a.https else "http"
    print(f"\n  Lokal : {scheme}://localhost:{a.port}")
    if a.host == "0.0.0.0":
        print(f"  LAN   : {scheme}://{lan_ip()}:{a.port}   (buka dari HP di Wi-Fi yang sama)")
    print()
    app.run(host=a.host, port=a.port, debug=not a.no_debug, ssl_context="adhoc" if a.https else None)
