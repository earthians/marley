# Copyright (c) 2026, earthians Health Informatics Pvt. Ltd. and contributors
# See license.txt

import frappe
from frappe.utils import add_days, getdate, nowdate

from healthcare.healthcare.doctype.inpatient_medication_entry.medication_stock_entry import (
	MedicationIssue,
	ServiceUnitTransfer,
)
from healthcare.tests.factories.inpatient import DRUG, PHARMACY, receive_batch
from healthcare.tests.utils import HealthcareTestSuite


class TestBatchedMedicationTransfer(HealthcareTestSuite):
	"""Short dated stock has to move before it lapses, so batches are picked
	by expiry rather than left to chance."""

	def setUp(self):
		super().setUp()
		empty_drug_stock()

	def transfer_for(self, dosage, service_unit=None):
		"""The builder on its own, without an admission behind it."""
		entry = frappe._dict(
			name=None,  # no Inpatient Medication Entry behind it, so nothing to link to
			company="_Test Company",
			warehouse=PHARMACY,
			posting_date=nowdate(),
			medication_orders=[frappe._dict(drug_code=DRUG, dosage=dosage, service_unit=service_unit)],
		)
		return ServiceUnitTransfer(entry)

	def test_the_batch_that_expires_first_is_taken_first(self):
		receive_batch("_TEST-BATCH-LATE", add_days(nowdate(), 300), qty=10)
		expires_soon = receive_batch("_TEST-BATCH-SOON", add_days(nowdate(), 30), qty=10)

		allocations = self.transfer_for(4).allocate(frappe._dict(drug_code=DRUG, dosage=4))

		self.assertEqual(len(allocations), 1)
		self.assertEqual(allocations[0].batch_no, expires_soon)
		self.assertEqual(allocations[0].qty, 4)

	def test_a_dose_larger_than_one_batch_spills_into_the_next(self):
		expires_late = receive_batch("_TEST-BATCH-LATE", add_days(nowdate(), 300), qty=10)
		expires_soon = receive_batch("_TEST-BATCH-SOON", add_days(nowdate(), 30), qty=3)

		allocations = self.transfer_for(8).allocate(frappe._dict(drug_code=DRUG, dosage=8))

		self.assertEqual(
			[(row.batch_no, row.qty) for row in allocations],
			[(expires_soon, 3), (expires_late, 5)],
		)

	def test_what_the_batches_cannot_cover_is_left_on_the_last_of_them(self):
		expires_soon = receive_batch("_TEST-BATCH-SOON", add_days(nowdate(), 30), qty=2)

		allocations = self.transfer_for(5).allocate(frappe._dict(drug_code=DRUG, dosage=5))

		self.assertEqual(len(allocations), 1)
		self.assertEqual(allocations[0].batch_no, expires_soon)
		self.assertEqual(allocations[0].qty, 5, "the shortfall rides on the last batch")

	def test_a_drug_with_no_stock_at_all_falls_back_to_one_plain_row(self):
		allocations = self.transfer_for(5).allocate(frappe._dict(drug_code=DRUG, dosage=5))

		self.assertEqual(len(allocations), 1)
		self.assertIsNone(allocations[0].get("batch_no"))
		self.assertEqual(allocations[0].qty, 5)

	def test_an_unbatched_drug_is_left_to_erpnext(self):
		allocations = self.transfer_for(3).allocate(frappe._dict(drug_code="Dextromethorphan", dosage=3))

		self.assertEqual(len(allocations), 1)
		self.assertIsNone(allocations[0].get("batch_no"))

	def test_a_batch_that_outlived_an_earlier_run_is_given_the_expiry_asked_for(self):
		stale = receive_batch("_TEST-BATCH-SOON", add_days(nowdate(), 1), qty=1)

		receive_batch("_TEST-BATCH-SOON", add_days(nowdate(), 30), qty=1)

		self.assertEqual(frappe.db.get_value("Batch", stale, "expiry_date"), getdate(add_days(nowdate(), 30)))

	def test_a_bed_with_no_warehouse_stops_the_transfer(self):
		transfer = self.transfer_for(1, service_unit=None)

		self.assertRaises(frappe.ValidationError, transfer.validate)

	def test_each_batch_becomes_its_own_row_on_the_stock_entry(self):
		expires_late = receive_batch("_TEST-BATCH-LATE", add_days(nowdate(), 300), qty=10)
		expires_soon = receive_batch("_TEST-BATCH-SOON", add_days(nowdate(), 30), qty=3)

		bed = bed_with_warehouse()
		transfer = self.transfer_for(8, service_unit=bed.name)
		stock_entry = frappe.get_doc("Stock Entry", transfer.create())

		self.assertEqual(stock_entry.purpose, "Material Transfer")
		self.assertEqual(len(stock_entry.items), 2)
		self.assertEqual(
			[(row.batch_no, row.qty) for row in stock_entry.items],
			[(expires_soon, 3), (expires_late, 5)],
		)
		for row in stock_entry.items:
			self.assertEqual(row.s_warehouse, PHARMACY)
			self.assertEqual(row.t_warehouse, bed.warehouse)


class BatchesSharedByDoses(HealthcareTestSuite):
	"""One entry gives many doses, and they all draw on the same batches."""

	def setUp(self):
		super().setUp()
		# without it, a batch cannot be recorded on a row
		frappe.db.set_single_value("Stock Settings", "use_serial_batch_fields", 1)
		empty_drug_stock()

	def let_erpnext_pick(self, allowed):
		frappe.db.set_single_value(
			"Stock Settings", "auto_create_serial_and_batch_bundle_for_outward", int(allowed)
		)

	def give(self, builder, *doses):
		"""Submit an entry of these doses, and return the rows of its Stock Entry."""
		service_unit = bed_with_warehouse().name if builder is ServiceUnitTransfer else None
		entry = frappe._dict(
			name=None,  # no Inpatient Medication Entry behind it, so nothing to link to
			company="_Test Company",
			warehouse=PHARMACY,
			medication_orders=[
				frappe._dict(drug_code=DRUG, dosage=dosage, service_unit=service_unit) for dosage in doses
			],
		)
		stock_entry = frappe.get_doc("Stock Entry", builder(entry).create())
		return [(row.batch_no, row.qty) for row in stock_entry.items]


