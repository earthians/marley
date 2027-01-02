# Copyright (c) 2026, ESS LLP and contributors

from datetime import datetime, timedelta
from unittest.mock import Mock, patch

import frappe

from healthcare.healthcare.doctype.patient_history_settings.patient_history_settings import (
	set_subject_field,
)
from healthcare.healthcare.page.patient_history import patient_history
from healthcare.healthcare.page.patient_history.observation_results import (
	_collected_time,
	_get_normal_band,
	classify_wording,
	get_abnormal_observations,
	get_observation_results,
	get_result_category,
	parse_number,
)
from healthcare.healthcare.page.patient_history.patient_history import (
	_clean_text,
	_order_by_record_time,
	_record_datetime,
	_reference_details,
	_set_summary_fields,
	_subject_fields,
)
from healthcare.tests.utils import HealthcareTestSuite


class TestPatientHistoryText(HealthcareTestSuite):
	def test_feed_text_does_not_contain_html_markup_or_entities(self):
		cleaned = _clean_text("<div>Consult&nbsp;<b>review</b><br>follow-up &lt;i&gt;note&lt;/i&gt;</div>")

		self.assertNotIn("<", cleaned)
		self.assertNotIn("&nbsp;", cleaned)
		self.assertNotIn("&lt;", cleaned)
		self.assertEqual(cleaned, "Consult review. follow-up note")
		self.assertEqual(_clean_text("Diagnosis: eGFR < 30"), "Diagnosis: eGFR < 30")

	def test_subject_is_split_into_labelled_fields(self):
		subject = (
			"<strong>Healthcare Practitioner:</strong>HLC-PRAC-0001<br>"
			"<strong>Lab Tests:</strong><br><table><td>Observation</td><td>Comments</td>"
			"<tr><td>24 HOURS URINE V.M.A.</td><td>Check closely.</td></tr></table><br>"
			"<strong>Notes:</strong><br>"
		)

		self.assertEqual(
			_subject_fields(subject),
			[
				{"label": "Healthcare Practitioner", "value": "HLC-PRAC-0001"},
				{"label": "Lab Tests", "value": "24 HOURS URINE V.M.A. · Check closely."},
			],
		)

	def test_encounter_shows_configured_fields_with_its_summary(self):
		subject = "<strong>Diagnosis:</strong>Fever<br><strong>Review Details:</strong>Review in a week<br>"
		encounter = frappe._dict(
			reference_doctype="Patient Encounter", summary="Diagnosis: Fever", subject=subject
		)
		vitals = frappe._dict(reference_doctype="Vital Signs", summary="Pulse 72 bpm", subject=subject)
		for record in (encounter, vitals):
			_set_summary_fields(record)

		self.assertEqual(
			encounter.summary_fields,
			[
				{"label": "Diagnosis", "value": "Fever"},
				{"label": "Review Details", "value": "Review in a week"},
			],
		)
		self.assertNotIn("summary_fields", vitals)


class TestPatientHistoryOrder(HealthcareTestSuite):
	def test_records_of_one_day_are_ordered_by_clinical_time(self):
		evening = make_vital_signs("17:00:00")
		morning = make_vital_signs("09:00:00")
		rows = [
			frappe._dict(
				name=doc.name,
				communication_date="2026-03-01",
				reference_doctype="Vital Signs",
				reference_name=doc.name,
				creation=doc.creation,
			)
			for doc in (morning, evening)
		]

		self.assertEqual([row.name for row in _order_by_record_time(rows)], [evening.name, morning.name])

	def test_midnight_reading_keeps_its_time(self):
		fields = {"signs_date": "2026-03-01", "signs_time": timedelta(0), "creation": "2026-03-01 09:00:00"}
		self.assertEqual(
			_record_datetime("2026-03-01", "Vital Signs", fields),
			datetime(2026, 3, 1, 0, 0),
		)


