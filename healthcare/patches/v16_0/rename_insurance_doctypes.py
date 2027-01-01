# Copyright (c) 2026, earthians Health Informatics Pvt. Ltd. and contributors
# For license information, please see license.txt

import click

import frappe

RENAMED_DOCTYPES = {
	"Insurance Payor Eligibility Plan": "Insurance Plan",
	"Item Insurance Eligibility": "Insurance Plan Benefit",
	"Patient Insurance Policy": "Insurance Policy",
	"Patient Insurance Coverage": "Insurance Coverage Eligibility",
	"Insurance Claim Coverage": "Insurance Claim Item",
}


def execute():
	doctypes = get_doctypes_to_rename()
	if any(frappe.db.count(doctype) for doctype in doctypes):
		show_notice()

	for doctype in doctypes:
		frappe.rename_doc("DocType", doctype, RENAMED_DOCTYPES[doctype], force=True)


def get_doctypes_to_rename():
	doctypes = [doctype for doctype in RENAMED_DOCTYPES if frappe.db.exists("DocType", doctype)]
	for doctype in doctypes:
		new_name = RENAMED_DOCTYPES[doctype]
		if frappe.db.exists("DocType", new_name):
			frappe.throw(
				f"Cannot rename DocType {doctype} to {new_name}: {new_name} already exists. Rename or delete it and migrate again."
			)
	return doctypes


def show_notice():
	width = max(len(doctype) for doctype in RENAMED_DOCTYPES)
	names = "\n".join(f"  {old:<{width}}  ->  {new}" for old, new in RENAMED_DOCTYPES.items())
	click.secho(
		f"""
NOTICE: Healthcare is renaming these insurance doctypes on {frappe.local.site}:

{names}

Some insurance fields are also renamed. See the release notes for the full list.
Custom scripts, reports, print formats and integrations that use the old names
will stop working until you update them.
""",
		fg="red",
	)
