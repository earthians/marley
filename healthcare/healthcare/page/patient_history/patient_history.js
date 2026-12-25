frappe.provide("frappe.patient_history");
frappe.pages["patient_history"].on_page_load = function (wrapper) {
	frappe.ui.make_app_page({
		parent: wrapper,
		title: __("Patient History"),
	});

	let patient_history = new PatientHistory(wrapper);
	$(wrapper).bind("show", () => {
		patient_history.show();
	});
};

class PatientHistory {
	constructor(wrapper) {
		this.wrapper = $(wrapper);
		this.page = wrapper.page;
		this.sidebar = this.wrapper.find(".layout-side-section");
		this.main_section = this.wrapper.find(".layout-main-section");
		this.start = 0;
	}

	show() {
		frappe.breadcrumbs.add("Healthcare");
		this.sidebar.empty();

		this.wrapper.find(".patient-history-heading").remove();
		$(
			`<h2 class="patient-history-heading" style="margin-top: 15px; margin-bottom: 10px; padding-left: 10px; font-size: 20px; font-weight: 600;">${__(
				"Patient History",
			)}</h2>`,
		).insertBefore(this.sidebar.parent());

		let me = this;
		let patient = frappe.ui.form.make_control({
			parent: me.sidebar,
			df: {
				fieldtype: "Link",
				options: "Patient",
				fieldname: "patient",
				placeholder: __("Select Patient"),
				only_select: true,
				change: () => {
					me.patient_id = "";
					if (me.patient_id != patient.get_value() && patient.get_value()) {
						me.start = 0;
						me.patient_id = patient.get_value();
						me.make_patient_profile();
					}
				},
			},
		});
		patient.df.change();
		patient.refresh();

		if (frappe.route_options && !this.patient_id) {
			patient.set_value(frappe.route_options.patient);
			this.patient_id = frappe.route_options.patient;
		}

		this.sidebar
			.find('[data-fieldname="patient"]')
			.append('<div class="patient-info"></div>');
	}

	make_patient_profile() {
		this.page.set_title(__("Patient History"));
		this.main_section.empty().append(frappe.render_template("patient_history"));
		this.setup_filters();
		this.setup_documents();
		this.show_patient_info();
		this.setup_buttons();
		this.show_patient_vital_charts("bp", "mmHg", "Blood Pressure");
	}

	setup_filters() {
		$(".doctype-filter").empty();
		let me = this;

		frappe
			.xcall(
				"healthcare.healthcare.page.patient_history.patient_history.get_patient_history_doctypes",
			)
			.then(document_types => {
				let doctype_filter = frappe.ui.form.make_control({
					parent: $(".doctype-filter"),
					df: {
						fieldtype: "MultiSelectList",
						fieldname: "document_type",
						placeholder: __("Select Document Type"),
						change: () => {
							me.start = 0;
							me.page.main.find(".patient_documents_list").html("");
							this.setup_documents(
								doctype_filter.get_value(),
								date_range_field.get_value(),
							);
						},
						get_data: () => {
							return document_types.map(document_type => {
								return {
									description: document_type,
									value: document_type,
								};
							});
						},
					},
				});
				doctype_filter.refresh();

				$(".date-filter").empty();
				let date_range_field = frappe.ui.form.make_control({
					df: {
						fieldtype: "DateRange",
						fieldname: "date_range",
						placeholder: __("Date Range"),
						input_class: "input-xs",
						change: () => {
							let selected_date_range = date_range_field.get_value();
							if (
								selected_date_range &&
								selected_date_range.length === 2
							) {
								me.start = 0;
								me.page.main.find(".patient_documents_list").html("");
								this.setup_documents(
									doctype_filter.get_value(),
									date_range_field.get_value(),
								);
							}
						},
					},
					parent: $(".date-filter"),
				});
				date_range_field.refresh();
			});
	}

	setup_documents(document_types = "", selected_date_range = "") {
		let filters = {
			name: this.patient_id,
			start: this.start,
			page_length: 20,
		};
		if (document_types) filters["document_types"] = document_types;
		if (selected_date_range) filters["date_range"] = selected_date_range;

		let me = this;
		frappe.call({
			method: "healthcare.healthcare.page.patient_history.patient_history.get_feed",
			args: filters,
			callback: function (r) {
				let data = r.message;
				if (data.length) {
					me.add_to_records(data);
				} else {
					me.page.main.find(".patient_documents_list").append(`
						<div class='text-muted' align='center'>
							<br><br>${__("No more records..")}<br><br>
						</div>`);
					me.page.main.find(".btn-get-records").hide();
				}
			},
		});
	}

