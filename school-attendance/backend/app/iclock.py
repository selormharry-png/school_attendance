"""The connection for biometric clock-in devices (ZKTeco "push" / ADMS, copied by many brands).

The device calls the server, never the other way round, so it works from behind the
school's router:
  GET  /iclock/cdata?SN=...&options=all   says hello and gets its settings
  POST /iclock/cdata?SN=...&table=ATTLOG   sends scans, one per line
  GET  /iclock/getrequest?SN=...           asks for commands (there are none)
Only devices the office has approved may send scans. Any other upload is refused with
403, so the device keeps it and sends it again once the office approves the device.
The server asks only for scans (TransFlag): never for fingerprint or face templates,
and any it is sent anyway are thrown away unread.
"""

import logging
from datetime import datetime

from fastapi import APIRouter, Request
from fastapi.responses import PlainTextResponse

from . import services, staff
from .deps import DB

log = logging.getLogger(__name__)
router = APIRouter(prefix="/iclock", include_in_schema=False)

MAX_UPLOAD = 2 * 1024 * 1024  # a day of scans for a large school is a few kilobytes


def _text(body: str, status: int = 200) -> PlainTextResponse:
    return PlainTextResponse(body, status_code=status, headers={"Cache-Control": "no-store"})


def _settings(serial: str) -> str:
    offset = datetime.now(services.school_tz()).utcoffset()
    hours = int(offset.total_seconds() // 3600) if offset else 0
    return "\n".join([
        f"GET OPTION FROM: {serial}",
        "ATTLOGStamp=None",  # send every scan it has not sent yet
        "OPERLOGStamp=9999",
        "ATTPHOTOStamp=9999",
        "ErrorDelay=60",  # after a refused upload, try again in a minute
        "Delay=30",
        "TransTimes=00:00;12:00",
        "TransInterval=1",
        "TransFlag=TransData AttLog",  # scans only: no templates, photos or user data
        f"TimeZone={hours}",
        "Realtime=1",  # send each scan as it happens
        "Encrypt=None",
        "",
    ])


def _ip(request: Request) -> str:
    return request.client.host if request.client else ""


@router.get("/cdata")
@router.get("/cdata.aspx")
def hello(request: Request, db: DB, SN: str = ""):
    device = staff.device_contact(db, SN, _ip(request))
    db.commit()
    if device is None:
        return _text("Unknown device", 400)
    if not device.approved:
        log.info("device %s from %s is waiting for approval", device.serial, _ip(request))
    return _text(_settings(device.serial))


@router.post("/cdata")
@router.post("/cdata.aspx")
async def upload(request: Request, db: DB, SN: str = "", table: str = ""):
    raw = await request.body()
    if len(raw) > MAX_UPLOAD:
        return _text("Too large", 413)
    device = staff.device_contact(db, SN, _ip(request))
    db.commit()
    if device is None or not device.approved:
        # Refused, so the device keeps the scans and sends them again later.
        return _text("Device not approved", 403)
    if table.upper() != "ATTLOG":
        return _text("OK")  # operation logs, photos, templates: not wanted, not stored
    result = staff.receive_attlog(db, device, raw.decode("utf-8", errors="replace"))
    db.commit()
    if result.rejected:
        log.warning("device %s sent %d lines that could not be read, e.g. %r",
                    device.serial, len(result.rejected), result.rejected[0])
    # The count tells the device how many lines were handled, so it does not resend them.
    return _text(f"OK: {result.accepted + result.duplicate + len(result.rejected)}")


@router.get("/getrequest")
@router.get("/getrequest.aspx")
def commands(request: Request, db: DB, SN: str = ""):
    staff.device_contact(db, SN, _ip(request))
    db.commit()
    return _text("OK")


@router.post("/devicecmd")
@router.post("/devicecmd.aspx")
async def command_result(request: Request, SN: str = ""):
    return _text("OK")
