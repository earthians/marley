import frappe


def execute():
	"""Re-encrypt ABDM Settings client secrets left in clear text by the old Data field.

	client_secret changed from a Data field to a Password field. Password values are
	stored encrypted in the __Auth table with the column masked as asterisks, but a
	value carried over from the old Data field is still clear text in the column.
	Store each such value again through the document so it is encrypted at rest. Rows
	already masked are skipped, so the patch is safe to run more than once.
	"""
	if not frappe.db.has_column("ABDM Settings", "client_secret"):
		return

	for name in frappe.get_all("ABDM Settings", pluck="name"):
		raw = frappe.db.get_value("ABDM Settings", name, "client_secret")
		if not raw or set(raw) == {"*"}:
			continue
		doc = frappe.get_doc("ABDM Settings", name)
		doc.set("client_secret", raw)
		doc.save(ignore_permissions=True)
