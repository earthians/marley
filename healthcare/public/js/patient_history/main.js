import { createApp, reactive } from "vue";
import PatientHistory from "./PatientHistory.vue";
import { api } from "./api";
import { auditPatientHistoryOverflow } from "./utils/audit-overflow";
import { ensureStylesheet, setupPrint } from "./utils/print";
import "../../../../healthcare/healthcare/page/patient_history/patient_history.css";
import "./styles.css";
import "./observation.css";
import "./print.css";

let app;
let context;
let teardownPrint;
if (import.meta.env.DEV)
	window.auditPatientHistoryOverflow = auditPatientHistoryOverflow;
window.mountPatientHistory = function mountPatientHistory(target, initial = {}) {
	app?.unmount();
	teardownPrint?.();
	ensureStylesheet(__PATIENT_HISTORY_BUILD__);
	const headActions =
		target
			.closest("#page-patient-history")
			?.querySelector(".page-head .standard-actions") || null;
	context = reactive({
		patient: initial.patient || "",
		currentUser: initial.currentUser || "",
		headActions,
		api,
	});
	teardownPrint = setupPrint(target, () => context?.patient);
	app = createApp(PatientHistory);
	app.config.globalProperties.__ = (...args) => window.__(...args);
	app.config.globalProperties.moment = window.moment;
	app.config.globalProperties.frappe = window.frappe;
	app.provide("patientHistory", context);
	app.mount(target);
	return {
		setPatient(patient) {
			if (context) context.patient = patient || "";
		},
		unmount() {
			teardownPrint?.();
			teardownPrint = null;
			app?.unmount();
			app = null;
			context = null;
		},
	};
};
