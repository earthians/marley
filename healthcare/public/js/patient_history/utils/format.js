export function formatDate(value, pattern = "DD MMM YYYY") {
	const date = window.moment(value);
	return date.isValid() ? date.format(pattern) : "";
}
export function formatDateTime(value, pattern = "DD MMM YYYY, hh:mm A") {
	return formatDate(value, pattern);
}
export function isoDate(value) {
	const date = window.moment(value);
	return date.isValid() ? date.format("YYYY-MM-DD") : null;
}
export function timestamp(value) {
	const date = window.moment(value);
	return date.isValid() ? date.valueOf() : NaN;
}
export function toNumber(value) {
	if (value === null || value === undefined || value === "") return null;
	const number = Number(value);
	return Number.isFinite(number) ? number : null;
}
export function vitalTime(row) {
	return timestamp(`${row.signs_date || ""} ${row.signs_time || "00:00:00"}`);
}
export function temperatureInCelsius(value) {
	const number = toNumber(value);
	if (number === null) return null;
	return number > 50 ? Math.round(((number - 32) * 50) / 9) / 10 : number;
}
export function formatAge(dob, today = new Date()) {
	const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(dob || "");
	if (!match) return "";
	const [year, month, day] = match.slice(1).map(Number);
	let months = (today.getFullYear() - year) * 12 + today.getMonth() + 1 - month;
	if (today.getDate() < day) months -= 1;
	if (months < 0) return "";
	if (months >= 12) return `${Math.floor(months / 12)} ${__("yrs")}`;
	const lastDay = new Date(year, month + months, 0).getDate();
	const anchor = new Date(year, month - 1 + months, Math.min(day, lastDay));
	const start = new Date(today.getFullYear(), today.getMonth(), today.getDate());
	const days = Math.round((start - anchor) / 86400000);
	const parts = [];
	if (months) parts.push(`${months} ${__("mo")}`);
	if (days || !months) parts.push(`${days} ${__("d")}`);
	return parts.join(" ");
}
