import frappe


def remember_email_change(doc, method=None):
	# a nested save inside this one (erpnext's set_default_role) resets has_value_changed before on_update
	if doc.has_value_changed("email"):
		doc.flags.email_changed = True


def sync_email_to_patients(doc, method=None):
	if not doc.flags.pop("email_changed", None):
		return
	patients = frappe.get_all(
		"Patient", filters={"user_id": doc.name, "email": ["!=", doc.email]}, pluck="name"
	)
	for patient in patients:
		update_patient_email(patient, doc.email)


def update_patient_email(patient_name: str, email: str):
	patient = frappe.get_doc("Patient", patient_name)
	patient.email = email
	# system-side sync: a portal user changing their own login email has no write access to Patient
	patient.save(ignore_permissions=True)