	add_to_records(data) {
		let details = "";
		let i;
		for (i = 0; i < data.length; i++) {
			if (data[i].reference_doctype) {
				const doctype = data[i].reference_doctype;
				const docname = data[i].reference_name;
				const is_clinical_note = doctype === "Clinical Note";
				const escaped_name = frappe.utils.escape_html(docname);
				let label = "";
				if (data[i].subject) {
					label += "<br/>" + data[i].subject;
				}
				data[i] = this.add_date_separator(data[i]);

				if (frappe.user_info(data[i].owner).image) {
					data[i].imgsrc = frappe.utils.get_file_link(
						frappe.user_info(data[i].owner).image,
					);
				} else {
					data[i].imgsrc = false;
				}

				let time_line_heading = data[i].practitioner
					? `${data[i].practitioner} `
					: ``;
				const document_link = is_clinical_note
					? frappe.utils.get_form_link(doctype, docname, true)
					: `<a onclick="frappe.set_route('Form', '${doctype}', '${docname}');">${docname}</a>`;
				time_line_heading += `${doctype} - ${document_link}`;

				details += `
					<div data-toggle='pill' class='patient_doc_menu'
						data-doctype='${doctype}' data-docname='${escaped_name}'>
						<div class='col-sm-12 d-flex border-bottom py-3'>`;

				if (data[i].imgsrc) {
					details += `<span class='mr-3 avatar avatar-small' style='width:32px; height:32px;'>
							<img class='avatar-frame' src='${data[i].imgsrc}' width='32' height='32'></img>
						</span>`;
				} else {
					details += `<span class='mr-3 avatar avatar-small' style='width:32px; height:32px;'>
						<div align='center' class='avatar-frame' style='background-color: #fafbfc;'>
							${data[i].practitioner ? data[i].practitioner.charAt(0) : "U"}
						</div>
					</span>`;
				}

				const expand_button = is_clinical_note
					? ""
					: `<div align='center'>
						<a class='btn octicon octicon-chevron-down btn-default btn-xs btn-more'
							data-doctype='${doctype}' data-docname='${escaped_name}'>
						</a>
					</div>`;

				details +=
					`<div class='d-flex flex-column width-full'>
						<div>
							` +
					time_line_heading +
					`
								<span>
									${data[i].date_sep}
								</span>
						</div>
						<div class='frappe-card p-5 mt-3'>
							<span class='${escaped_name} document-id'>${label}
							<br>
								${expand_button}
							</span>

							<span class='document-html' hidden data-fetched='0'>
							</span>
						</div>
					</div>
				</div>
				</div>`;
			}
		}

		this.page.main.find(".patient_documents_list").append(details);
		this.start += data.length;

		if (data.length === 20) {
			this.page.main.find(".btn-get-records").show();
		} else {
			this.page.main.find(".btn-get-records").hide();
			this.page.main.find(".patient_documents_list").append(`
				<div class='text-muted' align='center'>
					<br><br>${__("No more records..")}<br><br>
				</div>`);
		}
	}

	add_date_separator(data) {
		let date = frappe.datetime.str_to_obj(data.communication_date);
		let pdate = "";
		let diff = frappe.datetime.get_day_diff(
			frappe.datetime.get_today(),
			frappe.datetime.obj_to_str(date),
		);

		if (diff < 1) {
			pdate = __("Today");
		} else if (diff < 2) {
			pdate = __("Yesterday");
		} else {
			pdate = __("on {0}", [frappe.datetime.global_date_format(date)]);
		}
		data.date_sep = pdate;
		return data;
	}

	show_patient_info() {
		this.get_patient_info().then(() => {
			$(".patient-info")
				.empty()
				.append(
					frappe.render_template("patient_history_sidebar", {
						patient_image: this.patient.image,
						patient_name: this.patient.patient_name,
						patient_gender: this.patient.sex,
						patient_mobile: this.patient.mobile,
						patient_age: this.get_patient_age(),
					}),
				);
			this.show_patient_details();
		});
	}

	get_patient_age() {
		if (!this.patient.dob) return null;

		const birth = moment(this.patient.dob, "YYYY-MM-DD", true);
		const today = moment(frappe.datetime.get_today(), "YYYY-MM-DD", true);
		if (!birth.isValid() || birth.isAfter(today)) return null;

		const total_months = today.diff(birth, "months");
		const years = Math.floor(total_months / 12);
		const months = total_months % 12;
		const days = today.diff(birth.clone().add(total_months, "months"), "days");

		return `${years}Y ${months}M ${days}D`;
	}

