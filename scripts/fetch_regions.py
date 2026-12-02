#!/usr/bin/env python3
"""
Downloadt per gebied uit regions.yml het OpenStreetMap-bestand (.osm.pbf) en de omtrek (.poly)
bij Geofabrik, en controleert het bestand met de MD5-controlesom van Geofabrik.

Gebruik:
    python3 scripts/fetch_regions.py --regions regions.yml --data data
    python3 scripts/fetch_regions.py --only belgium
    python3 scripts/fetch_regions.py --polys-only      # alleen de omtrek van alle gebieden (gesplitste run)
    python3 scripts/fetch_regions.py --diagnose        # verbinding met Geofabrik per adres (IPv4 en IPv6) testen

Mislukt een verbinding, dan wordt per adres van de server (IPv4 en IPv6 apart) de fout gelogd: Python probeert de
adressen na elkaar en toont zelf alleen de fout van het laatste.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import os
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import yaml

BASE = "https://download.geofabrik.de"
USER_AGENT = "gpxnavigation-tiles (https://github.com/lsterckx/gpxnavigation-tiles)"


# Wachttijden tussen de pogingen (s). 01/12/2026: Geofabrik was voor bijna alle gebieden tegelijk
# onbereikbaar ("Network is unreachable"); drie pogingen over anderhalve minuut waren te weinig.
RETRY_WAITS = [30, 60, 120, 240, 300, 300]


def address_report(url: str, timeout: float = 15) -> None:
    """Logt per adres van de server (IPv4 en IPv6 apart) of een TCP-verbinding lukt, en anders de fout."""
    u = urllib.parse.urlsplit(url)
    host, port = u.hostname, u.port or (443 if u.scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as e:
        print(f"      {host}: adres opzoeken mislukt: {e}", flush=True)
        return
    seen = set()
    for family, socktype, proto, _, sockaddr in infos:
        if sockaddr[0] in seen:
            continue
        seen.add(sockaddr[0])
        label = "IPv4" if family == socket.AF_INET else "IPv6"
        t0 = time.time()
        try:
            with socket.socket(family, socktype, proto) as s:
                s.settimeout(timeout)
                s.connect(sockaddr)
            result = "verbinding gelukt"
        except OSError as e:
            result = f"FOUT {e}"
        print(f"      {host} {label} {sockaddr[0]}: {result} ({time.time() - t0:.1f} s)", flush=True)


def retry(what: str, action, url: str | None = None, attempts: int = len(RETRY_WAITS) + 1):
    """Voert `action` uit; mislukt ze (time-out of verbroken verbinding bij Geofabrik), dan opnieuw na
    30 s, 1, 2, 4, 5 en 5 minuten (ongeveer 17 minuten in totaal). Bij een verbindingsfout wordt per adres
    (IPv4 en IPv6) de fout gelogd."""
    for attempt in range(1, attempts + 1):
        try:
            return action()
        except (OSError, http.client.HTTPException) as e:
            print(f"    {what}: {e}", flush=True)
            if url and not isinstance(e, urllib.error.HTTPError):
                address_report(url)
            if attempt == attempts:
                raise
            wait = RETRY_WAITS[min(attempt - 1, len(RETRY_WAITS) - 1)]
            print(f"    {what}: {e} - opnieuw over {wait} s (poging {attempt + 1}/{attempts})", flush=True)
            time.sleep(wait)


def get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def download(url: str, path: str) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    tmp = path + ".part"
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=120) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done, last = 0, 0.0
        while chunk := r.read(1 << 20):
            f.write(chunk)
            done += len(chunk)
            if time.time() - last > 10:
                last = time.time()
                pct = f" ({100 * done / total:.0f}%)" if total else ""
                print(f"    {done / 1e6:.0f} MB{pct}", flush=True)
    os.replace(tmp, path)
    print(f"    klaar: {done / 1e6:.0f} MB in {time.time() - t0:.0f} s")


def md5(path: str) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--regions", default="regions.yml")
    ap.add_argument("--data", default="data")
    ap.add_argument("--only", nargs="*", help="alleen deze gebieden (id's uit regions.yml)")
    ap.add_argument("--polys-only", action="store_true", help="alleen de .poly-bestanden (klein), geen .osm.pbf")
    ap.add_argument("--diagnose", action="store_true", help="verbinding met Geofabrik per adres testen en stoppen")
    args = ap.parse_args()

    if args.diagnose:
        for url in (BASE, "https://www.geofabrik.de"):
            print(url)
            address_report(url)
        try:
            print(f"  GET controlesom België: {get(f'{BASE}/europe/belgium-latest.osm.pbf.md5').decode().strip()}")
        except (OSError, http.client.HTTPException) as e:
            print(f"  GET controlesom België: FOUT {e}")
        return

    with open(args.regions, encoding="utf-8") as f:
        regions = yaml.safe_load(f)["regions"]
    regions = [r for r in regions if (r["id"] in args.only if args.only else r.get("enabled", True))]
    if not regions:
        sys.exit("Geen gebieden gekozen.")
    os.makedirs(args.data, exist_ok=True)

    for r in regions:
        src = r["geofabrik"]
        pbf = os.path.join(args.data, f"{r['id']}.osm.pbf")
        poly = os.path.join(args.data, f"{r['id']}.poly")
        print(f"{r['name']} ({src})")
        if args.polys_only:
            with open(poly, "wb") as f:
                f.write(retry("omtrek", lambda: get(f"{BASE}/{src}.poly"), f"{BASE}/{src}.poly"))
            continue

        def checksum() -> str:
            return retry("controlesom", lambda: get(f"{BASE}/{src}-latest.osm.pbf.md5"), BASE).decode().split()[0]

        expected = checksum()
        if os.path.exists(pbf) and md5(pbf) == expected:
            print("  .osm.pbf is al de nieuwste versie")
        else:
            # Tot 3 keer: Geofabrik kan tijdens het downloaden een nieuwe versie zetten (04/11/2026, Portugal:
            # controlesom klopte niet), of de download kan onvolledig zijn.
            for attempt in range(1, 4):
                print("  .osm.pbf downloaden" + (f" (poging {attempt}/3)" if attempt > 1 else ""))
                retry("download", lambda: download(f"{BASE}/{src}-latest.osm.pbf", pbf), BASE)
                got = md5(pbf)
                if got == expected:
                    break
                newer = checksum()
                if got == newer:
                    print("  Geofabrik zette intussen een nieuwe versie: die is gedownload")
                    break
                print(f"  controlesom klopt niet ({got} in plaats van {expected})")
                expected = newer
                if attempt == 3:
                    os.remove(pbf)
                    sys.exit(f"  FOUT: controlesom klopt niet voor {pbf}")
                time.sleep(30)

        with open(poly, "wb") as f:
            f.write(retry("omtrek", lambda: get(f"{BASE}/{src}.poly"), f"{BASE}/{src}.poly"))


if __name__ == "__main__":
    main()
