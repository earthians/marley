// Copyright (c) 2020, Frappe Technologies Pvt. Ltd. and contributors
// For license information, please see license.txt

frappe.ui.form.on("Therapy Session", {
	onload_post_render: function (frm) {
		frm.get_field("exercises").grid.editable_fields = [
			{ fieldname: "exercise_type", columns: 7 },
			{ fieldname: "counts_target", columns: 1 },
			{ fieldname: "counts_completed", columns: 1 },
			{ fieldname: "assistance_level", columns: 1 },
		];

		frm.set_query("service_unit", function () {
			return {
				filters: {
					is_group: false,
					allow_appointments: true,
					company: frm.doc.company,
				},
			};
		});

		frm.set_query("appointment", function () {
			return {
				filters: {
					template_dt: "Therapy Type",
					template_dn: frm.doc.therapy_type,
					status: ["in", ["Open", "Scheduled"]],
				},
			};
		});

		frm.set_query("service_request", function () {
			return {
				filters: {
					patient: frm.doc.patient,
					status: "Active",
					docstatus: 1,
					template_dt: "Therapy Type",
				},
			};
		});
	},

	refresh: function (frm) {
		if (frm.doc.therapy_plan) {
			frm.trigger("filter_therapy_types");
		}

		frm.set_query("code_value", "codification_table", function (doc, cdt, cdn) {
			let row = frappe.get_doc(cdt, cdn);
			if (row.code_system) {
				return {
					filters: {
						code_system: row.code_system,
					},
				};
			}
		});

		if (!frm.doc.__islocal) {
			frm.dashboard.stats_area_row.empty();
			frm.dashboard.add_indicator(
				__("Counts Targeted: {0}", [frm.doc.total_counts_targeted]),
				"blue",
			);
			frm.dashboard.add_indicator(
				__("Counts Completed: {0}", [frm.doc.total_counts_completed]),
				frm.doc.total_counts_completed < frm.doc.total_counts_targeted
					? "orange"
					: "green",
			);
		}

		if (frm.doc.docstatus === 1) {
			frm.add_custom_button(
				__("Patient Assessment"),
				function () {
					frappe.model.open_mapped_doc({
						method: "healthcare.healthcare.doctype.patient_assessment.patient_assessment.create_patient_assessment",
						frm: frm,
					});
				},
				"Create",
			);

			frappe.db.get_value(
				"Therapy Plan",
				{ name: frm.doc.therapy_plan },
				"therapy_plan_template",
				r => {
					if (r && !r.therapy_plan_template) {
						frm.add_custom_button(
							__("Sales Invoice"),
							function () {
								frappe.model.open_mapped_doc({
									method: "healthcare.healthcare.doctype.therapy_session.therapy_session.invoice_therapy_session",
									frm: frm,
								});
							},
							"Create",
						);
					}
				},
			);
		}
	},

	therapy_plan: function (frm) {
		if (frm.doc.therapy_plan) {
			frm.trigger("filter_therapy_types");
		}
	},

	filter_therapy_types: function (frm) {
		frappe.call({
			method: "frappe.client.get",
			args: {
				doctype: "Therapy Plan",
				name: frm.doc.therapy_plan,
			},
			callback: function (data) {
				let therapy_types = (data.message.therapy_plan_details || []).map(
					function (d) {
						return d.therapy_type;
					},
				);
				frm.set_query("therapy_type", function () {
					return {
						filters: { therapy_type: ["in", therapy_types] },
					};
				});
			},
		});
	},

	patient: function (frm) {
		if (frm.doc.patient) {
			frappe.call({
				method: "healthcare.healthcare.doctype.patient.patient.get_patient_detail",
				args: {
					patient: frm.doc.patient,
				},
				callback: function (data) {
					let age = "";
					if (data.message.dob) {
						age = calculate_age(data.message.dob);
					} else if (data.message.age) {
						age = data.message.age;
						if (data.message.age_as_on) {
							age = __("{0} as on {1}", [age, data.message.age_as_on]);
						}
					}
					frm.set_value("patient_age", age);
					frm.set_value("gender", data.message.sex);
					frm.set_value("patient_name", data.message.patient_name);
				},
			});
		} else {
			frm.set_value("patient_age", "");
			frm.set_value("gender", "");
			frm.set_value("patient_name", "");
		}
	},

	practitioner: async function (frm) {
		if (frm.__setting_from_appointment) {
			return;
		}

		const request_id = next_department_request(frm);
		const { practitioner, department } = frm.doc;
		if (!practitioner) {
			return frm.set_value("department", "");
		}

		const { message } = await frappe.db.get_value(
			"Healthcare Practitioner",
			practitioner,
			"department",
		);
		if (
			request_id === frm.__department_request_id &&
			frm.doc.department === department
		) {
			return frm.set_value("department", message?.department || "");
		}
	},

	appointment: function (frm) {
		if (frm.doc.appointment) {
			frappe.call({
				method: "frappe.client.get",
				args: {
					doctype: "Patient Appointment",
					name: frm.doc.appointment,
				},
				callback: async function (data) {
					let values = {
						patient: data.message.patient,
						therapy_type: data.message.template_dn,
						therapy_plan: data.message.therapy_plan,
						practitioner: data.message.practitioner,
						department: data.message.department,
						start_date: data.message.appointment_date,
						start_time: data.message.appointment_time,
						service_unit: data.message.service_unit,
						company: data.message.company,
						duration: data.message.duration,
					};
					const therapy_type_changed =
						frm.doc.therapy_type !== values.therapy_type;
					next_department_request(frm);
					frm.__setting_from_appointment = true;
					try {
						await frm.set_value(values);
					} finally {
						frm.__setting_from_appointment = false;
					}

					if (
						therapy_type_changed &&
						frm.doc.therapy_type === values.therapy_type
					) {
						return load_therapy_type(frm, { from_appointment: true });
					}
				},
			});
		}
	},

	therapy_type: function (frm) {
		if (frm.__setting_from_appointment) {
			return;
		}

		return load_therapy_type(frm);
	},
});

