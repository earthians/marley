# Copyright (c) 2015, ESS LLP and Contributors
# See license.txt


import os

import frappe
from frappe.tests.classes.context_managers import freeze_time
from frappe.utils import add_days, getdate, nowdate

from healthcare.healthcare.doctype.patient.patient import get_patient_detail
from healthcare.tests.factories.encounters import create_patient
from healthcare.tests.utils import HealthcareTestSuite


class TestPatient(HealthcareTestSuite):
	def test_customer_created(self):
		frappe.db.set_single_value("Healthcare Settings", "link_customer_to_patient", 1)
		patient = "_Test Patient"
		self.assertTrue(frappe.db.get_value("Patient", patient, "customer"))

	def test_patients_with_the_same_name_get_a_running_number(self):
		frappe.db.set_single_value("Healthcare Settings", "patient_name_by", "Patient Name")
		names = [create_patient(patient_name="_Test Namesake") for _ in range(3)]
		self.assertEqual(names, ["_Test Namesake", "_Test Namesake - 1", "_Test Namesake - 2"])

	def test_patient_detail_includes_the_latest_vital_signs(self):
		for days_ago, temperature in ((2, "37.5"), (0, "38.2")):
			self.create_vital_signs(add_days(nowdate(), -days_ago), temperature)

		details = get_patient_detail("_Test Patient")

		self.assertEqual(details["patient_name"], "_Test Patient")
		self.assertEqual(details["temperature"], "38.2")

	def create_vital_signs(self, signs_date, temperature):
		vital_signs = frappe.new_doc("Vital Signs")
		vital_signs.update(
			{
				"patient": "_Test Patient",
				"signs_date": signs_date,
				"signs_time": "09:00:00",
				"temperature": temperature,
			}
		)
		vital_signs.insert()

	def test_patient_registration(self):
		registration_item = "_Test Registration"
		settings = frappe.get_single("Healthcare Settings")
		settings.collect_registration_fee = 1
		settings.registration_item = registration_item
		settings.registration_fee = 500
		settings.save()

		patient = create_patient()
		patient = frappe.get_doc("Patient", patient)
		self.assertEqual(patient.status, "Disabled")

		frappe.db.set_single_value("Global Defaults", "default_company", "_Test Company")
		# check sales invoice and patient status
		result = patient.invoice_patient_registration()
		self.assertTrue(frappe.db.exists("Sales Invoice", result.get("name")))

		invoice_doc = frappe.get_doc("Sales Invoice", result.get("name"))
		self.assertTrue(invoice_doc.status, "Draft")

		invoice_doc.submit()
		self.assertTrue(patient.status, "Active")

		settings.collect_registration_fee = 0
		settings.save()

	def test_patient_contact(self):
		frappe.db.delete("Patient", {"name": ["like", "_Test Contact Patient%"]})
		frappe.db.delete("Customer", {"name": ["like", "_Test Contact Patient%"]})
		frappe.db.delete("Contact", {"name": ["like", "_Test Contact Patient%"]})
		frappe.db.delete("Dynamic Link", {"parent": ["like", "_Test Contact Patient%"]})

		patient = create_patient(
			patient_name="_Test Contact Patient", email="test-patient@example.com", mobile="+91 0000000001"
		)
		customer = frappe.db.get_value("Patient", patient, "customer")
		self.assertTrue(customer)
		self.assertTrue(
			frappe.db.exists(
				"Dynamic Link", {"parenttype": "Contact", "link_doctype": "Patient", "link_name": patient}
			)
		)
		self.assertTrue(
			frappe.db.exists(
				"Dynamic Link", {"parenttype": "Contact", "link_doctype": "Customer", "link_name": customer}
			)
		)

		# a second patient linking with same customer
		new_patient = create_patient(
			email="test-patient@example.com", mobile="+91 0000000009", customer=customer
		)
		self.assertTrue(
			frappe.db.exists(
				"Dynamic Link", {"parenttype": "Contact", "link_doctype": "Patient", "link_name": new_patient}
			)
		)
		self.assertTrue(
			frappe.db.exists(
				"Dynamic Link", {"parenttype": "Contact", "link_doctype": "Customer", "link_name": customer}
			)
		)

	def test_patient_user(self):
		frappe.db.delete("User", {"email": "test-patient-user@example.com"})
		frappe.db.delete("Dynamic Link", {"parent": ["like", "_Test User Patient%"]})
		frappe.db.delete("Patient", {"name": ["like", "_Test User Patient%"]})

		patient = create_patient(
			patient_name="_Test User Patient",
			email="test-patient-user@example.com",
			mobile="+91 0000000009",
			create_user=True,
		)
		user = frappe.db.get_value("Patient", patient, "user_id")
		self.assertTrue(frappe.db.exists("User", user))

		new_patient = frappe.get_doc(
			{
				"doctype": "Patient",
				"first_name": "_Test Patient Duplicate User",
				"sex": "Male",
				"email": "test-patient-user@example.com",
				"mobile": "+91 0000000009",
				"invite_user": 1,
				"customer_group": "Individual",
			}
		)

		self.assertRaises(frappe.exceptions.DuplicateEntryError, new_patient.insert)

	def test_invite_links_the_existing_user_with_that_email(self):
		self.addCleanup(frappe.clear_cache, user="portal-other-user")
		patient = frappe.get_doc(
			{
				"doctype": "Patient",
				"first_name": "_Test Invite Existing Email",
				"sex": "Female",
				"email": "portal_id_other@marleyhealth.io",
				"invite_user": 1,
				"customer_group": "Individual",
			}
		).insert()

		self.assertEqual(patient.user_id, "portal-other-user")
		self.assertIn("Patient", frappe.get_roles("portal-other-user"))

	def test_patient_image_update_should_update_customer_image(self):
		settings = frappe.get_single("Healthcare Settings")
		settings.link_customer_to_patient = 1
		settings.save()

		patient_name = create_patient()
		patient = frappe.get_doc("Patient", patient_name)
		patient.image = os.path.abspath("assets/frappe/images/default-avatar.png")
		patient.save()

		customer = frappe.get_doc("Customer", patient.customer)
		self.assertEqual(customer.image, patient.image)

	def test_multiple_patients_linked_with_same_customer(self):
		frappe.db.delete("Patient")
		frappe.db.set_single_value("Healthcare Settings", "link_customer_to_patient", 1)

		patient_name_1 = create_patient(patient_name="John Doe")
		p1_customer_name = frappe.get_value("Patient", patient_name_1, "customer")
		p1_customer = frappe.get_doc("Customer", p1_customer_name)
		self.assertEqual(p1_customer.customer_name, "John Doe")

		patient_name_2 = create_patient(patient_name="Jane Doe", customer=p1_customer.name)
		p2_customer_name = frappe.get_value("Patient", patient_name_2, "customer")
		p2_customer = frappe.get_doc("Customer", p2_customer_name)

		self.assertEqual(p1_customer_name, p2_customer_name)
		self.assertEqual(p2_customer.customer_name, "John Doe")

	def test_future_dob_not_allowed(self):
		patient = frappe.new_doc("Patient")
		patient.first_name = "Future Born"
		patient.sex = "Female"
		patient.dob = add_days(nowdate(), 1)

		self.assertRaises(frappe.ValidationError, patient.insert)

		patient.dob = nowdate()
		patient.insert()
		self.assertEqual(getdate(patient.dob), getdate())


class TestPatientAge(HealthcareTestSuite):
	"""Age drives dosing, so each edge of the calendar is pinned to a date."""

	def age_on(self, today, dob):
		with freeze_time(today):
			age = frappe.new_doc("Patient", dob=dob).age
		return (age.years, age.months, age.days)

	def test_a_birthday_adds_a_whole_year(self):
		self.assertEqual(self.age_on("2027-06-16", "1990-06-16"), (37, 0, 0))

	def test_the_day_before_a_birthday_is_still_the_younger_age(self):
		self.assertEqual(self.age_on("2027-06-15", "1990-06-16"), (36, 11, 30))

	def test_a_newborn_counts_in_days(self):
		self.assertEqual(self.age_on("2027-06-16", "2027-06-06"), (0, 0, 10))

	def test_a_leap_day_birthday_falls_on_28_february_in_other_years(self):
		self.assertEqual(self.age_on("2027-02-27", "2024-02-29"), (2, 11, 29))
		self.assertEqual(self.age_on("2027-02-28", "2024-02-29"), (3, 0, 0))
