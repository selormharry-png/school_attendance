"""Admin command line.

    python -m app.cli create-admin --email head@school.edu.gh --name "Head Teacher"
    python -m app.cli reset-password --email head@school.edu.gh
    python -m app.cli seed-demo          # fake data for trying the app out

Passwords are never taken as command-line arguments (they would end up in shell
history and process listings). Set ADMIN_PASSWORD in the environment, type one at
the prompt, or pass --generate to get a random one printed once.
"""

import argparse
import getpass
import os
import random
import sys
from datetime import datetime, time, timedelta, timezone
from uuid import uuid4

from sqlalchemy import func, select

from . import audit, fees, reports, retention, services, staff
from .database import SessionLocal
from .models import AttendanceRecord, ReportType, Role, SchoolClass, Student, User
from .security import generate_temp_password, hash_password, password_problem


def _read_password(generate: bool) -> tuple[str, bool]:
    """Returns (password, was_generated)."""
    if generate:
        return generate_temp_password(14), True
    password = os.environ.get("ADMIN_PASSWORD")
    if not password:
        if not sys.stdin.isatty():
            sys.exit("No password given. Set ADMIN_PASSWORD, run interactively, or use --generate.")
        password = getpass.getpass("Password: ")
        if password != getpass.getpass("Repeat password: "):
            sys.exit("Passwords do not match.")
    problem = password_problem(password)
    if problem:
        sys.exit(problem)
    return password, False


def create_admin(args) -> None:
    email = services.normalize_email(args.email)
    password, generated = _read_password(args.generate)
    with SessionLocal() as db:
        audit.act_as_command_line(db)
        if db.scalar(select(User.id).where(User.email == email)):
            sys.exit(f"An account for {email} already exists. Use reset-password instead.")
        db.add(
            User(
                email=email,
                full_name=args.name.strip(),
                role=Role.ADMIN,
                password_hash=hash_password(password),
                must_change_password=generated,
            )
        )
        db.commit()
    print(f"Admin account created for {email}.")
    if generated:
        print(f"Temporary password (shown once, you must change it at first sign-in): {password}")


def reset_password(args) -> None:
    email = services.normalize_email(args.email)
    password, generated = _read_password(args.generate)
    with SessionLocal() as db:
        audit.act_as_command_line(db)
        user = db.scalar(select(User).where(User.email == email))
        if user is None:
            sys.exit(f"No account for {email}.")
        user.password_hash = hash_password(password)
        user.must_change_password = generated
        user.token_version += 1  # signs out every existing session
        user.failed_logins = 0
        user.locked_until = None
        db.commit()
    print(f"Password reset for {email}. Existing sessions were signed out.")
    if generated:
        print(f"Temporary password (shown once): {password}")


DEMO_CLASSES = ["Basic 4A", "Basic 5B", "KG 2"]
DEMO_STUDENTS = [
    ("Kofi Demo", "D-001", "Parent One", "parent1@example.com", 0),
    ("Abena Demo", "D-002", "Parent Two", "parent2@example.com", 0),
    ("Yaw Demo", "D-003", "Parent Three", "parent3@example.com", 0),
    ("Esi Demo", "D-004", "Parent Four", "parent4@example.com", 1),
    ("Kwame Demo", "D-005", "Parent Five", "parent5@example.com", 1),
    ("Akua Demo", "D-006", "Parent One", "parent1@example.com", 1),  # second child, same parent
    ("Ama Demo", "D-007", "Parent Two", "parent2@example.com", 2),  # nursery
]
DEMO_GRADED = ["English Language", "Mathematics", "Integrated Science", "Social Studies",
               "Computing (ICT)", "French", "Creative Arts and Design"]
DEMO_DESCRIPTIVE = [
    ("Language and Literacy", "Phonics, Storytelling"),
    ("Mathematical Concepts", "Counting, Shapes"),
    ("Creative and Expressive Arts", "Music, Colouring"),
    ("Social and Emotional Growth", "Sharing, Hygiene"),
    ("Physical Development", "Fine and gross motor skills"),
]