class TestClinicalNoteTimeline(HealthcareTestSuite):
	def test_note_at_midnight_keeps_its_posting_time(self):
		fields = {"posting_date": "2026-03-01 00:00:00", "creation": "2026-03-02 09:00:00"}

		self.assertEqual(
			_record_datetime("2026-03-01", "Clinical Note", fields),
			datetime(2026, 3, 1, 0, 0),
		)
		self.assertEqual(
			_record_datetime("2026-03-02", "Clinical Note", {"creation": fields["creation"]}),
			datetime(2026, 3, 2, 9, 0),
		)

	def test_same_day_notes_are_sorted_by_posting_time(self):
		notes = [
			frappe._dict(name="morning", posting_date="2026-03-01 09:00:00"),
			frappe._dict(name="evening", posting_date="2026-03-01 17:00:00"),
		]
		rows = [
			frappe._dict(
				name=note.name,
				reference_doctype="Clinical Note",
				reference_name=note.name,
				communication_date="2026-03-01",
				creation=datetime(2026, 3, 2, hour),
			)
			for note, hour in zip(notes, (15, 10), strict=True)
		]
		with (
			patch.object(
				frappe, "get_meta", return_value=Mock(has_field=lambda field: field == "posting_date")
			),
			patch.object(frappe, "get_all", return_value=notes),
		):
			self.assertEqual([row.name for row in _order_by_record_time(rows)], ["evening", "morning"])

	def test_note_header_uses_source_author_and_posting_time(self):
		record = frappe._dict(
			reference_doctype="Clinical Note",
			reference_name="NOTE-1",
			communication_date="2026-03-01",
			owner="Administrator",
		)
		note = Mock(
			as_dict=lambda: {
				"owner": "note-author@example.com",
				"posting_date": "2026-03-01 14:30:00",
			},
		)
		with (
			patch.object(frappe, "db", new=Mock(exists=Mock(return_value=True))),
			patch.object(frappe, "get_doc", return_value=note),
			patch.object(frappe, "has_permission", return_value=True),
			patch.object(patient_history, "get_fullname", return_value="Note Author") as get_fullname,
		):
			details = _reference_details(record)

		get_fullname.assert_called_once_with("note-author@example.com")
		self.assertEqual(details["practitioner_name"], "Note Author")
		self.assertEqual(details["communication_date"], "2026-03-01 14:30:00")


class TestPatientHistoryPermissions(HealthcareTestSuite):
	def test_activity_endpoints_require_patient_read(self):
		user = "patient-history-no-access@example.com"
		if not frappe.db.exists("User", user):
			frappe.get_doc(
				{"doctype": "User", "email": user, "first_name": "No Access", "send_welcome_email": 0}
			).insert(ignore_permissions=True)

		calls = (
			lambda: patient_history.get_feed("_Test Patient"),
			lambda: patient_history.get_feed_count("_Test Patient"),
			lambda: patient_history.get_patient_encounter_markers("_Test Patient"),
			lambda: patient_history.get_activity_years("_Test Patient"),
			lambda: patient_history.get_activity_summary("_Test Patient", "2026-01-01", "2026-12-31"),
		)
		frappe.set_user(user)
		try:
			for call in calls:
				with self.assertRaises(frappe.PermissionError):
					call()
		finally:
			frappe.set_user("Administrator")


class TestPatientHistoryColors(HealthcareTestSuite):
	def test_document_type_colors_come_from_settings(self):
		settings = frappe.get_single("Patient History Settings")
		row = next(
			entry for entry in settings.standard_doctypes if entry.document_type == "Patient Encounter"
		)
		row.color = "Rose"
		for entry in settings.standard_doctypes:
			if entry.document_type == "Vital Signs":
				entry.color = None
		settings.save()

		colors = patient_history.get_document_type_colors()

		self.assertEqual(colors["Patient Encounter"], "rose")
		self.assertNotIn("Vital Signs", colors)


