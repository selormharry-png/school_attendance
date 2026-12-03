"""Pretends to be a ZKTeco-style clock-in device, to try staff attendance without one.

    python scripts/fake_device.py --server http://localhost:8000 --pin 12
    python scripts/fake_device.py --server https://portal.yourschool.edu.gh --pin 12 --at 07:42

It says hello like a real device, then sends one scan for the given device number
(now, or at --at today). Like a real device it uses school time: --utc-offset is the
school's hours from UTC, 0 for Ghana. The first time, the device waits for approval:
approve it in the portal under Staff, Devices, then run again.
Uses only Python's standard library.
"""

import argparse
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone


def call(method: str, url: str, body: str | None = None) -> tuple[int, str]:
    data = body.encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method, headers={"User-Agent": "iClock Proxy/1.09"})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--server", default="http://localhost:8000")
    parser.add_argument("--serial", default="DEMO0000001", help="the device's serial number")
    parser.add_argument("--pin", required=True, help="the staff member's number on the device")
    parser.add_argument("--at", help="time of the scan today, HH:MM (default: now)")
    parser.add_argument("--utc-offset", type=float, default=0, help="school time zone, hours from UTC (Ghana: 0)")
    args = parser.parse_args()

    base = args.server.rstrip("/")
    status, text = call("GET", f"{base}/iclock/cdata?SN={args.serial}&options=all&pushver=2.4.1")
    print(f"hello -> {status}: {text.splitlines()[0] if text else ''}")
    if status != 200:
        sys.exit(1)

    when = (datetime.now(timezone.utc) + timedelta(hours=args.utc_offset)).replace(tzinfo=None)
    if args.at:
        hour, minute = (int(x) for x in args.at.split(":"))
        when = when.replace(hour=hour, minute=minute, second=0)
    line = f"{args.pin}\t{when:%Y-%m-%d %H:%M:%S}\t0\t1\t0\t0\t0\n"
    status, text = call("POST", f"{base}/iclock/cdata?SN={args.serial}&table=ATTLOG&Stamp=9999", line)
    print(f"scan for {args.pin} at {when:%H:%M} -> {status}: {text}")
    if status == 403:
        print("The device is waiting for approval: in the portal open Staff, Devices, and approve "
              f"{args.serial.upper()}. Then run this again.")


if __name__ == "__main__":
    main()
