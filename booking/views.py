from collections import Counter, defaultdict
from datetime import date, time, timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import redirect_to_login
from django.db import connection
from django.db.models import Max, Min
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from .demo import mark_past_visits, refresh_demo_visits
from .forms import BookingForm, SignUpForm
from .models import Appointment, Doctor, Specialty, WorkingHours
from .services import BookingError, book_appointment, booking_window, cancel_appointment


# How many days ahead the doctors list and the booking calendar look for free times.
LOOKAHEAD_DAYS = 21
# The trunk-slice dial on the home page: one ring per doctor, a few days to flip through.
DIAL_DOCTORS = 7
DIAL_DAYS = 5


def _date_param(request, name="date"):
    """A date from the query string, or None when it is missing or not a real date.

    parse_date raises ValueError for well-formed impossible dates such as 2026-02-31.
    """
    try:
        return parse_date(request.GET.get(name, ""))
    except ValueError:
        return None


def _safe_next(request, fallback):
    """The ?next= path if it stays on this site, so sign-up can't be used to redirect elsewhere."""
    target = request.GET.get("next", "")
    if url_has_allowed_host_and_scheme(target, {request.get_host()}, require_https=request.is_secure()):
        return target
    return fallback


def _lookahead_days():
    first_day, last_day = booking_window()
    count = min(LOOKAHEAD_DAYS, (last_day - first_day).days + 1)
    return [first_day + timedelta(days=i) for i in range(count)]


def _part_of_day(slots):
    groups = [("Morning", []), ("Afternoon", []), ("Evening", [])]
    for slot in slots:
        index = 0 if slot < time(12) else 1 if slot < time(17) else 2
        groups[index][1].append(slot)
    return [(name, items) for name, items in groups if items]


def _dial_data(doctors, days, free):
    """Free times for the home page dial: the next few days that have any, for each doctor."""
    today = timezone.localdate()
    doctors = [d for d in doctors if d.next_free][:DIAL_DOCTORS]
    open_days = [day for day in days if any(free[d.pk][day] for d in doctors)][:DIAL_DAYS]
    return {
        "doctors": [
            {
                "name": str(d),
                "specialty": d.specialty.name,
                "minutes": d.slot_minutes,
                "url": reverse("booking:doctor_detail", args=[d.pk]),
            }
            for d in doctors
        ],
        "days": [
            {
                "date": day.isoformat(),
                "label": "Today" if day == today else f"{day:%a} {day.day}",
                "long": "today" if day == today else f"{day:%A} {day.day} {day:%B}",
                "slots": [[f"{slot:%H:%M}" for slot in free[d.pk][day]] for d in doctors],
            }
            for day in open_days
        ],
    }


def home(request):
    doctors = Doctor.objects.filter(is_active=True).select_related("specialty").prefetch_related("working_hours")
    specialties = list(Specialty.objects.filter(doctors__is_active=True).distinct())
    # An unknown specialty in the URL shows everyone rather than an empty list.
    selected = next((s for s in specialties if str(s.pk) == request.GET.get("specialty")), None)
    if selected:
        doctors = doctors.filter(specialty=selected)
    doctors = list(doctors)

    # One query for every doctor's bookings, then the next few free times per doctor.
    days = _lookahead_days()
    taken = defaultdict(set)
    booked = Appointment.objects.filter(
        doctor__in=doctors, date__in=days, status=Appointment.Status.BOOKED
    ).values_list("doctor_id", "date", "start_time")
    for doctor_id, day, start in booked:
        taken[doctor_id].add((day, start))
    soonest = []
    free = {}
    for doctor in doctors:
        by_day = free[doctor.pk] = doctor.free_slots_by_day(days, taken=taken[doctor.pk])
        doctor.next_free = [(day, slot) for day in days for slot in by_day[day]][:3]
        if doctor.next_free:
            soonest.append((doctor.next_free[0], doctor))
            doctor.next_day_slots = by_day[doctor.next_free[0][0]]
    soonest.sort(key=lambda item: item[0])

    return render(
        request,
        "booking/home.html",
        {
            "doctors": doctors,
            "soonest": [(doctor, day, slot) for (day, slot), doctor in soonest[:3]],
            "dial": _dial_data(doctors, days, free),
            "specialties": specialties,
            "selected_specialty": selected,
            "today": timezone.localdate(),
        },
    )