	show_patient_details() {
		let me = this;
		frappe.call({
			method: "healthcare.healthcare.doctype.patient.patient.get_patient_detail",
			args: {
				patient: me.patient_id,
			},
			callback: function (r) {
				let data = r.message;
				let details = ``;

				if (data.occupation)
					details += `<br><br><b> ${__("Occupation")} : </b> ${
						data.occupation
					}`;
				if (data.blood_group)
					details += `<br><b> ${__("Blood Group")} : </b> ${
						data.blood_group
					}`;
				if (data.allergies)
					details += `<br><br><b> ${__(
						"Allerigies",
					)} : </b> ${data.allergies.replace(/\n/g, ", ")}`;
				if (data.medication)
					details += `<br><b> ${__(
						"Medication",
					)} : </b> ${data.medication.replace(/\n/g, ", ")}`;
				if (data.alcohol_current_use)
					details += `<br><br><b> ${__("Alcohol use")} : </b> ${
						data.alcohol_current_use
					}`;
				if (data.alcohol_past_use)
					details += `<br><b> ${__("Alcohol past use")} : </b> ${
						data.alcohol_past_use
					}`;
				if (data.tobacco_current_use)
					details += `<br><b> ${__("Tobacco use")} : </b> ${
						data.tobacco_current_use
					}`;
				if (data.tobacco_past_use)
					details += `<br><b> ${__("Tobacco past use")} : </b> ${
						data.tobacco_past_use
					}`;
				if (data.medical_history)
					details += `<br><br><b> ${__(
						"Medical history",
					)} : </b> ${data.medical_history.replace(/\n/g, ", ")}`;
				if (data.surgical_history)
					details += `<br><b> ${__(
						"Surgical history",
					)} : </b> ${data.surgical_history.replace(/\n/g, ", ")}`;
				if (data.surrounding_factors)
					details += `<br><br><b> ${__(
						"Occupational hazards",
					)} : </b> ${data.surrounding_factors.replace(/\n/g, ", ")}`;
				if (data.other_risk_factors)
					details += `<br><b> ${__(
						"Other risk factors",
					)} : </b> ${data.other_risk_factors.replace(/\n/g, ", ")}`;
				if (data.patient_details)
					details += `<br><br><b> ${__(
						"More info",
					)} : </b> ${data.patient_details.replace(/\n/g, ", ")}`;

				if (details) {
					details =
						`<div style='font-size:13px;' align='left'>` +
						details +
						`</div>`;
				}

				me.sidebar.find(".patient-details").html(details);
			},
		});
	}

	get_patient_info() {
		return frappe
			.xcall("frappe.client.get", {
				doctype: "Patient",
				name: this.patient_id,
			})
			.then(patient => {
				if (patient) {
					this.patient = patient;
				}
			});
	}

	setup_buttons() {
		let me = this;
		this.page.main.on("click", ".btn-show-chart", function () {
			let btn_id = $(this).attr("data-show-chart-id"),
				scale_unit = $(this).attr("data-pts");
			let title = $(this).attr("data-title");
			me.show_patient_vital_charts(btn_id, scale_unit, title);
		});

		this.page.main.on("click", ".btn-more", function () {
			let doctype = $(this).attr("data-doctype"),
				docname = $(this).attr("data-docname");
			if (
				me.page.main
					.find("." + docname)
					.parent()
					.find(".document-html")
					.attr("data-fetched") == "1"
			) {
				me.page.main.find("." + docname).hide();
				me.page.main
					.find("." + docname)
					.parent()
					.find(".document-html")
					.show();
			} else {
				if (doctype && docname) {
					let exclude = [
						"patient",
						"patient_name",
						"patient_sex",
						"encounter_date",
						"naming_series",
					];
					frappe.call({
						method: "healthcare.healthcare.utils.render_doc_as_html",
						args: {
							doctype: doctype,
							docname: docname,
							exclude_fields: exclude,
						},
						freeze: true,
						callback: function (r) {
							if (r.message) {
								me.page.main.find("." + docname).hide();

								me.page.main
									.find("." + docname)
									.parent()
									.find(".document-html")
									.html(
										`${r.message.html}
									<br>
										<div align='center'>
											<a class='btn octicon octicon-chevron-up btn-default btn-xs btn-less'
												data-doctype='${doctype}'
												data-docname='${docname}'>
											</a>
										</div>
									`,
									);

								me.page.main
									.find("." + docname)
									.parent()
									.find(".document-html")
									.attr("hidden", false);
								me.page.main
									.find("." + docname)
									.parent()
									.find(".document-html")
									.attr("data-fetched", "1");
							}
						},
					});
				}
			}
		});

		this.page.main.on("click", ".btn-less", function () {
			let docname = $(this).attr("data-docname");
			me.page.main
				.find("." + docname)
				.parent()
				.find(".document-id")
				.show();
			me.page.main
				.find("." + docname)
				.parent()
				.find(".document-html")
				.hide();
		});

		me.page.main.on("click", ".btn-get-records", function () {
			this.setup_documents();
		});
	}

