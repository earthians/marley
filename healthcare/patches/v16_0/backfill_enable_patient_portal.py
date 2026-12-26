import frappe


def execute():
	frappe.db.set_single_value("Healthcare Settings", "enable_patient_portal", 1)
