# Copyright (c) 2018, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import to_timedelta


class PractitionerSchedule(Document):
	def autoname(self):
		self.name = self.schedule_name

	def validate(self):
		for slot in self.time_slots or []:
			start, end = slot.get("from_time"), slot.get("to_time")
			duration = slot.get("duration")
			# A midnight Time can be timedelta(0) on a reloaded schedule.
			if start in (None, "") or end in (None, "") or not duration:
				continue

			interval = to_timedelta(end) - to_timedelta(start)
			maximum_apps = int(abs(interval.total_seconds()) / 60 / duration)
			if (slot.get("maximum_appointments") or 0) > maximum_apps:
				msg = _("Maximum appointments cannot be more than {0} in row #{1}").format(
					maximum_apps, slot.get("idx")
				)
				frappe.throw(msg)
