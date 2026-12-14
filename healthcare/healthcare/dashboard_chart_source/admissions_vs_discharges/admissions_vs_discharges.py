# Copyright (c) 2026, earthians Health Informatics Pvt. Ltd. and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.desk.doctype.dashboard_chart.dashboard_chart import get_chart_config
from frappe.utils import get_datetime
from frappe.utils.dashboard import cache_source

SERIES = {"admitted_datetime": "Admissions", "discharge_datetime": "Discharges"}


@frappe.whitelist()
@cache_source
def get(
	chart_name: str | None = None,
	chart: str | None = None,
	no_cache: int | None = None,
	filters: str | dict | None = None,
	from_date: str | None = None,
	to_date: str | None = None,
	timespan: str | None = None,
	time_interval: str | None = None,
	heatmap_year: str | None = None,
) -> dict:
	frappe.has_permission("Inpatient Record", "read", throw=True)
	settings = frappe.get_doc("Dashboard Chart", chart_name) if chart_name else frappe._dict()
	period = frappe._dict(
		timespan=timespan or settings.timespan or "Last Quarter",
		time_interval=time_interval or settings.time_interval or "Weekly",
	)
	if period.timespan == "Select Date Range":
		period.from_date = get_datetime(from_date or settings.from_date)
		period.to_date = get_datetime(to_date or settings.to_date)
	configs = [series_config(field, frappe.parse_json(filters) or {}, period) for field in SERIES]
	return {
		"labels": configs[0]["labels"],
		"datasets": [config["datasets"][0] for config in configs],
	}


def series_config(date_field: str, filters: dict, period: frappe._dict) -> dict:
	series = frappe._dict(
		name=SERIES[date_field],
		document_type="Inpatient Record",
		based_on=date_field,
		chart_type="Count",
	)
	config = get_chart_config(
		series, conditions(filters), period.timespan, period.time_interval, period.from_date, period.to_date
	)
	config["datasets"][0]["name"] = _(series.name)
	return config


def conditions(filters: dict) -> list:
	if filters.get("company"):
		return [["Inpatient Record", "company", "=", filters.get("company")]]
	return []