def _seed_report_cards(db, classes, teacher) -> None:
    """A term that is running now, subjects, results and a few weeks of arrivals."""
    rng = random.Random(7)  # the same demo every time
    today = reports.today()
    start = today - timedelta(days=today.weekday(), weeks=5)
    term = reports.save_term(db, academic_year=f"{start.year} - {start.year + 1}", name="Term 1",
                             starts_on=start, ends_on=start + timedelta(weeks=12, days=4))
    reports.add_holiday(db, term, start + timedelta(weeks=2, days=4), None, "Public holiday")
    graded = [reports.create_subject(db, name=n, detail="", kind=ReportType.GRADED, position=i)
              for i, n in enumerate(DEMO_GRADED)]
    descriptive = [reports.create_subject(db, name=n, detail=d, kind=ReportType.DESCRIPTIVE, position=i)
                   for i, (n, d) in enumerate(DEMO_DESCRIPTIVE)]
    *school_classes, nursery = classes
    for cls in school_classes:
        reports.save_class_settings(db, cls, report_type=ReportType.GRADED, class_teacher_id=teacher.id,
                                    subject_ids=[s.id for s in graded])
    reports.save_class_settings(db, nursery, report_type=ReportType.DESCRIPTIVE, class_teacher_id=teacher.id,
                                subject_ids=[s.id for s in descriptive])
    for cls in classes:
        students = reports.class_students(db, cls)
        for subject in cls.subjects:
            entries = {}
            for s in students:
                if subject.kind == ReportType.DESCRIPTIVE:
                    entries[s.id] = {"level": rng.choice(["CD", "CD", "DA", "EM"]), "remark": ""}
                else:
                    entries[s.id] = {"class_score": str(rng.randint(36, 59) / 2),
                                     "exam_score": str(rng.randint(70, 136) / 2), "remark": ""}
            reports.save_subject_sheet(db, teacher, cls, term, subject, entries)
    tz = services.school_tz()
    for s in db.scalars(select(Student)):
        for day in reports.school_days(term, until=today - timedelta(days=1)):
            if rng.random() < 0.95:
                at = datetime.combine(day, time(7, rng.randint(0, 50)), tzinfo=tz).astimezone(timezone.utc)
                db.add(AttendanceRecord(client_id=str(uuid4()), student_id=s.id, class_id=s.class_id,
                                        kind="in", occurred_at=at, source="demo", recorded_by=teacher.id))



DEMO_FEES = {"KG 2": [("Tuition", "850"), ("Feeding", "300"), ("PTA dues", "50")]}
DEMO_FEES_DEFAULT = [("Tuition", "1,200"), ("Books and stationery", "250"), ("ICT levy", "80"), ("PTA dues", "50")]


def _seed_fees(db, teacher) -> None:
    """Fees for every class this term, everyone billed, and a few payments."""
    rng = random.Random(11)
    term = reports.current_term(db)
    today = reports.today()
    for cls in db.scalars(select(SchoolClass).order_by(SchoolClass.name)):
        for i, (name, amount) in enumerate(DEMO_FEES.get(cls.name, DEMO_FEES_DEFAULT)):
            fees.add_fee_item(db, term, cls, name=name, amount=amount, position=i)
        fees.bill_class(db, cls, term)
    for s in db.scalars(select(Student).order_by(Student.id)):
        owed = fees.statement(db, s, term).charges
        share = rng.choice([1.0, 1.0, 0.5, 0.25, 0])  # some paid in full, some part, some nothing
        if share:
            method = rng.choice(["cash", "momo", "bank"])
            payment = fees.record_payment(
                db, teacher, s, term, amount=fees.money(int(owed * share)), method=method,
                paid_on=max(term.starts_on, today - timedelta(days=rng.randint(1, 20))),
                reference="" if method == "cash" else f"DEMO-{rng.randint(100000, 999999)}",
                payer=s.parent.full_name,
            )
            payment.received_by = None  # demo data: nobody at the office took this money


