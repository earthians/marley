const OLD_ROUTE = "patient_history";
const NEW_ROUTE = "patient-history";
const reRoute = frappe.router.re_route;

frappe.router.re_route = function (sub_path) {
	if (sub_path !== OLD_ROUTE) {
		return reRoute.call(this, sub_path);
	}

	const { pathname, search, hash } = window.location;
	const path = pathname.replace(/\/patient_history\/?$/, `/${NEW_ROUTE}`);
	if (path === pathname) {
		frappe.route_flags.replace_route = true;
		frappe.set_route(NEW_ROUTE);
		return true;
	}

	history.replaceState(history.state, "", `${path}${search}${hash}`);
	this.route();
	return true;
};
