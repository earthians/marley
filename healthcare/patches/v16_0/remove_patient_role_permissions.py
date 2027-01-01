import frappe
from frappe.permissions import rights as all_rights

NO_RIGHTS = dict.fromkeys(all_rights, 0)
GRANTED_RIGHTS = {
	"Sales Invoice": NO_RIGHTS | {"print": 1},
	"Customer": NO_RIGHTS | {"read": 1},
	"Observation": NO_RIGHTS | {"read": 1},
	"Diagnostic Report": NO_RIGHTS | {"print": 1},
}


def execute():
	"""Remove the rows an earlier v16 patch added: they opened every patient's records to the role.

	A row with any other right was made or changed by the site, so it stays.
	"""
	for doctype, rights in GRANTED_RIGHTS.items():
		rule = {"parent": doctype, "role": "Patient", "permlevel": 0, "if_owner": 0} | rights
		for name in frappe.get_all("Custom DocPerm", filters=rule, pluck="name"):
			frappe.delete_doc("Custom DocPerm", name)
		# Deleting a row caches its old permissions again.
		frappe.clear_cache(doctype=doctype)
