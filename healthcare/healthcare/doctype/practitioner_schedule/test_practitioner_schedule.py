# Copyright (c) 2018, Frappe Technologies Pvt. Ltd. and Contributors
# See license.txt


from datetime import time, timedelta

import frappe

from healthcare.tests.utils import HealthcareTestSuite


class TestPractitionerSchedule(HealthcareTestSuite):
	def test_blank_maximum_appointments_saves_as_uncapped(self):
		# maximum_appointments is nullable - blank must mean "no cap", not crash.
		schedule = new_schedule_with_slot()
		schedule.insert(ignore_permissions=True)

	def test_maximum_appointments_within_slot_capacity_saves(self):
		schedule = new_schedule_with_slot(maximum_appointments=6)
		schedule.insert(ignore_permissions=True)

	def test_maximum_appointments_above_slot_capacity_raises(self):
		schedule = new_schedule_with_slot(maximum_appointments=99)
		self.assertRaises(frappe.ValidationError, schedule.insert, ignore_permissions=True)

	def test_midnight_slot_capacity(self):
		for start, end in (
			("00:00:00", "01:00:00"),
			(timedelta(), timedelta(hours=1)),
			(time(0), time(1)),
			(timedelta(), "01:00:00"),
		):
			with self.subTest(start=start, end=end):
				schedule = new_schedule_with_slot(maximum_appointments=2)
				slot = schedule.time_slots[0]
				slot.from_time, slot.to_time = start, end
				schedule.validate()
				slot.maximum_appointments = 3
				self.assertRaises(frappe.ValidationError, schedule.validate)


def new_schedule_with_slot(maximum_appointments=None):
	return frappe.get_doc(
		{
			"doctype": "Practitioner Schedule",
			"schedule_name": "_Test Slot Capacity Schedule",
			"time_slots": [
				{
					"day": "Monday",
					"from_time": "09:00:00",
					"to_time": "12:00:00",
					"duration": 30,
					"maximum_appointments": maximum_appointments,
				}
			],
		}
	)