def doctor_detail(request, pk):
    doctor = get_object_or_404(
        Doctor.objects.select_related("specialty").prefetch_related("working_hours"), pk=pk, is_active=True
    )
    first_day, last_day = booking_window()
    window = [first_day + timedelta(days=i) for i in range((last_day - first_day).days + 1)]
    working_weekdays = {hours.weekday for hours in doctor.working_hours.all()}
    open_days = [d for d in window if d.weekday() in working_weekdays]

    days = _lookahead_days()
    free = doctor.free_slots_by_day(days)
    calendar = [
        {"day": d, "open": d.weekday() in working_weekdays, "free": len(free[d])} for d in days
    ]

    selected = _date_param(request)
    if selected not in open_days:
        selected = next((d for d in days if free[d]), None)

    form = BookingForm(request.POST or None)
    if request.method == "POST":
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if form.is_valid():
            try:
                appointment = book_appointment(
                    patient=request.user,
                    doctor=doctor,
                    day=form.cleaned_data["date"],
                    start=form.cleaned_data["start_time"],
                    reason=form.cleaned_data["reason"],
                )
            except BookingError as exc:
                messages.error(request, str(exc))
                selected = form.cleaned_data["date"]
            else:
                messages.success(
                    request,
                    f"Booked with {doctor} on {appointment.date:%A %d %B} at "
                    f"{appointment.start_time:%H:%M}. A confirmation email is on its way.",
                )
                # My visits shows this one as a freshly stamped card, once.
                request.session["just_booked"] = appointment.pk
                return redirect("booking:my_appointments")
        else:
            messages.error(request, "Please pick a time slot.")

    if selected is None:
        slots = []
    elif selected in free:
        slots = doctor.available_slots(selected) if request.method == "POST" else free[selected]
    else:
        slots = doctor.available_slots(selected)

    # A time from a link (or a failed booking) may have gone since; never show it as picked.
    preselected = request.POST.get("start_time") or request.GET.get("time", "")
    if preselected not in {f"{slot:%H:%M}" for slot in slots}:
        if preselected and request.method == "GET":
            messages.error(request, "That time is no longer free. Please pick another.")
        preselected = ""

    return render(
        request,
        "booking/doctor_detail.html",
        {
            "doctor": doctor,
            "calendar": calendar,
            "selected": selected,
            "slots": slots,
            "slot_groups": _part_of_day(slots),
            "preselected": preselected,
            "form": form,
        },
    )


@login_required
def my_appointments(request):
    now = timezone.localtime()
    appointments = request.user.appointments.select_related("doctor", "doctor__specialty")
    upcoming = [a for a in appointments.filter(status=Appointment.Status.BOOKED) if a.starts_at > now]
    past = [a for a in appointments.order_by("-date", "-start_time") if a not in upcoming][:20]
    # The big card is the visit just booked, if there is one, otherwise the next visit.
    just_booked = request.session.pop("just_booked", None)
    featured = next((a for a in upcoming if a.pk == just_booked), None)
    is_new = featured is not None
    if not is_new and upcoming:
        featured = upcoming[0]
    return render(
        request,
        "booking/my_appointments.html",
        {
            "featured": featured,
            "is_new": is_new,
            "others": [a for a in upcoming if a is not featured],
            "past": past,
        },
    )


@login_required
@require_POST
def cancel(request, pk):
    appointment = get_object_or_404(Appointment, pk=pk, patient=request.user)
    try:
        cancel_appointment(appointment)
    except BookingError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "Your appointment was cancelled.")
    return redirect("booking:my_appointments")


def signup(request):
    if request.user.is_authenticated:
        return redirect("booking:home")
    form = SignUpForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user)
        messages.success(request, f"Welcome, {user.first_name}. You can book an appointment now.")
        return redirect(_safe_next(request, "booking:home"))
    return render(request, "registration/signup.html", {"form": form, "next": _safe_next(request, "")})


def _minutes(value):
    return value.hour * 60 + value.minute


