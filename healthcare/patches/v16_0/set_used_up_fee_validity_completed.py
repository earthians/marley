# Copyright (c) 2026, earthians Health Informatics Pvt. Ltd. and contributors
# For license information, please see license.txt

"""A validity with all its free visits used now stays Completed after its end date. Relabel the
ones the daily job had already marked Expired."""

import frappe


def execute():
	fee_validity = frappe.qb.DocType("Fee Validity")
	(
		frappe.qb.update(fee_validity)
		.set(fee_validity.status, "Completed")
		.where(
			(fee_validity.status == "Expired")
			& (fee_validity.max_visits > 0)
			& (fee_validity.visited >= fee_validity.max_visits)
		)
	).run()