def _seed_staff(db, teacher) -> None:
    """The demo teacher and two other staff on a device, with three weeks of scans."""
    rng = random.Random(5)
    device = staff.add_device(db, serial="DEMO0000001", name="Main gate")
    people = [
        staff.save_staff(db, None, full_name="", job_title="Class teacher", pin="12", user_id=teacher.id),
        staff.save_staff(db, None, full_name="Kwesi Mensah", job_title="Security", pin="7", user_id=None),
        staff.save_staff(db, None, full_name="Efua Owusu", job_title="Bursar", pin="21", user_id=None),
    ]
    today = reports.today()
    lines = []
    for day in sorted(staff.school_day_set(db, today - timedelta(weeks=3), today - timedelta(days=1))):
        for member in people:
            if rng.random() < 0.08:
                continue  # away that day
            arrive = datetime.combine(day, time(7, 0)) + timedelta(minutes=rng.randint(-25, 40))
            leave = datetime.combine(day, time(15, 30)) + timedelta(minutes=rng.randint(-20, 60))
            for at in (arrive, leave):
                fields = [member.device_pin, f"{at:%Y-%m-%d %H:%M:%S}", "0", "1", "0", "0", "0"]
                lines.append("\t".join(fields))  # as a device sends them
    staff.receive_attlog(db, device, "\n".join(lines))


def seed_demo(args) -> None:
    with SessionLocal() as db:
        if db.scalar(select(func.count()).select_from(Student)) and not args.force:
            sys.exit("Students already exist. Refusing to add demo data (use --force to override).")
        classes = [services.create_class(db, name) for name in DEMO_CLASSES]
        teacher, teacher_pw = services.create_user(
            db, email="teacher@example.com", full_name="Demo Teacher", role=Role.TEACHER
        )
        services.set_teacher_classes(db, teacher, [c.id for c in classes])
        parent_pw: dict[str, str] = {}
        for name, adm, pname, pemail, ci in DEMO_STUDENTS:
            _, parent, temp = services.register_student(
                db, full_name=name, admission_no=adm, parent_name=pname,
                parent_email=pemail, class_id=classes[ci].id,
            )
            if temp:
                parent_pw[parent.email] = temp
        db.flush()
        _seed_report_cards(db, classes, teacher)
        _seed_fees(db, teacher)
        _seed_staff(db, teacher)
        # Demo accounts skip the forced password change so they are easy to try.
        for user in db.scalars(select(User).where(User.role != Role.ADMIN)):
            user.must_change_password = False
        db.commit()
    print("Demo data created. These accounts are for trying the app only; delete them before real use.\n")
    print(f"  teacher@example.com   {teacher_pw}")
    for email, pw in parent_pw.items():
        print(f"  {email:<22}{pw}")


def purge(args) -> None:
    """Run the data retention deletion now (the server also runs it once a day)."""
    with SessionLocal() as db:
        result = retention.purge(db, dry_run=args.dry_run)
        if args.dry_run:
            db.rollback()
            print("Would delete:", result.summary())
            for line in result.names:
                print("  " + line)
        else:
            db.commit()
            print("Deleted:", result.summary())


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("create-admin", help="create the first (or another) admin account")
    p.add_argument("--email", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--generate", action="store_true", help="generate a random password")
    p.set_defaults(func=create_admin)

    p = sub.add_parser("reset-password", help="set a new password for any account, including admins")
    p.add_argument("--email", required=True)
    p.add_argument("--generate", action="store_true")
    p.set_defaults(func=reset_password)

    p = sub.add_parser("seed-demo", help="add fake classes, a teacher and students")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=seed_demo)

    p = sub.add_parser("purge", help="delete former students' records past the keeping periods")
    p.add_argument("--dry-run", action="store_true", help="only show what would be deleted")
    p.set_defaults(func=purge)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
