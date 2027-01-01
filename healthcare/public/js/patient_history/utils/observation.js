export const abnormalFlags = ["high", "low", "borderline", "abnormal"];
const narrativeLength = 60;

export function hasResult(row) {
	return row.result !== null && row.result !== undefined && row.result !== "";
}
export function isAbnormal(row) {
	return abnormalFlags.includes(row.flag);
}
export function tests(node) {
	return node.has_component
		? node.children.filter(row => !row.has_component)
		: [node];
}
export function panels(node) {
	return node.has_component ? node.children.filter(row => row.has_component) : [];
}
export function allTests(node) {
	return [...tests(node), ...panels(node).flatMap(allTests)];
}
export function levelCount(node) {
	return Math.max(node.level, ...panels(node).map(levelCount));
}
export function flagCounts(rows) {
	return [...abnormalFlags, "normal"]
		.map(flag => ({ flag, count: rows.filter(row => row.flag === flag).length }))
		.filter(row => row.count);
}
export function abnormalOnly(node) {
	if (!node.has_component) return isAbnormal(node) ? node : null;
	const children = node.children.map(abnormalOnly).filter(Boolean);
	return children.length ? { ...node, children } : null;
}

export function plainText(markup) {
	const spaced = String(markup ?? "").replace(
		/<br\s*\/?>|<\/(p|div|li|tr|h\d)>/gi,
		"$& ",
	);
	const parsed = new DOMParser().parseFromString(spaced, "text/html");
	return parsed.body.textContent.replace(/\s+/g, " ").trim();
}
export function isAttachment(row) {
	return (
		row.data_type === "Attach" &&
		/^(\/(private\/)?files\/|https?:\/\/)/.test(row.result)
	);
}
export function isNarrative(row) {
	if (!hasResult(row) || row.data_type === "Attach") return false;
	return row.category === "Imaging" || plainText(row.result).length > narrativeLength;
}

export function rangeBar(row) {
	const { low, high } = row.range || {};
	const hasLow = Number.isFinite(low),
		hasHigh = Number.isFinite(high);
	const value = Number(String(row.result ?? "").replace(/,/g, "") || NaN);
	if (!Number.isFinite(value) || (!hasLow && !hasHigh)) return null;
	if (hasLow && hasHigh && high <= low) return null;

	const span = hasLow && hasHigh ? high - low : Math.abs(hasLow ? low : high) || 1;
	const start = hasLow ? low - (hasHigh ? span / 2 : span) : high - span;
	const end = hasHigh ? high + span / 2 : low + span;
	const percent = number =>
		Math.min(100, Math.max(0, ((number - start) / (end - start)) * 100));
	const from = hasLow ? percent(low) : 0,
		to = hasHigh ? percent(high) : 100;
	return { from, width: to - from, value: percent(value) };
}