def _day_sheet(appointments, now=None):
    """Group a day's visits by doctor and place each one on a shared time axis, in percent."""
    hours = WorkingHours.objects.aggregate(first=Min("start_time"), last=Max("end_time"))
    starts = [_minutes(a.start_time) for a in appointments]
    ends = [_minutes(a.end_time) for a in appointments]
    if hours["first"]:
        starts.append(_minutes(hours["first"]))
        ends.append(_minutes(hours["last"]))
    if not starts:
        return {"doctors": [], "hours": [], "now": None}
    first, last = min(starts) // 60, -(-max(ends) // 60)
    span = max(last - first, 1) * 60

    def percent(minutes):
        return f"{(minutes - first * 60) / span * 100:.3f}"

    by_doctor = {}
    for a in appointments:
        a.left = percent(_minutes(a.start_time))
        a.width = f"{(_minutes(a.end_time) - _minutes(a.start_time)) / span * 100:.3f}"
        by_doctor.setdefault(a.doctor, []).append(a)
    at = _minutes(now) if now else None
    return {
        "doctors": list(by_doctor.items()),
        "hours": [{"label": h, "left": percent(h * 60)} for h in range(first, last + 1)],
        "now": percent(at) if at is not None and first * 60 <= at <= last * 60 else None,
    }


@staff_member_required
def dashboard(request):
    today = timezone.localdate()
    day = _date_param(request) or today
    if not date(2000, 1, 1) <= day <= date(2100, 1, 1):
        day = today
    if settings.DEMO_VISITS:
        mark_past_visits()  # the daily job runs in the morning, so catch up when someone looks
    everything = list(
        Appointment.objects.filter(date=day)
        .select_related("doctor", "patient")
        .order_by("doctor__name", "start_time")
    )
    tally = Counter(a.status for a in everything)
    counts = {status: tally[status] for status in Appointment.Status.values}
    appointments = [a for a in everything if a.status != Appointment.Status.CANCELLED]
    next_busy = None
    if not appointments:
        next_busy = (
            Appointment.objects.filter(date__gt=day)
            .exclude(status=Appointment.Status.CANCELLED)
            .aggregate(day=Min("date"))["day"]
        )
    return render(
        request,
        "booking/dashboard.html",
        {
            "day": day,
            "previous_day": day - timedelta(days=1),
            "next_day": day + timedelta(days=1),
            "is_today": day == today,
            "next_busy": next_busy,
            "sheet": _day_sheet(appointments, timezone.localtime().time() if day == today else None),
            "counts": counts,
            "statuses": Appointment.Status,
        },
    )


@staff_member_required
@require_POST
def set_status(request, pk):
    appointment = get_object_or_404(Appointment, pk=pk)
    status = request.POST.get("status")
    back = f"{reverse('booking:dashboard')}?date={appointment.date:%Y-%m-%d}"
    if appointment.status != Appointment.Status.BOOKED:
        # A stale tab or a second click: don't change it again or email the patient twice.
        messages.error(request, f"That visit is already marked {appointment.get_status_display().lower()}.")
        return redirect(back)
    if status == Appointment.Status.CANCELLED:
        cancel_appointment(appointment, by_staff=True)
    elif status in (Appointment.Status.COMPLETED, Appointment.Status.NO_SHOW):
        appointment.status = status
        appointment.save(update_fields=["status", "holds_slot"])
    else:
        raise Http404("Unknown status")
    patient = appointment.patient.get_full_name() or appointment.patient.username
    messages.success(request, f"{patient} marked {appointment.get_status_display().lower()}.")
    return redirect(back)


def healthz(request):
    """Liveness/readiness probe: the app is up and can reach the database."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except Exception:
        return JsonResponse({"status": "error", "database": "unreachable"}, status=503)
    return JsonResponse({"status": "ok"})


def cron_send_reminders(request):
    """Daily job for Vercel Cron: reminders, and the demo's made-up visits. Vercel has no
    shell to run the commands.

    Vercel sends `Authorization: Bearer <CRON_SECRET>`; anything else is refused.
    """
    from django.utils.crypto import constant_time_compare

    from .services import send_due_reminders

    if not settings.CRON_SECRET:
        raise Http404("Cron endpoint is disabled")
    expected = f"Bearer {settings.CRON_SECRET}"
    if not constant_time_compare(request.headers.get("Authorization", ""), expected):
        return JsonResponse({"error": "unauthorized"}, status=401)
    result = {"sent": send_due_reminders()}
    if settings.DEMO_VISITS:
        result["demo_visits"] = refresh_demo_visits()
    return JsonResponse(result)
