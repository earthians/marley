import json
import os

import frappe
from frappe import _
from frappe.translate import get_all_translations
from frappe.utils import get_bench_path


def get_context(context):
	if not frappe.db.get_single_value("Healthcare Settings", "enable_patient_portal"):
		frappe.throw(_("Page not found"), frappe.DoesNotExistError)

	portal_entry = get_patient_portal_menu_entry()

	if not portal_entry or not portal_entry.get("enabled"):
		frappe.throw(_("Page not found"), frappe.DoesNotExistError)

	# check if logged in
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/patient-portal"
		frappe.local.response["type"] = "redirect"

	# check role
	role = portal_entry.get("role")
	if role and role not in frappe.get_roles(frappe.session.user):
		frappe.throw(_("Not permitted"), frappe.PermissionError)

	if frappe.session.user != "Administrator" and not frappe.db.exists(
		"Patient", {"status": "Active", "user_id": frappe.session.user}
	):
		frappe.throw(
			_("You are not linked to any patient. Please contact the administration."),
			frappe.PermissionError,
		)

	context.no_cache = 1
	context.parents = [{"name": _("My Account"), "route": "/me"}]
	context.body_class = "portal-page"

	context.assets = get_vite_assets()

	context.lang = frappe.local.lang or "en"
	context.translated_messages = get_all_translations(context.lang)


def get_patient_portal_menu_entry():
	if frappe.db.table_exists("Portal Menu Item"):
		return frappe.db.get_value(
			"Portal Menu Item", {"route": "/patient-portal"}, ["enabled", "role"], as_dict=True
		)

	for item in frappe.get_hooks("standard_portal_menu_items", app_name="healthcare"):
		if item.get("route") == "/patient-portal":
			return {"enabled": 1, "role": item.get("role")}

	return None


def get_vite_assets(entry="src/patient_portal.js"):
	manifest_path = os.path.join(
		get_bench_path(), "apps", "healthcare", "healthcare", "public", "frontend", "manifest.json"
	)

	# nosemgrep: manifest_path is built from get_bench_path() and hardcoded literals, not user input
	with open(manifest_path) as f:
		manifest = json.load(f)

	return manifest[entry]
