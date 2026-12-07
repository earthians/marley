# Copyright (c) 2026, earthians Health Informatics Pvt. Ltd. and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.utils import add_to_date, get_datetime, now_datetime

from healthcare.healthcare.api.nursing_common import ChartAccess, Lapse, editable

# Used when the setting has never been saved. A Single doctype does not write
# its declared default until the form is saved once, and a null there would
# otherwise read as zero minutes, hiding a dose until the moment it is due.
DEFAULT_LEAD_TIME_MINUTES = 30

# An admission in any other state still has the patient on a ward.
CLOSED_ADMISSION_STATUSES = ("Discharged", "Cancelled")

# The round a nurse is working: how far back the pane and the snapshot look.
ROUND_WINDOW_HOURS = 12

# A dose that was given is done with. The exceptions stay in view, because a
# held or refused dose is something the next nurse needs to know about.
ROUND_STATUSES = ("Scheduled", "Held", "Refused", "Not Available")

# A missed dose falls outside the round by definition, but it is the exception
# that most needs attention, so it stays visible for a day.
MISSED_LOOKBACK_HOURS = 24

# How far back a run will reach. Without a floor, switching the setting on
# would materialise every dose since each order began; with one, a missed
# scheduler run is still caught up within a shift.
BACKFILL_HOURS = 12


class MedicationScheduleSettings:
	"""When a scheduled dose becomes a record a nurse can act on."""

	def __init__(self):
		self.settings = frappe.get_cached_doc("Healthcare Settings")

	@property
	def enabled(self):
		return bool(self.settings.auto_schedule_medication_doses)

	@property
	def lead_time_minutes(self):
		return int(self.settings.medication_dose_lead_time or DEFAULT_LEAD_TIME_MINUTES)


class MedicationSchedule:
	"""Doses falling due for a patient between two moments.

	Only inpatient orders are scheduled: administration is a ward activity, and
	an outpatient takes their own medication.
	"""

	def __init__(self, patient, until, since=None):
		self.patient = patient
		self.until = get_datetime(until)
		self.since = get_datetime(since) if since else None

	def due(self):
		return self.from_inpatient_orders()

	def in_window(self, scheduled_time):
		if scheduled_time > self.until:
			return False

		return self.since is None or scheduled_time >= self.since

	# ---- inpatient order sheet ----

	def from_inpatient_orders(self):
		doses = (self.as_dose(entry) for entry in self.entries_on_the_ward())
		return [dose for dose in doses if self.in_window(dose["scheduled_time"])]

	def entries_on_the_ward(self):
		"""Doses are given at the bedside, so the admission has to be open.
		Inpatient Medication Entry sets the entry status when it moves the
		stock; a drug that has not reached the ward cannot be administered.
		The date range only narrows the read: in_window decides to the minute."""
		order = frappe.qb.DocType("Inpatient Medication Order")
		entry = frappe.qb.DocType("Inpatient Medication Order Entry")
		query = (
			orders_on_the_ward(order)
			.join(entry)
			.on((entry.parent == order.name) & (entry.parenttype == "Inpatient Medication Order"))
			.select(
				entry.name,
				entry.drug,
				entry.drug_name,
				entry.dosage,
				entry.dosage_form,
				entry.date,
				entry.time,
				order.name.as_("order_name"),
				order.inpatient_record,
				order.practitioner,
				order.company,
			)
			.where(
				(order.patient == self.patient)
				& entry.status.isin(["Transferred", "Completed"])
				& (entry.date <= self.until.date())
			)
		)
		if self.since:
			query = query.where(entry.date >= self.since.date())

		return query.orderby(order.name).orderby(entry.idx).run(as_dict=True)

	def as_dose(self, entry):
		return {
			"drug_code": entry.drug,
			"drug_name": entry.drug_name,
			"dosage": entry.dosage,
			"dosage_form": entry.dosage_form,
			"scheduled_time": get_datetime(f"{entry.date} {entry.time}"),
			"order_doctype": "Inpatient Medication Order",
			"order_name": entry.order_name,
			"order_entry": entry.name,
			"inpatient_record": entry.inpatient_record,
			"practitioner": entry.practitioner,
			"company": entry.company,
		}


def orders_on_the_ward(order):
	"""Submitted medication orders whose admission is still open."""
	admission = frappe.qb.DocType("Inpatient Record")
	return (
		frappe.qb.from_(order)
		.join(admission)
		.on(admission.name == order.inpatient_record)
		.where((order.docstatus == 1) & admission.status.notin(CLOSED_ADMISSION_STATUSES))
	)


