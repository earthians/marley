import frappe


def execute():
	enabled = 1

	if frappe.db.table_exists("Portal Menu Item"):
		portal_menu_item = frappe.qb.DocType("Portal Menu Item")
		existing = (
			frappe.qb.from_(portal_menu_item)
			.select(portal_menu_item.enabled)
			.where(portal_menu_item.route == "/patient-portal")
			.run(pluck=True)
		)
		if existing:
			enabled = existing[0]

	frappe.db.set_single_value("Healthcare Settings", "enable_patient_portal", enabled)
