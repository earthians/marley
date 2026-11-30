frappe.provide("frappe.dashboards.chart_sources");

frappe.dashboards.chart_sources["Admissions vs Discharges"] = {
	method: "healthcare.healthcare.dashboard_chart_source.admissions_vs_discharges.admissions_vs_discharges.get",
	filters: [
		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
			default: frappe.defaults.get_user_default("Company"),
		},
	],
};
