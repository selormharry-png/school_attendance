"""Staff attendance: who clocked in on the school's devices, who was late, who was away."""

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import reports, services
from .models import Device, Role, StaffClock, StaffMember, User, utcnow
from .services import ServiceError

# Device scans closer together than this are one visit, not an arrival and a departure.
MIN_STAY = timedelta(minutes=10)
# A device whose clock is wrong can send times in the future; more than this is refused.
FUTURE_SLACK = timedelta(hours=12)
# Devices not yet approved by the office that are remembered, so a flood cannot fill the table.
MAX_WAITING_DEVICES = 20

VERIFY = {0: "Password", 1: "Fingerprint", 2: "Card", 15: "Face", 25: "Palm"}


# -------------------------------------------------------------- the settings


def parse_hhmm(raw: str) -> time:
    match = re.fullmatch(r"\s*(\d{1,2})[:.](\d{2})\s*", raw or "")
    if not match or int(match[1]) > 23 or int(match[2]) > 59:
        raise ServiceError("Give the time as hours and minutes, such as 07:30.", 422)
    return time(int(match[1]), int(match[2]))


def save_settings(db: Session, *, start: str, grace: str) -> None:
    profile = reports.profile(db)
    start_time = parse_hhmm(start)
    try:
        minutes = int(grace or 0)
    except ValueError:
        raise ServiceError("Grace minutes must be a whole number.", 422) from None
    if not 0 <= minutes <= 120:
        raise ServiceError("Grace minutes must be between 0 and 120.", 422)
    profile.staff_start_time = start_time.strftime("%H:%M")
    profile.staff_late_grace = minutes


def late_after(db: Session) -> tuple[time, int]:
    profile = reports.profile(db)
    return parse_hhmm(profile.staff_start_time or "07:30"), profile.staff_late_grace or 0


# ------------------------------------------------------------------- people


def staff_list(db: Session, include_inactive: bool = True) -> list[StaffMember]:
    stmt = select(StaffMember).order_by(StaffMember.full_name)
    if not include_inactive:
        stmt = stmt.where(StaffMember.active.is_(True))
    return list(db.scalars(stmt))


def _clean_pin(pin: str) -> str | None:
    pin = (pin or "").strip()
    if not pin:
        return None
    if not re.fullmatch(r"[0-9A-Za-z]{1,20}", pin):
        raise ServiceError("The device number is the user ID on the device: digits only, such as 12.", 422)
    return pin.lstrip("0") or "0"  # devices send "012" and "12" alike


def save_staff(db: Session, member: StaffMember | None, *, full_name: str, job_title: str, pin: str,
               user_id: int | None, active: bool = True) -> StaffMember:
    full_name = full_name.strip()
    teacher = None
    if user_id:
        teacher = db.get(User, user_id)
        if teacher is None or teacher.role != Role.TEACHER:
            raise ServiceError("Choose a teacher account from the list.", 422)
        full_name = full_name or teacher.full_name
        taken = db.scalar(select(StaffMember).where(StaffMember.user_id == teacher.id))
        if taken and (member is None or taken.id != member.id):
            raise ServiceError(f"{teacher.full_name} is already on the staff list.", 409)
    if not full_name:
        raise ServiceError("Give the staff member's name, or choose a teacher.", 422)
    clean = _clean_pin(pin)
    if clean:
        taken = db.scalar(select(StaffMember).where(StaffMember.device_pin == clean))
        if taken and (member is None or taken.id != member.id):
            raise ServiceError(f"Device number {clean} already belongs to {taken.full_name}.", 409)
    if member is None:
        member = StaffMember()
        db.add(member)
    member.full_name, member.job_title = full_name[:120], job_title.strip()[:80]
    member.device_pin, member.user_id, member.active = clean, teacher.id if teacher else None, active
    db.flush()
    if clean:
        # Scans that arrived before this number was given to anyone now belong to them.
        for c in db.scalars(select(StaffClock).where(StaffClock.pin == clean, StaffClock.staff_id.is_(None))):
            c.staff_id = member.id
    return member


def unmatched_pins(db: Session, since: date) -> list[dict]:
    """Device numbers that scanned recently but belong to nobody on the staff list."""
    start = services.day_bounds(since)[0]
    rows: dict[str, dict] = {}
    for c in db.scalars(select(StaffClock).where(StaffClock.staff_id.is_(None), StaffClock.occurred_at >= start)
                        .order_by(StaffClock.occurred_at)):
        row = rows.setdefault(c.pin, {"pin": c.pin, "count": 0, "last": None})
        row["count"] += 1
        row["last"] = c.occurred_at.astimezone(services.school_tz())
    return sorted(rows.values(), key=lambda r: r["pin"])


# ------------------------------------------------------------------ devices