class TestObservationResults(HealthcareTestSuite):
	def test_components_at_any_depth_share_one_timeline_record(self):
		panel, sub_panel, leaf = self.make_nested_panel("5")

		for name in (leaf, sub_panel, panel):
			frappe.get_doc("Observation", name).submit()

		self.assertEqual(
			frappe.get_all(
				"Patient Medical Record",
				filters={"reference_name": ["in", [panel, sub_panel, leaf]]},
				pluck="reference_name",
			),
			[panel],
		)

		tree = get_observation_results([panel])[panel]
		nested = tree["children"][0]
		self.assertEqual((nested["name"], nested["level"]), (sub_panel, 2))
		self.assertEqual(nested["children"][0]["name"], leaf)
		self.assertEqual(nested["children"][0]["result"], "5")

	def test_nested_results_are_saved_in_the_panel_report(self):
		panel, sub_panel, leaf = self.make_nested_panel("57.3")
		for name in (leaf, sub_panel):
			frappe.db.set_value("Observation", name, "status", "Approved")

		self.assertIn("57.3", set_subject_field(frappe.get_doc("Observation", panel)))

	def test_result_is_compared_to_its_normal_range_and_the_previous_result(self):
		template = make_template(
			"_Test History Banded",
			ranges=[
				{"conditions": "<200", "short_interpretation": "Desirable"},
				{"reference_from": "200", "reference_to": "239", "short_interpretation": "Borderline high"},
				{"conditions": ">239", "short_interpretation": "Very high"},
			],
		)
		first = make_observation(template, result="180", time_of_result="2026-01-01 10:00:00")
		first.submit()
		expected = {
			"150": ("normal", "down"),
			"210": ("borderline", "up"),
			"239.5": ("high", "up"),
			"300": ("high", "up"),
			"180": ("normal", "same"),
			"<100": ("normal", None),
			"<=200": (None, None),
		}
		for result, (flag, change) in expected.items():
			with self.subTest(result=result):
				current = make_observation(template, result=result, time_of_result="2026-02-01 10:00:00")
				row = get_observation_results([current.name])[current.name]
				self.assertEqual(row["flag"], flag)
				self.assertEqual(row["range"]["text"], "<200")
				self.assertEqual(row["previous"]["name"], first.name)
				self.assertEqual(row["previous"]["change"], change)

	def test_result_beyond_every_band_is_compared_to_the_normal_limit(self):
		template = make_template(
			"_Test History Open Banded",
			ranges=[
				{"conditions": "<200", "short_interpretation": "Desirable"},
				{"reference_from": "200", "reference_to": "239", "short_interpretation": "Borderline high"},
			],
		)
		for result, flag in {"300": "high", "220": "borderline", "150": "normal"}.items():
			with self.subTest(result=result):
				observation = make_observation(template, result=result)
				row = get_observation_results([observation.name])[observation.name]
				self.assertEqual(row["flag"], flag)

	def test_lone_range_is_the_normal_range(self):
		template = make_template(
			"_Test History Lone Range", ranges=[{"reference_from": "1", "reference_to": "6"}]
		)
		for result, flag in {
			"0.5": "low",
			"4": "normal",
			"6": "normal",
			"25": "high",
			"<5": None,
			"<1": "low",
			"<=1": None,
			">=6": None,
			">6": "high",
		}.items():
			with self.subTest(result=result):
				observation = make_observation(template, result=result)
				row = get_observation_results([observation.name])[observation.name]
				self.assertEqual(row["flag"], flag)

	def test_band_wording(self):
		for wording, category in {
			"Near/above optimal": "borderline",
			"Optimal": "normal",
			"Low risk": "normal",
			"Abnormal": "abnormal",
			"Very high": "high",
			"Hypertriglyceridemic": None,
			"Positive": "abnormal",
			"Reactive": "abnormal",
			"Non-reactive": "normal",
			"Not reactive": "normal",
			"Not detected": "normal",
		}.items():
			with self.subTest(wording=wording):
				self.assertEqual(classify_wording(wording), category)

	def test_flagged_select_band_keeps_its_indicator(self):
		normal = frappe._dict(options="Absent", short_interpretation="Normal")
		flagged = frappe._dict(options="Seen", short_interpretation="Seen", show_indicator_on_report=1)
		unflagged = frappe._dict(options="Trace", short_interpretation="Trace")
		bands = [normal, flagged, unflagged]
		for result, flag in {"Absent": "normal", "Seen": "abnormal", "Trace": None}.items():
			with self.subTest(result=result):
				row = frappe._dict(result=result, permitted_data_type="Select")
				self.assertEqual(get_result_category(row, bands, normal)[0], flag)

	def test_lone_flagged_select_band_without_wording_is_abnormal(self):
		bands = [frappe._dict(options="Detected", show_indicator_on_report=1, indicator_color="#E03636")]
		normal = _get_normal_band(bands)
		self.assertIsNone(normal)
		for result, flag in {"Detected": "abnormal", "Not Detected": None}.items():
			with self.subTest(result=result):
				row = frappe._dict(result=result, permitted_data_type="Select")
				self.assertEqual(get_result_category(row, bands, normal)[0], flag)

	def test_lone_flagged_time_range_without_wording_is_the_normal_range(self):
		bands = [frappe._dict(from_duration=28800, to_duration=36000, show_indicator_on_report=1)]
		normal = _get_normal_band(bands)
		self.assertEqual(normal, bands[0])
		for data_type, results in {
			"Time": {"09:00:00": "normal", "11:00:00": "abnormal"},
			"Duration": {"30000": "normal", "40000": "abnormal"},
		}.items():
			for result, flag in results.items():
				with self.subTest(data_type=data_type, result=result):
					row = frappe._dict(result=result, permitted_data_type=data_type)
					self.assertEqual(get_result_category(row, bands, normal)[0], flag)

	def test_collection_time_comes_before_receipt_time(self):
		context = frappe._dict(
			collections={"SC-1": frappe._dict(collected_time="2026-03-01 08:30:00")},
			received={"SP-1": "2026-03-01 10:00:00"},
		)
		row = frappe._dict(reference_docname="SC-1", specimen="SP-1", sample_collection_time=None)
		self.assertEqual(_collected_time(row, context), "2026-03-01 08:30:00")
		row.reference_docname = None
		self.assertEqual(_collected_time(row, context), "2026-03-01 10:00:00")

	def test_parse_number(self):
		self.assertEqual(parse_number("1,200.5"), (None, 1200.5))
		self.assertEqual(parse_number("<5"), ("<", 5.0))
		self.assertEqual(parse_number("12-15"), (None, None))
		self.assertEqual(parse_number(None), (None, None))

	def test_abnormal_grandchild_marks_its_panel(self):
		leaf = make_template(
			"_Test History Ranged Leaf", ranges=[{"reference_from": "1", "reference_to": "6"}]
		)
		sub_panel = make_template("_Test History Ranged Sub Panel", components=[leaf])
		panel = make_template("_Test History Ranged Panel", components=[sub_panel])

		flagged = {}
		for result in ("4", "25"):
			panel_name = make_observation(panel, has_component=1).name
			sub_panel_name = make_observation(sub_panel, has_component=1, parent_observation=panel_name).name
			leaf_name = make_observation(leaf, parent_observation=sub_panel_name, result=result).name
			flagged[result] = panel_name

		self.assertEqual(get_abnormal_observations(list(flagged.values())), {flagged["25"]})

		frappe.db.set_value("Observation", leaf_name, "status", "Entered in Error")
		self.assertEqual(get_abnormal_observations(list(flagged.values())), set())

	def make_nested_panel(self, result):
		leaf = make_template("_Test History Leaf")
		sub_panel = make_template("_Test History Sub Panel", components=[leaf])
		panel = make_template("_Test History Panel", components=[sub_panel])

		panel_name = make_observation(panel, has_component=1).name
		sub_panel_name = make_observation(sub_panel, has_component=1, parent_observation=panel_name).name
		leaf_name = make_observation(leaf, parent_observation=sub_panel_name, result=result).name
		return panel_name, sub_panel_name, leaf_name