class MedicationScheduler:
	"""Turns due doses into Medication Administration records."""

	def __init__(self, patient, settings=None):
		self.patient = patient
		self.settings = settings or MedicationScheduleSettings()

	def build(self, until=None):
		if not self.settings.enabled:
			return []

		until = until or add_to_date(now_datetime(), minutes=self.settings.lead_time_minutes)
		since = add_to_date(now_datetime(), hours=-BACKFILL_HOURS)
		doses = MedicationSchedule(self.patient, until, since).due()
		self.recorded_keys = self.keys_already_recorded(doses)
		return [name for name in (self.record_dose(dose) for dose in doses) if name]

	def keys_already_recorded(self, doses):
		"""One read for the whole round, rather than one per dose."""
		keys = [self.dose_key(dose) for dose in doses]
		if not keys:
			return set()

		return set(
			frappe.get_all("Medication Administration", filters={"dose_key": ["in", keys]}, pluck="dose_key")
		)

	def record_dose(self, dose):
		"""The unique dose key means a dose described by two orders lands once,
		and that the round and the scheduler cannot both create it: whichever
		inserts second is refused by the database and backs out of that dose."""
		if self.already_recorded(dose):
			return None

		administration = frappe.get_doc(
			{"doctype": "Medication Administration", "patient": self.patient, **dose}
		)
		frappe.db.savepoint("dose")
		try:
			administration.insert(ignore_permissions=True)
		except (frappe.UniqueValidationError, frappe.DuplicateEntryError):
			frappe.db.rollback(save_point="dose")
			return None

		self.recorded_keys.add(administration.dose_key)
		return administration.name

	def already_recorded(self, dose):
		return self.dose_key(dose) in self.recorded_keys

	def dose_key(self, dose):
		return f"{self.patient}::{dose['drug_code']}::{dose['scheduled_time']}"


def lapse_missed_doses(patient=None):
	"""A dose still waiting once it leaves the round was never given. Mark it
	so, rather than letting it drop out of sight as though it never existed."""
	filters = {
		"status": "Scheduled",
		"scheduled_time": ["<", add_to_date(now_datetime(), hours=-ROUND_WINDOW_HOURS)],
	}
	if patient:
		filters["patient"] = patient

	return Lapse("Medication Administration", ("Scheduled",), filters).run()


def schedule_due_medications(patient=None):
	"""Run by the scheduler for every patient. Not whitelisted: a user only
	ever schedules one patient, through schedule_patient_medications."""
	settings = MedicationScheduleSettings()
	if not settings.enabled:
		return []

	lapse_missed_doses(patient)

	patients = [patient] if patient else patients_with_open_orders()
	return [name for one in patients for name in MedicationScheduler(one, settings).build()]


@frappe.whitelist()
def schedule_patient_medications(patient: str) -> list[str]:
	"""The pane bringing one patient's round up to date."""
	frappe.has_permission("Medication Administration", "create", throw=True)
	ChartAccess(patient).to_read()
	return schedule_due_medications(patient)


def patients_with_open_orders():
	"""Only patients still on a ward: a discharged patient's orders stay
	submitted for ever, and must not cost the scheduler a read every minute."""
	order = frappe.qb.DocType("Inpatient Medication Order")
	return orders_on_the_ward(order).select(order.patient).distinct().run(pluck=True)


def doses_on_the_round(patient, hours=ROUND_WINDOW_HOURS, statuses=None, limit=None):
	"""One definition of the round, so the pane and the snapshot agree."""
	filters = {
		"patient": patient,
		"scheduled_time": [">", add_to_date(now_datetime(), hours=-int(hours))],
	}
	if statuses:
		filters["status"] = ["in", statuses]

	return frappe.get_all(
		"Medication Administration",
		filters=filters,
		fields=[
			"name",
			"drug_code",
			"drug_name",
			"dosage",
			"dosage_form",
			"route",
			"scheduled_time",
			"administered_time",
			"status",
			"reason",
		],
		order_by="scheduled_time asc",
		limit=limit,
	)


@frappe.whitelist()
def get_due_medications(patient: str, hours: int = ROUND_WINDOW_HOURS) -> list[dict]:
	"""The round, plus any dose recently missed so it is not quietly forgotten."""
	schedule_patient_medications(patient)

	doses = doses_on_the_round(patient, hours, statuses=ROUND_STATUSES) + missed_doses(patient)
	return sorted(doses, key=lambda dose: dose.scheduled_time)


def missed_doses(patient, hours=MISSED_LOOKBACK_HOURS):
	return doses_on_the_round(patient, hours, statuses=["Missed"])


@frappe.whitelist()
def record_administration(
	administration: str,
	status: str,
	reason: str | None = None,
	route: str | None = None,
	second_check_by: str | None = None,
) -> str:
	dose = editable("Medication Administration", administration)
	dose.status = status
	dose.reason = reason
	if route:
		dose.route = route
	if second_check_by:
		dose.second_check_by = second_check_by
	dose.save()
	return dose.name