	show_patient_vital_charts(btn_id, scale_unit, title) {
		let me = this;

		frappe.call({
			method: "healthcare.healthcare.utils.get_patient_vitals",
			args: {
				patient: me.patient_id,
			},
			callback: function (r) {
				if (r.message) {
					let show_chart_btns_html = `
						<div style='padding-top:10px;'>
							<a class='btn btn-default btn-xs btn-show-chart' data-show-chart-id='bp' data-pts='mmHg' data-title='Blood Pressure'>
								${__("Blood Pressure")}
							</a>
							<a class='btn btn-default btn-xs btn-show-chart' data-show-chart-id='pulse_rate' data-pts='per Minutes' data-title='Respiratory/Pulse Rate'>
								${__("Respiratory/Pulse Rate")}
							</a>
							<a class='btn btn-default btn-xs btn-show-chart' data-show-chart-id='temperature' data-pts='°C or °F' data-title='Temperature'>
								${__("Temperature")}
							</a>
							<a class='btn btn-default btn-xs btn-show-chart' data-show-chart-id='bmi' data-pts='' data-title='BMI'>
								${__("BMI")}
							</a>
						</div>`;
					me.page.main.find(".show_chart_btns").html(show_chart_btns_html);
					let data = r.message;
					let labels = [],
						datasets = [];
					let bp_systolic = [],
						bp_diastolic = [],
						temperature = [];
					let pulse = [],
						respiratory_rate = [],
						bmi = [],
						height = [],
						weight = [];

					for (let i = 0; i < data.length; i++) {
						const signs_date = moment(data[i].signs_date).format(
							frappe.boot.sysdefaults.date_format.toUpperCase(),
						);
						labels.push(signs_date + " " + data[i].signs_time);

						if (btn_id === "bp") {
							if (data[i].bp_systolic && data[i].bp_diastolic) {
								bp_systolic.push(data[i].bp_systolic);
								bp_diastolic.push(data[i].bp_diastolic);
							}
						}
						if (btn_id === "temperature") {
							if (data[i].temperature) {
								temperature.push(data[i].temperature);
							}
						}
						if (btn_id === "pulse_rate") {
							if (data[i].pulse) pulse.push(data[i].pulse);
							if (data[i].respiratory_rate)
								respiratory_rate.push(data[i].respiratory_rate);
						}
						if (btn_id === "bmi") {
							if (data[i].bmi) {
								bmi.push(data[i].bmi);
								height.push(data[i].height);
								weight.push(data[i].weight);
							}
						}
					}
					if (btn_id === "temperature") {
						datasets.push({
							name: "Temperature",
							values: temperature,
							chartType: "line",
						});
					}
					if (btn_id === "bmi") {
						datasets.push({ name: "BMI", values: bmi, chartType: "line" });
						datasets.push({
							name: "Height",
							values: height,
							chartType: "line",
						});
						datasets.push({
							name: "Weight",
							values: weight,
							chartType: "line",
						});
					}
					if (btn_id === "bp") {
						datasets.push({
							name: "BP Systolic",
							values: bp_systolic,
							chartType: "line",
						});
						datasets.push({
							name: "BP Diastolic",
							values: bp_diastolic,
							chartType: "line",
						});
					}
					if (btn_id === "pulse_rate") {
						datasets.push({
							name: "Heart Rate / Pulse",
							values: pulse,
							chartType: "line",
						});
						datasets.push({
							name: "Respiratory Rate",
							values: respiratory_rate,
							chartType: "line",
						});
					}

					new frappe.Chart(".patient_vital_charts", {
						data: {
							labels: labels,
							datasets: datasets,
						},

						title: title,
						type: "axis-mixed",
						height: 200,
						colors: ["purple", "#ffa3ef", "light-blue"],

						tooltipOptions: {
							formatTooltipX: d => (d + "").toUpperCase(),
							formatTooltipY: d => d + " " + scale_unit,
						},
					});
					me.page.main.find(".header-separator").show();
				} else {
					me.page.main.find(".patient_vital_charts").html("");
					me.page.main.find(".show_chart_btns").html("");
					me.page.main.find(".header-separator").hide();
				}
			},
		});
	}
}
