"""Made-up visits that keep the public demo's front desk busy.

Only for a demo: `seed_demo` always calls this, and with DEMO_VISITS on (the default on
Vercel) the daily cron job does too. A real clinic must leave DEMO_VISITS off.
"""

import random
from datetime import timedelta

from django.contrib.auth.models import User
from django.db.models import Q
from django.utils import timezone

from .models import Appointment, Doctor

PREFIX = "demo-patient-"
OPEN_DAYS_FILLED = 3  # today (if open) and the next open days, so a late or missed run leaves no gap
VISITS_PER_DOCTOR = 4
KEEP_DAYS = 7  # the front desk can still page back through a week
MARK_AFTER = timedelta(minutes=90)  # recent visits stay unmarked, so a visitor has some to mark

PEOPLE = [
    "Hana Adel", "Youssef Nader", "Mariam Fathy", "Ali Mostafa", "Salma Tarek",
    "Ziad Hany", "Farida Amr", "Khaled Samy", "Nadine Ashraf", "Tamer Lotfy",
    "Dina Hosny", "Hassan Refaat", "Yara Magdy", "Sherif Kamal", "Malak Essam",
    "Amr Zaki", "Rana Helmy", "Mahmoud Saad", "Jana Wael", "Bassem Fouad",
]
REASONS = {
    "General Practice": ["Check-up", "Vaccination", "Cough", "Blood test results"],
    "Dentistry": ["Cleaning", "Toothache", "Filling", "Check-up"],
    "Dermatology": ["Rash", "Acne follow-up", "Mole check", "Dry skin"],
    "Pediatrics": ["Vaccination", "Fever", "Growth check", "Ear pain"],
    "Cardiology": ["ECG", "Blood pressure", "Follow-up", "Chest pain"],
}


def _demo_visits():
    # Sign-up requires an email, so an account without one can't belong to a visitor.
    return Appointment.objects.filter(patient__username__startswith=PREFIX, patient__email="")


def _patients():
    """The made-up patients. They can't log in and have no email, so nothing is ever sent."""
    names = {f"{PREFIX}{i:02}": name.split() for i, name in enumerate(PEOPLE, 1)}
    known = set(User.objects.filter(username__in=names).values_list("username", flat=True))
    User.objects.bulk_create(
        [
            User(username=username, first_name=first, last_name=last, password="!")
            for username, (first, last) in names.items()
            if username not in known
        ],
        ignore_conflicts=True,
    )
    return list(User.objects.filter(username__in=names, email="").order_by("username"))


def _fill(day, doctors, patients):
    """Give each doctor a few visits on `day`. Does nothing if the day already has enough."""
    if _demo_visits().filter(date=day).exclude(status=Appointment.Status.CANCELLED).count() >= len(doctors):
        return 0
    rng = random.Random(day.toordinal())
    busy = set(
        Appointment.objects.filter(date=day).values_list("patient_id", flat=True)
    )
    # One visit per person per day, so nobody is ever in two places at once.
    queue = [p for p in patients if p.pk not in busy]
    rng.shuffle(queue)
    visits = []
    for doctor in doctors:
        slots = doctor.free_slots_by_day([day], include_past=True)[day]
        reasons = REASONS.get(doctor.specialty.name, ["Check-up", "Follow-up"])
        for start in rng.sample(slots, min(VISITS_PER_DOCTOR, len(slots), len(queue))):
            visits.append(
                Appointment(
                    doctor=doctor, patient=queue.pop(), date=day, start_time=start,
                    end_time=doctor.visit_end(day, start), reason=rng.choice(reasons),
                )
            )
    # A visitor may book one of these times meanwhile. The unique index keeps their booking.
    Appointment.objects.bulk_create(visits, ignore_conflicts=True)
    return len(visits)


def mark_past_visits():
    """Mark made-up visits that are over as completed, with the odd no-show, as a front desk would."""
    cutoff = timezone.localtime() - MARK_AFTER
    over = list(
        _demo_visits()
        .filter(Q(date__lt=cutoff.date()) | Q(date=cutoff.date(), start_time__lt=cutoff.time()))
        .filter(status=Appointment.Status.BOOKED)
        .values_list("pk", "date", "start_time")
    )
    missed = [pk for pk, day, start in over if (day.toordinal() + start.hour * 7 + start.minute) % 9 == 0]
    done = [pk for pk, _, _ in over if pk not in missed]
    for ids, status in ((done, Appointment.Status.COMPLETED), (missed, Appointment.Status.NO_SHOW)):
        if ids:
            # update() skips save(), so holds_slot is released here.
            Appointment.objects.filter(pk__in=ids, status=Appointment.Status.BOOKED).update(
                status=status, holds_slot=None
            )


def refresh_demo_visits():
    """Drop old made-up visits and fill today and the next open days. Safe to run often."""
    today = timezone.localdate()
    _demo_visits().filter(date__lt=today - timedelta(days=KEEP_DAYS)).delete()
    doctors = list(
        Doctor.objects.filter(is_active=True).select_related("specialty").prefetch_related("working_hours")
    )
    open_weekdays = {hours.weekday for doctor in doctors for hours in doctor.working_hours.all()}
    days = [day for day in (today + timedelta(days=i) for i in range(14)) if day.weekday() in open_weekdays]
    patients = _patients()
    added = sum(_fill(day, doctors, patients) for day in days[:OPEN_DAYS_FILLED])
    mark_past_visits()
    return added