def devices(db: Session) -> list[Device]:
    return list(db.scalars(select(Device).order_by(Device.approved.desc(), Device.name, Device.serial)))


def clean_serial(serial: str) -> str:
    serial = (serial or "").strip()
    if not re.fullmatch(r"[0-9A-Za-z_-]{3,40}", serial):
        raise ServiceError("The serial number has letters and digits only, as shown in the device's menu.", 422)
    return serial.upper()


def add_device(db: Session, *, serial: str, name: str) -> Device:
    serial = clean_serial(serial)
    device = db.scalar(select(Device).where(Device.serial == serial))
    if device is None:
        device = Device(serial=serial)
        db.add(device)
    device.name, device.approved = name.strip()[:80], True
    db.flush()
    return device


def device_contact(db: Session, serial: str, ip: str) -> Device | None:
    """A device has called in. Remembers it (so the office sees it, even unapproved)."""
    try:
        serial = clean_serial(serial)
    except ServiceError:
        return None
    device = db.scalar(select(Device).where(Device.serial == serial))
    if device is None:
        waiting = db.scalars(select(Device.id).where(Device.approved.is_(False))).all()
        if len(waiting) >= MAX_WAITING_DEVICES:
            return None
        device = Device(serial=serial, name="", approved=False, last_ip="")
        db.add(device)
    device.last_seen_at = utcnow()
    device.last_ip = (ip or "")[:45]
    db.flush()
    return device


@dataclass
class Upload:
    accepted: int = 0
    duplicate: int = 0
    rejected: list[str] = field(default_factory=list)


def receive_attlog(db: Session, device: Device, body: str) -> Upload:
    """Store the scans in a device's ATTLOG upload.

    Each line is: PIN <tab> YYYY-MM-DD HH:MM:SS <tab> status <tab> verify [<tab> ...].
    The time is the device's own clock, which is set to school time."""
    result = Upload()
    tz = services.school_tz()
    latest = utcnow() + FUTURE_SLACK
    staff_by_pin = {s.device_pin: s.id for s in db.scalars(select(StaffMember).where(StaffMember.device_pin.is_not(None)))}
    for line in body.splitlines():
        if not line.strip():
            continue
        parts = [p.strip() for p in line.split("\t")]
        if len(parts) < 2:
            parts = line.split()
            parts = [parts[0], " ".join(parts[1:3]), *parts[3:]] if len(parts) >= 3 else parts
        try:
            pin = _clean_pin(parts[0])
            when = datetime.strptime(parts[1], "%Y-%m-%d %H:%M:%S").replace(tzinfo=tz).astimezone(timezone.utc)
        except (IndexError, ValueError, ServiceError):
            result.rejected.append(line[:80])
            continue
        if pin is None or when > latest:
            result.rejected.append(line[:80])
            continue

        def number(i):
            try:
                return int(parts[i])
            except (IndexError, ValueError):
                return None

        try:
            with db.begin_nested():
                db.add(StaffClock(staff_id=staff_by_pin.get(pin), device_id=device.id, pin=pin, occurred_at=when,
                                  source="device", status=number(2), verify=number(3), note=""))
            result.accepted += 1
        except IntegrityError:
            result.duplicate += 1
    db.flush()
    return result


# ------------------------------------------------------------ manual entries


def add_manual(db: Session, user: User, member: StaffMember, *, day: date | None, at: str, kind: str,
               note: str) -> StaffClock:
    if day is None:
        raise ServiceError("Give the date.", 422)
    if day > reports.today():
        raise ServiceError("The date cannot be in the future.", 422)
    if kind not in ("in", "out"):
        raise ServiceError("Choose arrival or departure.", 422)
    if len(note.strip()) < 3:
        raise ServiceError("Say why it is added by hand, for example: device was off.", 422)
    local = datetime.combine(day, parse_hhmm(at), tzinfo=services.school_tz())
    entry = StaffClock(staff_id=member.id, device_id=None, pin=member.device_pin or "", source="manual",
                       kind=kind, occurred_at=local.astimezone(timezone.utc), note=note.strip()[:200],
                       entered_by=user.id)
    db.add(entry)
    db.flush()
    return entry


def remove_manual(db: Session, entry: StaffClock) -> None:
    """Only entries added by hand can be removed; device scans are the record."""
    if entry.source != "manual":
        raise ServiceError("Scans from a device cannot be removed.", 409)
    db.delete(entry)


# ------------------------------------------------------------------ the days


@dataclass
class Day:
    """One staff member on one day."""

    day: date
    school_day: bool
    arrived: datetime | None = None  # school time
    left: datetime | None = None
    late_minutes: int = 0
    manual: bool = False  # any of it was entered by hand
    entries: list[StaffClock] = field(default_factory=list)

    @property
    def present(self) -> bool:
        return self.arrived is not None

    @property
    def absent(self) -> bool:
        """No arrival on a school day that is over. Today is never absent: they may still come."""
        return self.school_day and self.day < reports.today() and not self.present