class TestDosesOfOneTransfer(BatchesSharedByDoses):
	def test_doses_do_not_take_more_from_a_batch_than_it_holds(self):
		expires_late = receive_batch("_TEST-BATCH-LATE", add_days(nowdate(), 300), qty=10)
		expires_soon = receive_batch("_TEST-BATCH-SOON", add_days(nowdate(), 30), qty=3)

		self.assertEqual(
			self.give(ServiceUnitTransfer, 2, 2, 2),
			[(expires_soon, 2), (expires_soon, 1), (expires_late, 1), (expires_late, 2)],
		)

	def test_a_dose_left_without_stock_rides_on_the_last_batch_taken(self):
		expires_soon = receive_batch("_TEST-BATCH-SOON", add_days(nowdate(), 30), qty=2)
		order = frappe._dict(drug_code=DRUG, dosage=2)
		transfer = ServiceUnitTransfer(
			frappe._dict(company="_Test Company", warehouse=PHARMACY, medication_orders=[order, order])
		)

		transfer.allocate(order)
		allocations = transfer.allocate(order)

		self.assertEqual([(row.batch_no, row.qty) for row in allocations], [(expires_soon, 2)])


class TestDosesOfOneIssue(BatchesSharedByDoses):
	def test_batches_are_picked_where_erpnext_does_not_pick_them(self):
		self.let_erpnext_pick(False)
		expires_late = receive_batch("_TEST-BATCH-LATE", add_days(nowdate(), 300), qty=10)
		expires_soon = receive_batch("_TEST-BATCH-SOON", add_days(nowdate(), 30), qty=3)

		self.assertEqual(
			self.give(MedicationIssue, 2, 2, 2),
			[(expires_soon, 2), (expires_soon, 1), (expires_late, 1), (expires_late, 2)],
		)

	def test_batches_are_left_to_erpnext_where_it_picks_them(self):
		self.let_erpnext_pick(True)
		receive_batch("_TEST-BATCH-SOON", add_days(nowdate(), 30), qty=10)

		allocations = MedicationIssue(
			frappe._dict(company="_Test Company", warehouse=PHARMACY, medication_orders=[])
		).allocate(frappe._dict(drug_code=DRUG, dosage=2))

		self.assertEqual(len(allocations), 1)
		self.assertIsNone(allocations[0].get("batch_no"))
		self.assertEqual(len(self.give(MedicationIssue, 2, 2)), 2)

	def test_an_unbatched_drug_is_left_to_erpnext(self):
		self.let_erpnext_pick(False)

		allocations = MedicationIssue(
			frappe._dict(company="_Test Company", warehouse=PHARMACY, medication_orders=[])
		).allocate(frappe._dict(drug_code="Dextromethorphan", dosage=3))

		self.assertEqual(allocations, [{"qty": 3}])


class TestDosesWithoutAQuantity(BatchesSharedByDoses):
	def test_they_are_refused_and_take_no_stock(self):
		self.let_erpnext_pick(False)
		receive_batch("_TEST-BATCH-LATE", add_days(nowdate(), 300), qty=10)
		receive_batch("_TEST-BATCH-SOON", add_days(nowdate(), 30), qty=3)

		for builder in (MedicationIssue, ServiceUnitTransfer):
			for dosage, reason in ((0, "cannot be zero"), (-1, "positive number")):
				with self.subTest(builder=builder.__name__, dosage=dosage):
					order = frappe._dict(drug_code=DRUG, dosage=dosage)
					entry = frappe._dict(
						company="_Test Company", warehouse=PHARMACY, medication_orders=[order]
					)

					self.assertEqual(builder(entry).allocate(order), [{"qty": dosage}])
					with self.assertRaisesRegex(frappe.ValidationError, reason):
						self.give(builder, 2, dosage)

		self.assertEqual(sum(batch.qty for batch in available_batches()), 13)


def available_batches():
	from erpnext.stock.doctype.serial_and_batch_bundle.serial_and_batch_bundle import get_auto_batch_nos

	return get_auto_batch_nos(frappe._dict(item_code=DRUG, warehouse=PHARMACY, based_on="Expiry"))


def empty_drug_stock():
	"""Batches left by an earlier run would decide the order of this one."""
	batches = available_batches()
	if not batches:
		return

	entry = frappe.new_doc("Stock Entry")
	entry.stock_entry_type = "Material Issue"
	entry.company = "_Test Company"
	entry.from_warehouse = PHARMACY
	for batch in batches:
		row = entry.append("items")
		row.item_code = DRUG
		row.qty = batch.qty
		row.s_warehouse = PHARMACY
		row.conversion_factor = 1
		row.use_serial_batch_fields = 1
		row.batch_no = batch.batch_no
	entry.submit()


def bed_with_warehouse():
	from healthcare.healthcare.doctype.inpatient_record.test_inpatient_record import (
		get_healthcare_service_unit,
	)

	frappe.db.set_single_value("Healthcare Settings", "manage_inpatient_medication_stock", 1)
	bed = frappe.get_doc("Healthcare Service Unit", get_healthcare_service_unit())
	bed.save()
	frappe.db.set_single_value("Healthcare Settings", "manage_inpatient_medication_stock", 0)
	return bed
