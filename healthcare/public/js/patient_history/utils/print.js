const STYLESHEET_ID = "patient-history-vue-css";
const STYLESHEET_PATH = "/assets/healthcare/patient_history/patient_history.css";

export function ensureStylesheet(version) {
	const href = `${STYLESHEET_PATH}?v=${version}`;
	let link = document.getElementById(STYLESHEET_ID);
	if (!link) {
		link = document.createElement("link");
		link.id = STYLESHEET_ID;
		link.rel = "stylesheet";
		document.head.appendChild(link);
	}
	if (link.getAttribute("href") !== href) link.setAttribute("href", href);
}

export function setupPrint(target, getPatient) {
	let printing = null;
	function beforePrint() {
		const patient = getPatient();
		if (printing || !patient || !target.isConnected || !target.offsetParent) return;
		printing = {
			nodes: [],
			title: document.title,
			theme: document.documentElement.getAttribute("data-theme"),
		};
		for (let node = target.parentElement; node && node !== document.body; ) {
			node.classList.add("ph-print-path");
			printing.nodes.push(node);
			node = node.parentElement;
		}
		document.body.classList.add("ph-printing");
		document.documentElement.setAttribute("data-theme", "light");
		document.title = `${window.__("Patient History")} - ${patient}`;
	}
	function afterPrint() {
		if (!printing) return;
		const { nodes, title, theme } = printing;
		printing = null;
		nodes.forEach(node => node.classList.remove("ph-print-path"));
		document.body.classList.remove("ph-printing");
		if (theme) document.documentElement.setAttribute("data-theme", theme);
		else document.documentElement.removeAttribute("data-theme");
		document.title = title;
	}
	window.addEventListener("beforeprint", beforePrint);
	window.addEventListener("afterprint", afterPrint);
	return () => {
		window.removeEventListener("beforeprint", beforePrint);
		window.removeEventListener("afterprint", afterPrint);
		afterPrint();
	};
}