school_day_set = reports.school_day_set


def _days_for(entries: list[StaffClock], first: date, last: date, school: set[date], start: time,
              grace: int) -> dict[date, Day]:
    tz = services.school_tz()
    by_day: dict[date, list[StaffClock]] = {}
    for e in entries:
        by_day.setdefault(e.occurred_at.astimezone(tz).date(), []).append(e)
    out = {}
    d = first
    while d <= last:
        day = Day(day=d, school_day=d in school)
        items = sorted(by_day.get(d, []), key=lambda e: e.occurred_at)
        day.entries = items
        ins = [e for e in items if e.kind in (None, "in")]
        if ins:
            first_in = ins[0]
            day.arrived = first_in.occurred_at.astimezone(tz)
            outs = [e for e in items if e.kind == "out" or (e.kind is None and e.occurred_at - first_in.occurred_at >= MIN_STAY)]
            if outs:
                day.left = outs[-1].occurred_at.astimezone(tz)
            day.manual = first_in.source == "manual" or any(e.source == "manual" for e in outs[-1:])
            deadline = datetime.combine(d, start, tzinfo=tz) + timedelta(minutes=grace)
            if day.arrived > deadline:
                day.late_minutes = int((day.arrived - datetime.combine(d, start, tzinfo=tz)).total_seconds() // 60)
        out[d] = day
        d += timedelta(days=1)
    return out


def _entries(db: Session, first: date, last: date, staff_ids: list[int] | None = None) -> list[StaffClock]:
    start, end = services.day_bounds(first)[0], services.day_bounds(last)[1]
    stmt = select(StaffClock).where(StaffClock.occurred_at >= start, StaffClock.occurred_at < end,
                                    StaffClock.staff_id.is_not(None))
    if staff_ids is not None:
        stmt = stmt.where(StaffClock.staff_id.in_(staff_ids))
    return list(db.scalars(stmt.order_by(StaffClock.occurred_at)))


def register(db: Session, day: date) -> list[tuple[StaffMember, Day]]:
    """Every active staff member on one day, in name order."""
    people = staff_list(db, include_inactive=False)
    entries = _entries(db, day, day)
    school = school_day_set(db, day, day)
    start, grace = late_after(db)
    rows = []
    for member in people:
        mine = [e for e in entries if e.staff_id == member.id]
        rows.append((member, _days_for(mine, day, day, school, start, grace)[day]))
    return rows


def history(db: Session, member: StaffMember, first: date, last: date) -> list[Day]:
    school = school_day_set(db, first, last)
    start, grace = late_after(db)
    days = _days_for(_entries(db, first, last, [member.id]), first, last, school, start, grace)
    return [days[d] for d in sorted(days, reverse=True)]


@dataclass
class Summary:
    member: StaffMember
    school_days: int
    present: int
    absent: int
    late: int
    minutes_late: int
    manual: int
    extra_days: int  # came in on a day that is not a school day

    @property
    def rate(self) -> float | None:
        return round(100 * (self.school_days - self.absent) / self.school_days, 1) if self.school_days else None


def summary(db: Session, first: date, last: date) -> tuple[list[Summary], int, date]:
    """Per staff member over a date range of completed days: today is on the daily register
    until it is over. Returns the rows, the number of school days and the last day counted."""
    last = min(last, reports.today() - timedelta(days=1))
    if last < first:
        return [], 0, last
    school = school_day_set(db, first, last)
    start, grace = late_after(db)
    people = staff_list(db, include_inactive=False)
    entries = _entries(db, first, last, [p.id for p in people])
    rows = []
    for member in people:
        days = _days_for([e for e in entries if e.staff_id == member.id], first, last, school, start, grace).values()
        counted = [d for d in days if d.school_day]
        rows.append(Summary(
            member=member,
            school_days=len(counted),
            present=sum(1 for d in counted if d.present),
            absent=sum(1 for d in counted if not d.present),
            late=sum(1 for d in counted if d.late_minutes),
            minutes_late=sum(d.late_minutes for d in counted),
            manual=sum(1 for d in counted if d.manual),
            extra_days=sum(1 for d in days if d.present and not d.school_day),
        ))
    return rows, len(school), last


def my_week(db: Session, user: User) -> list[Day] | None:
    """A teacher's own clock-ins this week, for their home page."""
    member = db.scalar(select(StaffMember).where(StaffMember.user_id == user.id))
    if member is None:
        return None
    today = reports.today()
    monday = today - timedelta(days=today.weekday())
    return list(reversed(history(db, member, monday, today)))
