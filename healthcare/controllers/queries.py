import frappe


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def get_healthcare_service_units(
	doctype: str, txt: str, searchfield: str, start: int, page_len: int, filters: dict
):
	table = frappe.qb.DocType("Healthcare Service Unit")
	query = (
		frappe.qb.from_(table)
		.where(table.is_group == 0)
		.where(table.company == filters.get("company"))
		.where(table.name.like(f"%{txt}%"))
		.select("name")
	)

	if filters and filters.get("inpatient_record"):
		from healthcare.healthcare.doctype.inpatient_medication_entry.inpatient_medication_entry import (
			get_current_healthcare_service_unit,
		)

		service_unit = get_current_healthcare_service_unit(filters.get("inpatient_record"))

		# if the patient is admitted, then appointments should be allowed against the admission service unit,
		# inspite of it being an Inpatient Occupancy service unit
		if service_unit:
			query = query.where((table.allow_appointments == 1) | (table.name == service_unit))
		else:
			query = query.where(table.allow_appointments == 1)
	else:
		query = query.where(table.allow_appointments == 1)

	return query.run()