def make_template(name, components=None, ranges=None):
	if frappe.db.exists("Observation Template", name):
		return name

	template = frappe.get_doc(
		{
			"doctype": "Observation Template",
			"observation": name,
			"abbr": frappe.scrub(name),
			"item_code": name,
			"item_group": "Services",
			"observation_category": "Laboratory",
			"has_component": 1 if components else 0,
			"permitted_data_type": "" if components else "Quantity",
			"observation_component": [
				{"observation_template": component, "abbr": frappe.scrub(component)}
				for component in components or []
			],
			"observation_reference_range": [
				{"applies_to": "All", "age": "All", "permitted_data_type": "Quantity", **row}
				for row in ranges or []
			],
		}
	)
	return template.insert(ignore_permissions=True).name


TEST_PATIENT = "_Test Patient"
TEST_COMPANY = "_Test Company"


def make_observation(template, **fields):
	return frappe.get_doc(
		{
			"doctype": "Observation",
			"observation_template": template,
			"patient": TEST_PATIENT,
			"company": TEST_COMPANY,
			**fields,
		}
	).insert(ignore_permissions=True)


def make_vital_signs(signs_time):
	return frappe.get_doc(
		{
			"doctype": "Vital Signs",
			"patient": TEST_PATIENT,
			"signs_date": "2026-03-01",
			"signs_time": signs_time,
			"pulse": "72",
		}
	).insert(ignore_permissions=True)


class TestPatientHistoryRoute(HealthcareTestSuite):
	def test_page_is_routed_with_a_hyphen(self):
		self.assertTrue(frappe.db.exists("Page", "patient-history"))
		self.assertFalse(frappe.db.exists("Page", "patient_history"))

	def test_workspace_links_use_the_hyphenated_route(self):
		for doctype, type_field in (
			("Workspace Shortcut", "type"),
			("Workspace Link", "link_type"),
			("Workspace Sidebar Item", "link_type"),
		):
			self.assertFalse(
				frappe.db.exists(doctype, {type_field: "Page", "link_to": "patient_history"}), doctype
			)