function load_therapy_type(frm, { from_appointment = false } = {}) {
	const request_id = from_appointment ? undefined : next_department_request(frm);
	const { therapy_type } = frm.doc;
	if (therapy_type) {
		return frappe.call({
			method: "frappe.client.get",
			args: {
				doctype: "Therapy Type",
				name: therapy_type,
			},
			callback: function (data) {
				if (frm.doc.therapy_type !== therapy_type) {
					return;
				}

				if (!from_appointment) {
					frm.set_value("duration", data.message.default_duration);
					frm.set_value("service_unit", data.message.healthcare_service_unit);
					if (request_id === frm.__department_request_id) {
						frm.set_value("department", data.message.medical_department);
					}
				}
				frm.set_value("rate", data.message.rate);
				frm.doc.exercises = [];
				$.each(data.message.exercises, function (_i, e) {
					let exercise = frm.add_child("exercises");
					exercise.exercise_type = e.exercise_type;
					exercise.difficulty_level = e.difficulty_level;
					exercise.counts_target = e.counts_target;
					exercise.assistance_level = e.assistance_level;
				});
				frm.clear_table("codification_table");
				$.each(data.message.codification_table, function (k, val) {
					if (val.code_value) {
						let mcode = frm.add_child("codification_table");
						mcode.code_value = val.code_value;
						mcode.code_system = val.code_system;
						mcode.code = val.code;
						mcode.description = val.description;
						mcode.system = val.system;
					}
				});
				refresh_field("codification_table");
				refresh_field("exercises");
			},
		});
	} else {
		frm.clear_table("codification_table");
		frm.refresh_field("codification_table");
	}
}

function next_department_request(frm) {
	frm.__department_request_id = (frm.__department_request_id ?? 0) + 1;
	return frm.__department_request_id;
}

let calculate_age = function (birth) {
	const birth_date = moment(birth, "YYYY-MM-DD", true);
	const today = moment(frappe.datetime.get_today(), "YYYY-MM-DD", true);
	const total_months = today.diff(birth_date, "months");
	const years = Math.floor(total_months / 12);
	const months = total_months % 12;
	const days = today.diff(birth_date.add(total_months, "months"), "days");
	return `${years} ${__("Years(s)")} ${months} ${__("Month(s)")} ${days} ${__(
		"Day(s)",
	)}`;
};
