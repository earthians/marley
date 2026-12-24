import frappe
from frappe.tests.classes.context_managers import freeze_time
from frappe.utils import getdate

from erpnext.tests.utils import ERPNextTestSuite


def healthcare_owns_abdm_settings():
	"""The marley_abdm app replaces this legacy doctype with a Single of the same name."""
	return frappe.get_meta("ABDM Settings").module == "Healthcare"


class BootStrapTestData:
	def __init__(self):
		self.make_master_data()

	def make_master_data(self):
		self.make_company()
		self.make_service_items()
		self.make_stock_items()
		self.make_consumables()
		self.make_diagnoses()
		self.make_medical_departments()
		self.make_users()
		self.make_module_profiles()
		self.make_triage_levels()
		self.make_patients()
		self.make_practitioners()
		self.make_rostered_employee()
		self.make_service_unit_types()
		self.make_service_units()
		self.make_appointment_types()
		self.make_clinical_procedure_templates()
		self.make_lab_test_samples()
		self.make_lab_test_templates()
		self.make_observation_templates()
		self.make_care_activity()
		self.make_nursing_checklist_templates()
		self.make_exercise_types()
		self.make_therapy_types()
		self.make_therapy_plan_templates()
		self.make_therapy_package_prices()
		self.make_assessment_templates()
		self.make_medication_classes()
		self.make_medications()
		self.make_treatment_plan_templates()
		self.make_insurance_payors()
		self.make_custom_doctypes()
		self.make_clinical_masters()
		self.make_patient_allergies()
		self.make_clinical_questionnaires()
		self.make_abdm_settings()

	def make_abdm_settings(self):
		"""ABDM Settings are read for the user's default company, which a test site does not have."""
		if not healthcare_owns_abdm_settings():
			return
		frappe.defaults.set_user_default("company", "_Test Company", "abdm_user@marleyhealth.io")
		records = [
			{
				"doctype": "ABDM Settings",
				"name": "_Test Gateway-_Test Company",
				"gateway_name": "_Test Gateway",
				"company": "_Test Company",
				"default": 1,
				"auth_base_url": "https://dev.abdm.gov.in/gateway/",
				"health_id_base_url": "https://healthidsbx.abdm.gov.in/api/",
			}
		]
		self.make_records(["name"], records)

	def make_answer_codes(self):
		systems = [
			{"doctype": "Code System", "code_system": system, "uri": f"urn:test:{index}"}
			for index, system in enumerate(("_Test Answer Codes", "_Test Other Codes"))
		]
		self.make_records(["code_system"], systems)
		codes = [
			("_Test Answer Codes", "T", "Thin build"),
			("_Test Answer Codes", "M", "Medium build"),
			("_Test Other Codes", "X", "Other"),
		]
		records = [
			{"doctype": "Code Value", "code_system": system, "code_value": code, "display": display}
			for system, code, display in codes
		]
		self.make_records(["code_system", "code_value"], records)

	def make_clinical_questionnaires(self):
		self.make_answer_codes()
		options = [
			{
				"link_id": "frame",
				"display": "Thin",
				"code": "T-_Test Answer Codes",
				"score_group": "_Test Air",
				"score": 2,
			},
			{
				"link_id": "frame",
				"display": "Medium",
				"code": "M-_Test Answer Codes",
				"score_group": "_Test Fire",
				"score": 2,
			},
			{"link_id": "sleep", "display": "Light", "score_group": "_Test Air", "score": 1},
			{"link_id": "sleep", "display": "Sound", "score_group": "_Test Earth", "score": 1},
			{"link_id": "smoker", "display": "Yes"},
			{"link_id": "smoker", "display": "No"},
		]
		items = [
			{"link_id": "frame", "text": "Body frame", "group_label": "Body"},
			{"link_id": "sleep", "text": "Sleep", "group_label": "Body"},
			{"link_id": "smoker", "text": "Smokes", "required": 1},
		]
		groups = [{"score_group": group} for group in ("_Test Air", "_Test Fire", "_Test Earth")]
		clinical_questionnaire = {
			"doctype": "Clinical Questionnaire",
			"answer_code_system": "_Test Answer Codes",
			"items": items,
			"answer_options": options,
			"scores": groups,
		}
		records = [
			{
				**clinical_questionnaire,
				"title": "_Test Clinical Questionnaire",
				"status": "Active",
				"applies_to": [{"document_type": "Patient"}],
			},
			{**clinical_questionnaire, "title": "_Test Draft Clinical Questionnaire", "status": "Draft"},
		]
		self.make_records(["title"], records)
		self.make_scored_clinical_questionnaire(clinical_questionnaire)

	def make_scored_clinical_questionnaire(self, clinical_questionnaire):
		"""Score Observations need a company, read from the user's default."""
		for user in ("gp@marleyhealth.io", "nurse@marleyhealth.io"):
			frappe.defaults.set_user_default("company", "_Test Company", user)
		band = {
			"permitted_data_type": "Numeric",
			"applies_to": "All",
			"age": "All",
			"show_indicator_on_report": 1,
		}
		template = {
			"doctype": "Observation Template",
			"observation": "_Test Air Score",
			"abbr": "_TAS",
			"observation_category": "Survey",
			"permitted_data_type": "Numeric",
			"observation_reference_range": [
				{**band, "reference_from": "0", "reference_to": "1", "short_interpretation": "Low"},
				{**band, "reference_from": "2", "reference_to": "3", "short_interpretation": "High"},
			],
		}
		text_template = {
			"doctype": "Observation Template",
			"observation": "_Test Text Score",
			"abbr": "_TTS",
			"observation_category": "Survey",
			"permitted_data_type": "Text",
		}
		self.make_records(["observation"], [template, text_template])
		options = [
			{**option, "alert": option["display"] == "Medium"}
			for option in clinical_questionnaire["answer_options"]
		]
		scored = {
			**clinical_questionnaire,
			"title": "_Test Scored Clinical Questionnaire",
			"status": "Active",
			"answer_options": options,
			"applies_to": [{"document_type": "Patient"}],
			"scores": [
				{"score_group": "_Test Air", "observation_template": "_Test Air Score"},
				{"score_group": "_Test Fire"},
				{"score_group": "_Test Earth"},
			],
		}
		self.make_records(["title"], [scored])
		practitioner = {
			"doctype": "Healthcare Practitioner",
			"name": "_Test Clinical Questionnaire Practitioner",
			"first_name": "_Test",
			"last_name": "Clinical Questionnaire Practitioner",
			"gender": "Female",
			"department": "_Test Medical Department",
			"user_id": "scale.practitioner@marleyhealth.io",
		}
		self.make_records(["name"], [practitioner])

	def make_clinical_masters(self):
		from healthcare.setup import create_clinical_note_types, create_intake_output_types

		create_clinical_note_types()
		create_intake_output_types()
		vital = {
			"doctype": "Observation Template",
			"observation": "_Test Pulse",
			"abbr": "TPR",
			"observation_category": "Vital Signs",
			"permitted_data_type": "Quantity",
		}
		self.make_records(["observation"], [vital])
		classes = ["_Test Warfarins", "_Test Salicylates"]
		self.make_records(
			["medication_class"],
			[{"doctype": "Medication Class", "medication_class": name} for name in classes],
		)
		allergies = [
			{"allergy_name": "_Test Analgesic Allergy", "category": "Medication", "substance": "Analgesics"},
			{"allergy_name": "_Test Peanut Allergy", "category": "Food"},
		]
		self.make_records(
			["allergy_name"],
			[
				{"doctype": "Allergy", "substance_type": "Medication Class", **allergy}
				for allergy in allergies
			],
		)
		medications = [
			("_Test Amoxicillin", "Amoxicillin", 1),
			("_Test Warfarin", "Warfarin", 1),
			("_Test Ibuprofen", "Ibuprofen", 1),
			("_Test Clavulanate", "Clavulanic Acid", 0),
		]
		records = [
			{
				"doctype": "Medication",
				"name": f"Tablet {generic_name} 100Milligram",
				"generic_name": generic_name,
				"medication_class": medication_class,
				"strength": 100,
				"strength_uom": "Milligram",
				"dosage_form": "Tablet",
				"is_orderable": is_orderable,
			}
			for generic_name, medication_class, is_orderable in medications
		]
		self.make_records(["name"], records)

	def make_custom_doctypes(self):
		"""A DocType or a custom field is a schema change, which MariaDB commits at once, so no test may create one."""
		from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

		create_custom_fields(
			{
				"Patient": [
					{"fieldname": "test_custom_field", "label": "Test Calculation", "fieldtype": "Int"}
				]
			},
			update=True,
		)
		records = [
			{
				"doctype": "DocType",
				"name": "Test Patient Feedback",
				"module": "Healthcare",
				"custom": 1,
				"is_submittable": 1,
				"fields": [
					{"label": "Date", "fieldname": "date", "fieldtype": "Date"},
					{"label": "Patient", "fieldname": "patient", "fieldtype": "Link", "options": "Patient"},
					{"label": "Rating", "fieldname": "rating", "fieldtype": "Rating"},
					{"label": "Feedback", "fieldname": "feedback", "fieldtype": "Small Text"},
				],
				"permissions": [{"role": "System Manager", "read": 1}],
			}
		]
		self.make_records(["name"], records)

	def make_insurance_payors(self):
		records = [
			{
				"doctype": "Insurance Payor",
				"insurance_payor_name": "_Test Insurance Payor",
				"abbr": "HIC",
				"default_currency": "INR",
				"country": "India",
				"claims_receivable_accounts": [{"company": "_Test Company", "account": "Debtors - _TC"}],
				"rejected_claims_expense_accounts": [
					{"company": "_Test Company", "account": "Debtors - _TC"},
				],
			},
		]
		self.make_records(["insurance_payor_name"], records)

	def make_treatment_plan_templates(self):
		records = [
			{
				"doctype": "Treatment Plan Template",
				"template_name": "COVID19",
				"medical_department": "_Test Medical Department",
				"disabled": 0,
				"is_inpatient": 1,
				"treatment_counselling_required_for_ip": 1,
				"items": [
					{"type": "Observation Template", "template": "_Test COVID RT PCR", "qty": 1},
				],
			},
		]
		self.make_records(["template_name"], records)

	def make_medications(self):
		records = [
			{
				"doctype": "Medication",
				"generic_name": "Paracetamol",
				"medication_class": "Analgesics",
				"strength": 300,
				"strength_uom": "Milligram",
				"dosage_form": "Tablet",
				"linked_items": [
					{
						"item_code": "Paracetamol",
						"item_group": "Drug",
						"is_billable": 1,
						"rate": 25,
					},
				],
			},
		]
		self.make_records(["generic_name"], records)

	def make_dosage_forms(self):
		records = [
			{
				"dosage_form": "Tablet",
			},
			{
				"dosage_form": "Ointment",
			},
		]
		self.make_records(["dosage_form"], records)

	def make_medication_classes(self):
		records = [
			{
				"doctype": "Medication Class",
				"medication_class": "Analgesics",
			},
			{
				"doctype": "Medication Class",
				"medication_class": "Antibiotics",
			},
		]
		self.make_records(["medication_class"], records)

	def make_therapy_plan_templates(self):
		records = [
			{
				"doctype": "Therapy Plan Template",
				"plan_name": "Complete Rehab",
				"item_code": "Complete Rehab",
				"item_name": "Complete Rehab",
				"is_billable": 1,
				"rate": 5000,
				"item_group": "Services",
				"therapy_types": [
					{
						"therapy_type": "Basic Rehab",
						"no_of_sessions": 2,
						"rate": 5000,
						"amount": 2 * 5000,
					},
				],
			},
		]
		self.make_records(["plan_name"], records)

	def make_therapy_package_prices(self):
		price_lists = [
			{
				"doctype": "Price List",
				"price_list_name": "_Test Therapy Package Prices",
				"currency": "INR",
				"selling": 1,
			},
			{
				"doctype": "Price List",
				"price_list_name": "_Test Therapy Package Prices 2",
				"currency": "INR",
				"selling": 1,
			},
		]
		self.make_records(["price_list_name"], price_lists)
		item_prices = [
			{
				"doctype": "Item Price",
				"item_code": "Complete Rehab",
				"price_list": "_Test Therapy Package Prices",
				"price_list_rate": 7500,
			},
			{
				"doctype": "Item Price",
				"item_code": "Complete Rehab",
				"price_list": "_Test Therapy Package Prices 2",
				"price_list_rate": 8500,
			},
		]
		self.make_records(["item_code", "price_list"], item_prices)
		pricing_rules = [
			{
				"doctype": "Pricing Rule",
				"name": "_Test Therapy Package Discount",
				"title": "_Test Therapy Package Discount",
				"apply_on": "Item Code",
				"items": [{"item_code": "Complete Rehab"}],
				"selling": 1,
				"for_price_list": "_Test Therapy Package Prices 2",
				"rate_or_discount": "Discount Percentage",
				"discount_percentage": 10,
			},
		]
		self.make_records(["title"], pricing_rules)

	def make_assessment_templates(self):
		parameter = {"doctype": "Patient Assessment Parameter", "assessment_parameter": "_Test Mobility"}
		self.make_records(["assessment_parameter"], [parameter])
		template = {
			"doctype": "Patient Assessment Template",
			"assessment_name": "_Test Assessment Template",
			"scale_min": 0,
			"scale_max": 5,
			"parameters": [{"assessment_parameter": "_Test Mobility"}],
		}
		self.make_records(["assessment_name"], [template])

	def make_therapy_types(self):
		records = [
			{
				"doctype": "Therapy Type",
				"therapy_type": "Basic Rehab",
				"default_duration": 30,
				"is_billable": 1,
				"rate": 5000,
				"item_code": "Basic Rehab",
				"item_name": "Basic Rehab",
				"item_group": "Services",
				"exercises": [
					{
						"exercise_type": "Sit to Stand",
						"counts_target": 10,
						"assistance_level": "Passive",
					},
				],
			},
		]
		self.make_records(["therapy_type"], records)

	def make_exercise_types(self):
		self.make_records(["body_part"], [{"doctype": "Body Part", "body_part": "_Test Knee"}])
		records = [
			{
				"doctype": "Exercise Type",
				"exercise_name": "Sit to Stand",
				"steps_table": [
					{
						"title": "Step 1",
						"description": "Squat and Rise",
					},
				],
			},
			{
				"doctype": "Exercise Type",
				"exercise_name": "_Test Knee Bend",
				"body_parts": [{"body_part": "_Test Knee"}],
			},
		]
		self.make_records(["exercise_name"], records)

	def make_nursing_checklist_templates(self):
		records = [
			{
				"doctype": "Nursing Checklist Template",
				"name": "Discharge checklist",
				"title": "Discharge checklist",
				"tasks": [
					{
						"doctype": "Nursing Checklist Template Task",
						"activity": "BP Check",
						"mandatory": 1,
						"task_duration": 60,
						"parent": "Discharge checklist",
						"parentfield": "tasks",
						"parenttype": "Nursing Checklist Template",
					},
				],
			},
		]
		self.make_records(["name"], records)

	def make_care_activity(self):
		records = [
			{
				"doctype": "Healthcare Activity",
				"name": "BP Check",
				"activity": "BP Check",
				"description": "BP Check",
				"activity_duration": 60,
				"role": "Nursing User",
				"task_doctype": "Vital Signs",
			},
		]
		self.make_records(["name"], records)

	def make_observation_templates(self):
		records = [
			{
				"doctype": "Observation Template",
				"observation": "_Test Observation with Sample",
				"abbr": "OWS",
				"item_code": "_Test Observation with Sample",
				"observation_category": "Laboratory",
				"permitted_data_type": "Quantity",
				"permitted_unit": "mg / dl",
				"item_group": "Services",
				"sample_collection_required": 1,
				"is_billable": 1,
				"rate": 300,
			},
			{
				"doctype": "Observation Template",
				"observation": "_Test Observation without Sample",
				"abbr": "OWOS",
				"item_code": "_Test Observation without Sample",
				"observation_category": "Laboratory",
				"permitted_data_type": "Quantity",
				"permitted_unit": "mg / dl",
				"item_group": "Services",
				"sample_collection_required": 0,
				"is_billable": 1,
				"rate": 300,
			},
			{
				"doctype": "Observation Template",
				"observation": "_Test Observation Shared Item",
				"abbr": "OSI",
				"item_code": "_Test Observation Shared Item",
				"observation_category": "Laboratory",
				"permitted_data_type": "Quantity",
				"permitted_unit": "mg / dl",
				"item_group": "Services",
				"sample_collection_required": 0,
				"is_billable": 1,
				"rate": 300,
			},
			{
				# Shares the item of the template above.
				"doctype": "Observation Template",
				"observation": "_Test Observation Shared Item Retest",
				"abbr": "OSIR",
				"link_existing_item": 1,
				"item": "_Test Observation Shared Item",
				"observation_category": "Laboratory",
				"permitted_data_type": "Quantity",
				"permitted_unit": "mg / dl",
				"sample_collection_required": 0,
				"is_billable": 1,
				"rate": 300,
			},
			{
				"doctype": "Observation Template",
				"observation": "_Test Observation Grouped with Sample",
				"abbr": "OG",
				"item_code": "_Test Observation Grouped with Sample",
				"has_component": 1,
				"observation_category": "Laboratory",
				"permitted_data_type": "Quantity",
				"permitted_unit": "mg / dl",
				"item_group": "Services",
				"sample_collection_required": 1,
				"is_billable": 1,
				"rate": 300,
				"observation_component": [  # FIXME: observation_components
					{
						"observation_template": "_Test Observation with Sample",
						"abbr": "OWOS",
					},
				],
			},
			{
				"doctype": "Observation Template",
				"observation": "_Test Observation Grouped without Sample",
				"abbr": "OG",
				"item_code": "_Test Observation Grouped without Sample",
				"has_component": 1,
				"observation_category": "Laboratory",
				"permitted_data_type": "Quantity",
				"permitted_unit": "mg / dl",
				"item_group": "Services",
				"sample_collection_required": 0,
				"is_billable": 1,
				"rate": 300,
				"observation_component": [  # FIXME: observation_components
					{
						"observation_template": "_Test Observation without Sample",
						"abbr": "OWOS",
					},
				],
			},
			{
				"doctype": "Observation Template",
				"observation": "_Test Observation Operand 2",
				"abbr": "OWOS2",
				"item_code": "_Test Observation Operand 2",
				"observation_category": "Laboratory",
				"permitted_data_type": "Quantity",
				"permitted_unit": "mg / dl",
				"item_group": "Services",
				"sample_collection_required": 0,
				"is_billable": 1,
				"rate": 300,
			},
			{
				"doctype": "Observation Template",
				"observation": "_Test Observation Formula Result 1",
				"abbr": "TFR1",
				"item_code": "_Test Observation Formula Result 1",
				"observation_category": "Laboratory",
				"permitted_data_type": "Quantity",
				"permitted_unit": "mg / dl",
				"item_group": "Services",
				"sample_collection_required": 0,
				"is_billable": 1,
				"rate": 300,
			},
			{
				"doctype": "Observation Template",
				"observation": "_Test Observation Formula Result 2",
				"abbr": "TFR2",
				"item_code": "_Test Observation Formula Result 2",
				"observation_category": "Laboratory",
				"permitted_data_type": "Quantity",
				"permitted_unit": "mg / dl",
				"item_group": "Services",
				"sample_collection_required": 0,
				"is_billable": 1,
				"rate": 300,
			},
			{
				# One part waits for a sample, the other doesn't.
				"doctype": "Observation Template",
				"observation": "_Test Observation Grouped Mixed",
				"abbr": "OGM",
				"item_code": "_Test Observation Grouped Mixed",
				"has_component": 1,
				"observation_category": "Laboratory",
				"permitted_data_type": "Quantity",
				"permitted_unit": "mg / dl",
				"item_group": "Services",
				"sample_collection_required": 1,
				"is_billable": 1,
				"rate": 300,
				"observation_component": [
					{"observation_template": "_Test Observation with Sample", "abbr": "OWS"},
					{"observation_template": "_Test Observation without Sample", "abbr": "OWOS"},
				],
			},
			{
				"doctype": "Observation Template",
				"observation": "_Test COVID RT PCR",
				"abbr": "RTPCR",
				"item_code": "_Test COVID RT PCR",
				"observation_category": "Laboratory",
				"permitted_data_type": "Quantity",
				"permitted_unit": "mg / dl",
				"item_group": "Services",
				"sample_collection_required": 0,
				"is_billable": 1,
				"rate": 300,
			},
		]
		self.make_records(["observation"], records)

	def make_lab_test_templates(self):
		records = [
			{
				"doctype": "Lab Test Template",
				"lab_test_name": "_Test Lab Test - with Sample",
				"lab_test_template_type": "Descriptive",
				"lab_test_description": "Fasting Blood Sugar",
				"lab_test_code": "_Test Lab Test - with Sample",
				"lab_test_group": "Services",
				"department": "_Test Medical Department",
				"is_billable": 1,
				"lab_test_rate": 2000,
				"sample": "_Test Sample - Blood Sample",
				"sample_qty": "5.0",
				"descriptive_test_templates": [
					{"particulars": "FBS", "allow_blank": 1},
					{"particulars": "Insulin", "allow_blank": 0},
					{"particulars": "IR", "allow_blank": 1},
				],
			},
			{
				"doctype": "Lab Test Template",
				"lab_test_name": "_Test Lab Test - without Sample",
				"lab_test_template_type": "Descriptive",
				"lab_test_description": "Insulin Resistance",
				"lab_test_code": "_Test Lab Test - without Sample",
				"lab_test_group": "Services",
				"department": "_Test Medical Department",
				"is_billable": 1,
				"lab_test_rate": 2000,
				"descriptive_test_templates": [
					{"particulars": "FBS", "allow_blank": 1},
					{"particulars": "Insulin", "allow_blank": 0},
					{"particulars": "IR", "allow_blank": 1},
				],
			},
			{
				"doctype": "Lab Test Template",
				"lab_test_name": "_Test Lab Test - Sensitivity",
				"lab_test_template_type": "Descriptive",
				"lab_test_description": "Insulin Resistance",
				"lab_test_code": "_Test Lab Test - Sensitivity",
				"lab_test_group": "Services",
				"department": "_Test Medical Department",
				"is_billable": 1,
				"lab_test_rate": 2000,
				"sensitivity": 1,
				"descriptive_test_templates": [
					{"particulars": "FBS", "allow_blank": 1},
					{"particulars": "Insulin", "allow_blank": 0},
					{"particulars": "IR", "allow_blank": 1},
				],
			},
		]
		self.make_records(["lab_test_name", "lab_test_code"], records)

	def make_lab_test_samples(self):
		records = [
			{
				"doctype": "Lab Test Sample",
				"sample": "_Test Sample - Blood Sample",
				"sample_uom": "U/ml",
			},
			{
				"doctype": "Lab Test Sample",
				"sample": "_Test Sample - Urine",
				"sample_uom": "U/ml",
			},
		]
		self.make_records(["sample"], records)

	def make_clinical_procedure_templates(self):
		records = [
			{
				"doctype": "Clinical Procedure Template",
				"template": "_Test Procedure - Knee Surgery and Rehab",
				"item_code": "_Test Procedure - Knee Surgery and Rehab",
				"item_group": "Services",
				"description": "Knee Surgery and Rehab",
				"is_billable": 1,
				"rate": 50000,
			},
			{
				"doctype": "Clinical Procedure Template",
				"template": "_Test Procedure - Wound Inspection and Cleaning",
				"item_code": "_Test Procedure - Wound Inspection and Cleaning",
				"item_group": "Services",
				"description": "Wound Inspection and Cleaning",
				"is_billable": 1,
				"rate": 1000,
			},
			{
				"doctype": "Clinical Procedure Template",
				"template": "_Test Procedure - Safety Check",
				"item_code": "_Test Procedure - Safety Check",
				"item_group": "Services",
				"description": "Safety Check",
				"is_billable": 1,
				"rate": 1000,
				"safety_questions": [
					{"section": "Procedure", "question": "Fasting since", "answer_type": "Text"},
				],
			},
		]
		self.make_records(["template", "item_code"], records)

	def make_appointment_types(self):
		records = [
			{
				"doctype": "Appointment Type",
				"appointment_type": "_Test Appointment Type",
				"allow_booking_for": "Practitioner",
				"medical_department": "_Test Medical Department",
				"default_duration": 20,
			},
			{
				"doctype": "Appointment Type",
				"appointment_type": "_Test Colored Appointment Type",
				"allow_booking_for": "Practitioner",
				"medical_department": "_Test Medical Department",
				"default_duration": 20,
				"color": "#ff0000",
			},
			{
				"doctype": "Appointment Type",
				"appointment_type": "_Test Appointment Type for Department",
				"allow_booking_for": "Department",
				"medical_department": "_Test Medical Department",
				"default_duration": 20,
			},
			{
				"doctype": "Appointment Type",
				"appointment_type": "_Test Appointment Type with Items",
				"allow_booking_for": "Practitioner",
				"medical_department": "_Test Medical Department",
				"default_duration": 20,
				"items": [
					{
						"dt": "Medical Department",
						"dn": "_Test Medical Department",
						"op_consulting_charge_item": "HLC-SI-001",
						"op_consulting_charge": 200,
						"inpatient_visit_charge_item": "HLC-SI-002",
						"ip_consulting_charge": 200,
					},
				],
			},
			{
				"doctype": "Appointment Type",
				"appointment_type": "_Test Appointment Type with Free Items",
				"allow_booking_for": "Practitioner",
				"medical_department": "_Test Medical Department",
				"default_duration": 20,
				"items": [
					{
						"dt": "Medical Department",
						"dn": "_Test Medical Department",
						"op_consulting_charge_item": "HLC-SI-001",
						"op_consulting_charge": 0,
					},
				],
			},
			{
				"doctype": "Appointment Type",
				"appointment_type": "_Test Appointment Type with Items for Department",
				"allow_booking_for": "Department",
				"default_duration": 20,
				"items": [
					{
						"dt": "Medical Department",
						"dn": "_Test Medical Department",
						"op_consulting_charge_item": "HLC-SI-001",
						"op_consulting_charge": 1000,
						"inpatient_visit_charge_item": "HLC-SI-002",
						"ip_consulting_charge": 1000,
					},
				],
			},
			{
				"doctype": "Appointment Type",
				"appointment_type": "_Test Appointment Type with Items for Service Unit",
				"allow_booking_for": "Service Unit",
				"default_duration": 20,
				"items": [
					{
						"dt": "Healthcare Service Unit",
						"dn": "_Test HSU - Appointments - _TC",
						"op_consulting_charge_item": "HLC-SI-001",
						"op_consulting_charge": 1000,
						"inpatient_visit_charge_item": "HLC-SI-002",
						"ip_consulting_charge": 1000,
					},
				],
			},
		]
		self.make_records(["appointment_type"], records)

	def make_service_units(self):
		records = [
			{
				"doctype": "Healthcare Service Unit",
				"healthcare_service_unit_name": "_Test HSU - Appointments",
				"service_unit_type": "_Test Service Unit Type - Appointments",
				"company": "_Test Company",
				"allow_appointments": 1,
				"overlap_appointments": 0,
			},
			{
				"doctype": "Healthcare Service Unit",
				"healthcare_service_unit_name": "_Test HSU - Overlapping Appointments",
				"service_unit_type": "_Test Service Unit Type - Overlapping Appointments",
				"company": "_Test Company",
				"allow_appointments": 1,
				"overlap_appointments": 1,
				"service_unit_capacity": 10,
			},
			{
				"doctype": "Healthcare Service Unit",
				"healthcare_service_unit_name": "_Test HSU - Occupancy",
				"service_unit_type": "_Test Service Unit Type - Occupancy",
				"company": "_Test Company",
				"inpatient_occupancy": 1,
				"occupancy_status": "Vacant",
			},
			{
				"doctype": "Healthcare Service Unit",
				"healthcare_service_unit_name": "_Test HSU - OT",
				"service_unit_type": "_Test Service Unit Type - Non-billable Occupancy",
				"company": "_Test Company",
				"inpatient_occupancy": 1,
				"occupancy_status": "Vacant",
			},
		]
		self.make_records(["healthcare_service_unit_name"], records)

	def make_service_unit_types(self):
		records = [
			{
				"doctype": "Healthcare Service Unit Type",
				"service_unit_type": "_Test Service Unit Type - Appointments",
				"allow_appointments": 1,
				"overlap_appointments": 0,
			},
			{
				"doctype": "Healthcare Service Unit Type",
				"service_unit_type": "_Test Service Unit Type - Overlapping Appointments",
				"allow_appointments": 1,
				"overlap_appointments": 1,
			},
			{
				"doctype": "Healthcare Service Unit Type",
				"service_unit_type": "_Test Service Unit Type - Non-billable Occupancy",
				"inpatient_occupancy": 1,
				"is_billable": 0,
				"item_code": "_Test Service Unit Type - Occupancy",
				"item_group": "Services",
				"uom": "Day",
				"no_of_hours": 24,
				"unit_type.rate": 0,
			},
			{
				"doctype": "Healthcare Service Unit Type",
				"service_unit_type": "_Test Service Unit Type - Occupancy",
				"inpatient_occupancy": 1,
				"is_billable": 1,
				"item_code": "_Test Service Unit Type - Occupancy",
				"item_group": "Services",
				"uom": "Day",
				"no_of_hours": 24,
				"unit_type.rate": 4000,
			},
			{
				"doctype": "Healthcare Service Unit Type",
				"service_unit_type": "_Test Inpatient Rooms",
				"inpatient_occupancy": 1,
				"is_billable": 1,
				"item_code": "_Test Inpatient Rooms",
				"item_group": "Services",
				"uom": "Hour",
				"no_of_hours": 1,
				"unit_type.rate": 4000,
			},
		]
		self.make_records(["service_unit_type"], records)

	def make_users(self):
		records = [
			{
				"doctype": "User",
				"email": "test_user@marleyhealth.io",
				"first_name": "test_user",
				"password": "password",
			},
			{
				"doctype": "User",
				"email": "test_user_0@marleyhealth.io",
				"first_name": "test_user_0",
				"password": "password",
			},
			{
				"doctype": "User",
				"email": "web_form_patient@marleyhealth.io",
				"first_name": "web_form_patient",
				"password": "password",
			},
			{
				"doctype": "User",
				"email": "gp@marleyhealth.io",
				"first_name": "gp",
				"password": "password",
				"roles": [{"doctype": "Has Role", "role": "Physician"}],
			},
			{
				"doctype": "User",
				"email": "abdm_user@marleyhealth.io",
				"first_name": "abdm_user",
				"password": "password",
				"roles": [{"doctype": "Has Role", "role": "Physician"}],
			},
			{
				"doctype": "User",
				"email": "nurse@marleyhealth.io",
				"first_name": "nurse",
				"password": "password",
				"roles": [{"doctype": "Has Role", "role": "Nursing User"}],
			},
			{
				"doctype": "User",
				"email": "incoming.nurse@example.com",
				"first_name": "Incoming Nurse",
				"password": "password",
				"roles": [{"doctype": "Has Role", "role": "Nursing User"}],
			},
			{
				"doctype": "User",
				"email": "lab_permissions@marleyhealth.io",
				"first_name": "Laboratory User",
				"password": "password",
				"roles": [{"doctype": "Has Role", "role": "Laboratory User"}],
			},
			{
				"doctype": "User",
				"email": "billing@marleyhealth.io",
				"first_name": "Billing",
				"password": "password",
				"roles": [  # may invoice and list Medication Requests, but has no role on Patient
					{"doctype": "Has Role", "role": "Accounts User"},
					{"doctype": "Has Role", "role": "Healthcare Administrator"},
				],
			},
			{
				"doctype": "User",
				"email": "lab_approver@marleyhealth.io",
				"first_name": "approver",
				"password": "password",
				"roles": [{"doctype": "Has Role", "role": "LabTest Approver"}],
			},
			{
				"doctype": "User",
				"email": "portal_patient@marleyhealth.io",
				"first_name": "Patient",
				"password": "password",
				"roles": [{"doctype": "Has Role", "role": "Patient"}],
			},
			{
				"doctype": "User",
				"email": "scale.practitioner@marleyhealth.io",
				"first_name": "Clinical Questionnaire Practitioner",
				"password": "password",
			},
			{
				"doctype": "User",
				"email": "healthcare.admin@marleyhealth.io",
				"first_name": "Healthcare Administrator",
				"password": "password",
				"roles": [{"doctype": "Has Role", "role": "Healthcare Administrator"}],
			},
		]
		self.make_records(["email"], records)
		for record in records:  # a reused site may hold the account without its role
			roles = {row["role"] for row in record.get("roles", [])}
			if missing := roles - set(frappe.get_roles(record["email"])):
				frappe.get_doc("User", record["email"]).add_roles(*missing)
		frappe.defaults.set_user_default("company", "_Test Company", "nurse@marleyhealth.io")
		self.make_portal_users()

	def make_portal_users(self):
		records = [
			{
				"doctype": "User",
				"name": "portal-patient-user",
				"email": "portal_id_patient@marleyhealth.io",
				"first_name": "portal_patient",
				"user_type": "Website User",
				"send_welcome_email": 0,
			},
			{
				"doctype": "User",
				"name": "portal-other-user",
				"email": "portal_id_other@marleyhealth.io",
				"first_name": "portal_other",
				"user_type": "Website User",
				"send_welcome_email": 0,
			},
		]
		for record in records:
			if frappe.db.exists("User", record["name"]):
				continue
			user = frappe.get_doc(record)
			user.flags.random_id = True
			user.insert(set_name=record["name"], ignore_permissions=True)

	def make_module_profiles(self):
		records = [
			{
				"doctype": "Module Profile",
				"module_profile_name": "_Test Healthcare Blocked",
				"block_modules": [{"module": "Healthcare"}],
			},
		]
		self.make_records(["module_profile_name"], records)

	def make_triage_levels(self):
		records = [
			{
				"doctype": "Triage Level",
				"triage_level": "_Test Triage Amber",
				"color": "#f59e0b",
				"priority": 90,
			},
			{
				"doctype": "Triage Level",
				"triage_level": "_Test Triage Blue",
				"color": "#2563eb",
				"priority": 90,
			},
		]
		self.make_records(["triage_level"], records)

	def make_patient_allergies(self):
		records = [
			{
				"doctype": "Patient Allergy",
				"patient": "_Test Allergic Patient",
				"allergy": "_Test Peanut Allergy",
				"severity": "Severe",
				"status": "Active",
			},
			{
				"doctype": "Patient Allergy",
				"patient": "_Test Allergic Patient",
				"allergy": "_Test Analgesic Allergy",
				"severity": "Minor",
				"status": "Inactive",
			},
		]
		self.make_records(["patient", "allergy"], records)

	def make_patients(self):
		records = [
			{
				"doctype": "Patient",
				"name": "_Test Patient",
				"first_name": "_Test Patient",
				"sex": "Female",
				"customer_group": "Individual",
			},
			{
				"doctype": "Patient",
				"name": "_Test Patient 0",
				"first_name": "_Test Patient 0",
				"sex": "Male",
				"customer_group": "Individual",
			},
			{
				"doctype": "Patient",
				"name": "_Test Patient 1",
				"first_name": "_Test Patient 1",
				"sex": "Male",
				"customer_group": "Individual",
			},
			{
				"doctype": "Patient",
				"name": "_Test Web Form Patient",
				"first_name": "_Test Web Form Patient",
				"sex": "Female",
				"customer_group": "Individual",
				"email": "web_form_patient@marleyhealth.io",
				"invite_user": 0,
			},
			{
				"doctype": "Patient",
				"name": "_Test IPD Patient",
				"first_name": "_Test IPD Patient",
				"sex": "Female",
				"customer_group": "Individual",
			},
			{
				"doctype": "Patient",
				"name": "_Test Patient 2",
				"first_name": "_Test Patient 2",
				"sex": "Female",
				"customer_group": "Individual",
			},
			{
				"doctype": "Patient",
				"name": "_Test Patient 3",
				"first_name": "_Test Patient 3",
				"sex": "Female",
				"customer_group": "Individual",
			},
			{
				"doctype": "Patient",
				"name": "_Test Observation Order Patient",
				"first_name": "_Test Observation Order Patient",
				"sex": "Female",
				"customer_group": "Individual",
			},
			{
				"doctype": "Patient",
				"name": "_Test Allergic Patient",
				"first_name": "_Test Allergic Patient",
				"sex": "Female",
				"customer_group": "Individual",
				"allergies": "Latex",
			},
			{
				"doctype": "Patient",
				"name": "_Test Bed Rent Patient",
				"first_name": "_Test Bed Rent Patient",
				"sex": "Female",
				"customer_group": "Individual",
			},
			{
				"doctype": "Patient",
				"name": "_Test Portal Patient",
				"first_name": "_Test Portal Patient",
				"sex": "Female",
				"customer_group": "Individual",
				"email": "portal_id_patient@marleyhealth.io",
				"user_id": "portal-patient-user",
			},
		]
		self.make_records(["name"], records)

	def make_practitioners(self):
		records = [
			{
				"doctype": "Healthcare Practitioner",
				"name": "_Test Healthcare Practitioner 0",
				"first_name": "_Test",
				"last_name": "Healthcare Practitioner 0",
				"gender": "Female",
				"department": "_Test Medical Department",
				"op_consulting_charge_item": "HLC-SI-001",
				"op_consulting_charge": 500,
				"inpatient_visit_charge_item": "HLC-SI-002",
				"inpatient_visit_charge": 500,
			},
			{
				"doctype": "Healthcare Practitioner",
				"name": "_Test Healthcare Practitioner 1",
				"first_name": "_Test",
				"last_name": "Healthcare Practitioner 1",
				"gender": "Male",
				"department": "_Test Medical Department 0",
				"op_consulting_charge_item": "HLC-SI-001",
				"op_consulting_charge": 500,
				"inpatient_visit_charge_item": "HLC-SI-002",
				"inpatient_visit_charge": 500,
			},
			{
				"doctype": "Healthcare Practitioner",
				"name": "_Test Healthcare Practitioner 2",
				"first_name": "_Test",
				"last_name": "Healthcare Practitioner 2",
				"gender": "Male",
				"department": "Cardiology",
				"op_consulting_charge_item": "HLC-SI-001",
				"op_consulting_charge": 300,
				"inpatient_visit_charge_item": "HLC-SI-002",
				"inpatient_visit_charge": 300,
			},
		]
		self.make_records(["name"], records)

	def make_rostered_employee(self):
		holidays = {
			"doctype": "Holiday List",
			"holiday_list_name": ROSTER_HOLIDAYS,
			"from_date": "2027-01-01",
			"to_date": "2027-12-31",
			"holidays": [{"holiday_date": getdate(TEST_TIME), "description": "Test holiday"}],
		}
		self.make_records(["holiday_list_name"], [holidays])
		employee = {
			"doctype": "Employee",
			"name": ROSTER_EMPLOYEE,
			"first_name": "_Test Rostered",
			"gender": "Female",
			"date_of_birth": "1990-01-01",
			"date_of_joining": "2020-01-01",
			"status": "Active",
			"company": "_Test Company",
			"user_id": "test_user_0@marleyhealth.io",
			"holiday_list": ROSTER_HOLIDAYS,
		}
		self.make_records(["name"], [employee])
		self.assign_roster_holidays()

	def assign_roster_holidays(self):
		if "hrms" not in frappe.get_installed_apps():
			return
		assignment = {"assigned_to": ROSTER_EMPLOYEE, "holiday_list": ROSTER_HOLIDAYS, "docstatus": 1}
		if frappe.db.exists("Holiday List Assignment", assignment):
			return
		frappe.get_doc(
			{
				"doctype": "Holiday List Assignment",
				"applicable_for": "Employee",
				"assigned_to": ROSTER_EMPLOYEE,
				"holiday_list": ROSTER_HOLIDAYS,
				"from_date": "2027-01-01",
			}
		).insert().submit()
		frappe.db.commit()

	def make_medical_departments(self):
		records = [
			{
				"doctype": "Medical Department",
				"department": "_Test Medical Department",
			},
			{
				"doctype": "Medical Department",
				"department": "_Test Medical Department 0",
			},
			{
				"doctype": "Medical Department",
				"department": "_Test Medical Department 1",
			},
			{
				"doctype": "Medical Department",
				"department": "Cardiology",
			},
		]
		self.make_records(["department"], records)

	def make_diagnoses(self):
		records = [
			{
				"doctype": "Diagnosis",
				"diagnosis": "Fever",
			},
			{
				"doctype": "Diagnosis",
				"diagnosis": "Heart Attack",
			},
		]
		self.make_records(["diagnosis"], records)

	def make_stock_items(self):
		records = [
			{
				"doctype": "Item",
				"item_code": "Dextromethorphan",
				"item_name": "Dextromethorphan",
				"item_group": "Products",
				"stock_uom": "Nos",
				"is_stock_item": 1,
				"valuation_rate": 50,
				"opening_stock": 20,
			},
			{
				"doctype": "Item",
				"item_code": "_Test_Stock_Item",
				"item_name": "_Test_Stock_Item",
				"item_group": "Services",
				"is_stock_item": 1,
				"stock_uom": "Nos",
				"valuation_rate": 50,
				"opening_stock": 20,
			},
		]
		self.make_records(["item_code"], records)

	def make_consumables(self):
		"""Stock the lab and ward tests draw on, in units that allow fractions where a lab measures."""
		uoms = ["_Test Millilitre", "_Test Litre", "_Test Bottle", "_Test Pair", "_Test Gram"]
		self.make_records(
			["uom_name"], [{"doctype": "UOM", "uom_name": uom, "must_be_whole_number": 0} for uom in uoms]
		)
		colors = ["_Test Lavender", "_Test Gold"]
		self.make_records(
			["name"], [{"doctype": "Color", "name": color, "color": "#7F00FF"} for color in colors]
		)
		items = [
			("_Test Consumable Reagent", "Nos"),
			("_Test Consumable Tube", "Nos"),
			("_Test Consumable Needle", "Nos"),
			("_Test Consumable Label", "Nos"),
			("_Test Consumable Bottled Reagent", "_Test Bottle"),
			("_Test Consumable Measured Reagent", "_Test Millilitre"),
			("_Test Permission Item", "Nos"),
			("_Test Linked Item", "Nos"),
		]
		records = [
			{
				"doctype": "Item",
				"item_code": code,
				"item_group": "Products",
				"stock_uom": uom,
				"is_stock_item": 1,
				"valuation_rate": 10,
			}
			for code, uom in items
		]
		records += [
			{
				"doctype": "Item",
				"item_code": "_Test Batched Drug",
				"item_name": "_Test Batched Drug",
				"item_group": "Products",
				"stock_uom": "Nos",
				"is_stock_item": 1,
				"has_batch_no": 1,
				"create_new_batch": 1,
				"batch_number_series": "_TEST-BATCH-.####",
				"valuation_rate": 10,
			},
			{
				"doctype": "Item",
				"item_code": "Syringe",
				"item_group": "_Test Item Group",
				"stock_uom": "Nos",
				"valuation_rate": 5,
			},
		]
		self.make_records(["item_code"], records)
		unit_types = ["Analyser", "Coagulometer", "Scanner", "Ultrasound", "Spectrometer"]
		self.make_records(
			["service_unit_type"],
			[
				{
					"doctype": "Healthcare Service Unit Type",
					"service_unit_type": f"_Test Consumables {kind}",
					"allow_appointments": 1,
				}
				for kind in unit_types
			],
		)

	def make_service_items(self):
		records = [
			{
				"doctype": "Item",
				"item_code": "HLC-SI-001",
				"item_name": "OP Consulting Charges",
				"item_group": "Services",
				"is_stock_item": 0,
				"stock_uom": "Nos",
			},
			{
				"doctype": "Item",
				"item_code": "HLC-SI-002",
				"item_name": "IP Consulting Charges",
				"item_group": "Services",
				"is_stock_item": 0,
				"stock_uom": "Nos",
			},
			{
				"doctype": "Item",
				"item_code": "_Test_Service_Item",
				"item_name": "_Test_Service_Item",
				"item_group": "Services",
				"is_stock_item": 0,
				"stock_uom": "Nos",
			},
			{
				"doctype": "Item",
				"item_code": "_Test Registration",
				"item_name": "_Test Registration",
				"item_group": "Services",
				"is_stock_item": 0,
				"stock_uom": "Nos",
			},
		]
		self.make_records(["item_code"], records)

	def make_company(self):
		records = [
			{
				"abbr": "_TC",
				"company_name": "_Test Company",
				"country": "India",
				"default_currency": "INR",
				"doctype": "Company",
				"chart_of_accounts": "Standard",
			},
			{
				"abbr": "_TC2",
				"company_name": "_Test Company 2",
				"country": "Germany",
				"default_currency": "EUR",
				"doctype": "Company",
				"chart_of_accounts": "Standard",
			},
		]
		self.make_records(["company_name"], records)
		# ERPNext sets it on a new company; stock and the drug search fall back to it
		frappe.db.set_value("Company", "_Test Company", "default_warehouse", "Stores - _TC")

	def make_records(self, key, records):
		doctype = records[0].get("doctype")

		def get_filters(record):
			filters = {}
			for x in key:
				filters[x] = record.get(x)
			return filters

		for x in records:
			filters = get_filters(x)
			if not frappe.db.exists(doctype, filters):
				frappe.get_doc(x).insert(set_name=x.get("name"))

		frappe.db.commit()


# Master data is always older than the test clock, so rates and prices dated "today" apply.
# Only Python's clock is frozen: MariaDB NOW() / CURDATE() and Redis expiry still run on real time,
# so compute dates in Python, never in SQL.
BOOTSTRAP_TIME = "2026-01-01 09:00:00"
TEST_TIME = "2027-06-16 10:00:00"
ROSTER_EMPLOYEE = "_Test Rostered Employee"
ROSTER_HOLIDAYS = "_Test Roster Holidays"

with freeze_time(BOOTSTRAP_TIME):
	BootStrapTestData()


class HealthcareTestSuite(ERPNextTestSuite):
	"""Runs every test on a fixed weekday morning, so dates and times never depend on the real clock."""

	def run(self, result=None):
		with freeze_time(TEST_TIME, tick=True):
			return super().run(result)

	def start_without_user_permissions(self, user):
		"""Drop the grants a reused site may hold for this user. The rollback brings them back, so the cache is cleared again after it."""
		frappe.db.delete("User Permission", {"user": user})
		frappe.clear_cache(user=user)
		self.addCleanup(frappe.clear_cache, user=user)
