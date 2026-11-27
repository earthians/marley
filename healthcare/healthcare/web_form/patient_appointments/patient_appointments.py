import frappe


def get_context(context):
	context.read_only = 1


def get_list_context(context):
	context.row_template = "erpnext/templates/includes/healthcare/appointment_row_template.html"
	context.get_list = get_appointment_list


def get_appointment_list(doctype, txt, filters, limit_start, limit_page_length=20, order_by="modified desc"):
<<<<<<< HEAD
	patient = get_patient()
	lab_tests = frappe.db.sql(
		"""select * from `tabPatient Appointment`
		where patient = %s and (status = 'Open' or status = 'Scheduled') order by appointment_date""",
		patient,
		as_dict=True,
=======
	patient = get_portal_patient()
	if not patient:
		return []
	return frappe.get_all(
		"Patient Appointment",
		filters={"patient": patient, "status": ["in", ["Open", "Scheduled"]]},
		fields=["*"],
		order_by="appointment_date",
>>>>>>> 6e4545b (refactor: read single records and portal lists with ORM calls instead of raw SQL)
	)


def get_patient():
	return frappe.get_value("Patient", {"email": frappe.session.user}, "name")


def has_website_permission(doc, ptype, user, verbose=False):
	if doc.patient == get_patient():
		return True
	else:
		return False
