import frappe


def execute():
	"""Move existing ABDM client secrets into the encrypted password store.

	``ABDM Settings.client_secret`` changed from Data to Password. Values saved as
	clear text in the main column are re-stored so they are encrypted at rest.
	"""
	if not frappe.db.has_column("ABDM Settings", "client_secret"):
		return

	for name in frappe.get_all("ABDM Settings", pluck="name"):
		secret = frappe.db.get_value("ABDM Settings", name, "client_secret")
		if not secret or set(secret) == {"*"}:
			continue
		doc = frappe.get_doc("ABDM Settings", name)
		doc.set("client_secret", secret)
		doc.save(ignore_permissions=True)
