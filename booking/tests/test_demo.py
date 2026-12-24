from datetime import datetime, time, timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from booking.demo import KEEP_DAYS, PREFIX, mark_past_visits, refresh_demo_visits
from booking.models import Appointment
from booking.services import book_appointment, send_due_reminders

from .factories import make_doctor, make_patient, tomorrow


def at(hour, minute=0, days=0):
    day = timezone.localdate() + timedelta(days=days)
    return mock.patch("django.utils.timezone.now",
                      return_value=timezone.make_aware(datetime.combine(day, time(hour, minute))))


class DemoVisitTests(TestCase):
    def setUp(self):
        self.doctors = [make_doctor(f"Doctor {i}", slot_minutes=20) for i in range(5)]
        self.today = timezone.localdate()

    def test_fills_today_and_the_next_open_days(self):
        with at(8):
            self.assertEqual(refresh_demo_visits(), 60)
        for i in range(3):
            self.assertEqual(Appointment.objects.filter(date=self.today + timedelta(days=i)).count(), 20)

    def test_running_again_adds_nothing(self):
        with at(8):
            refresh_demo_visits()
            self.assertEqual(refresh_demo_visits(), 0)

    def test_skips_days_the_clinic_is_closed(self):
        for doctor in self.doctors:
            doctor.working_hours.filter(weekday=tomorrow().weekday()).delete()
        with at(8):
            refresh_demo_visits()
        self.assertFalse(Appointment.objects.filter(date=tomorrow()).exists())
        self.assertTrue(Appointment.objects.filter(date=self.today + timedelta(days=3)).exists())

    def test_old_made_up_visits_go_but_real_ones_stay(self):
        with at(8):
            refresh_demo_visits()
            real = book_appointment(patient=make_patient(), doctor=self.doctors[0], day=tomorrow(),
                                    start=self.doctors[0].available_slots(tomorrow())[0])
        with at(8, days=KEEP_DAYS + 4):
            refresh_demo_visits()
        self.assertFalse(Appointment.objects.filter(date=self.today).exists())
        real.refresh_from_db()
        self.assertEqual(real.status, Appointment.Status.BOOKED)

    def test_finished_visits_get_marked_and_real_ones_do_not(self):
        with at(8):
            real = book_appointment(patient=make_patient(), doctor=self.doctors[0], day=self.today, start=time(9, 0))
            refresh_demo_visits()
        with at(20):
            mark_past_visits()
        made_up = Appointment.objects.filter(date=self.today, patient__username__startswith=PREFIX)
        self.assertFalse(made_up.filter(status="booked").exists())
        self.assertFalse(made_up.filter(holds_slot=True).exists())
        real.refresh_from_db()
        self.assertEqual(real.status, Appointment.Status.BOOKED)

    def test_made_up_patients_get_no_email_and_cannot_log_in(self):
        with at(8):
            refresh_demo_visits()
            self.assertEqual(send_due_reminders(), 0)
        self.assertEqual(mail.outbox, [])
        self.assertFalse(User.objects.filter(username__startswith=PREFIX).first().has_usable_password())

    def test_cron_adds_visits_only_when_switched_on(self):
        def run():
            return self.client.get("/internal/cron/send-reminders", HTTP_AUTHORIZATION="Bearer s3cret")

        with at(8), self.settings(CRON_SECRET="s3cret", DEMO_VISITS=False):
            run()
            self.assertFalse(Appointment.objects.exists())
        with at(8), self.settings(CRON_SECRET="s3cret", DEMO_VISITS=True):
            self.assertJSONEqual(run().content, {"sent": 0, "demo_visits": 60})

    def test_empty_day_points_to_the_next_day_with_visits(self):
        self.client.force_login(User.objects.create_user("desk", password="x", is_staff=True))
        book_appointment(patient=make_patient(), doctor=self.doctors[0], day=tomorrow(), start=time(9, 0))
        response = self.client.get(reverse("booking:dashboard"))
        self.assertEqual(response.context["next_busy"], tomorrow())
        self.assertContains(response, f"?date={tomorrow():%Y-%m-%d}")
