import frappe

OLD_NAME = "patient_history"
NEW_NAME = "patient-history"


def execute():
	page = frappe.qb.DocType("Page")
	has_role = frappe.qb.DocType("Has Role")
	if frappe.db.exists("Page", OLD_NAME):
		if frappe.db.exists("Page", NEW_NAME):
			frappe.db.delete("Has Role", {"parenttype": "Page", "parent": OLD_NAME})
			frappe.db.delete("Page", OLD_NAME)
		else:
			frappe.qb.update(page).set(page.name, NEW_NAME).set(page.page_name, NEW_NAME).where(
				page.name == OLD_NAME
			).run()
			frappe.qb.update(has_role).set(has_role.parent, NEW_NAME).where(
				(has_role.parenttype == "Page") & (has_role.parent == OLD_NAME)
			).run()

	frappe.db.set_value("Custom Role", {"page": OLD_NAME}, "page", NEW_NAME, update_modified=False)

	for doctype, type_field in (
		("Workspace Shortcut", "type"),
		("Workspace Link", "link_type"),
		("Workspace Sidebar Item", "link_type"),
	):
		if frappe.db.table_exists(doctype):
			frappe.db.set_value(
				doctype,
				{type_field: "Page", "link_to": OLD_NAME},
				"link_to",
				NEW_NAME,
				update_modified=False,
			)
