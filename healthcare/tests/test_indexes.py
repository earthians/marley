# Copyright (c) 2026, earthians Health Informatics Pvt. Ltd. and contributors
# See license.txt

import frappe

from healthcare.tests.utils import HealthcareTestSuite

SINGLE_COLUMN_INDEXES = {
	"Nursing Task": ["patient", "reference_name"],
	"Vital Signs": ["patient"],
	"Inpatient Record": ["patient", "status"],
	"Inpatient Medication Order": ["inpatient_record"],
	"Observation": ["parent_observation", "service_request", "sales_invoice"],
	"Service Request": ["order_group"],
	"Medication Request": ["order_group"],
	"Therapy Session": ["patient", "therapy_plan"],
	"Patient Encounter": ["inpatient_record"],
	"Sample Collection": ["service_request"],
	"Diagnostic Report": ["docname"],
}

COMPOSITE_INDEXES = {
	"Medication Administration": [["status", "scheduled_time"], ["patient", "scheduled_time"]],
	"Nursing Task": [["status", "requested_start_time"]],
	"Observation": [["reference_doctype", "reference_docname"], ["patient", "observation_template"]],
}


class TestIndexes(HealthcareTestSuite):
	def test_filtered_columns_are_indexed(self):
		for doctype, fieldnames in SINGLE_COLUMN_INDEXES.items():
			for fieldname in fieldnames:
				with self.subTest(doctype=doctype, fieldname=fieldname):
					self.assertTrue(frappe.db.get_column_index(f"tab{doctype}", fieldname))

	def test_composite_indexes_exist(self):
		for doctype, indexes in COMPOSITE_INDEXES.items():
			for fields in indexes:
				with self.subTest(doctype=doctype, fields=fields):
					table_name = f"tab{doctype}"
					self.assertTrue(frappe.db.has_index(table_name, default_index_name(table_name, fields)))


def default_index_name(table_name: str, fields: list[str]) -> str:
	if frappe.db.db_type == "postgres":
		from frappe.database.postgres.schema import get_qualified_index_name

		return get_qualified_index_name(table_name, fields)
	return frappe.db.get_index_name(fields)
