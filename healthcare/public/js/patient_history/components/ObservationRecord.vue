<script setup>
import OpenDocumentButton from "./OpenDocumentButton.vue";
import { computed, ref } from "vue";
import ObservationPanel from "./ObservationPanel.vue";
import PreviousResult from "./PreviousResult.vue";
import RecordBody from "./RecordBody.vue";
import ResultFlag from "./ResultFlag.vue";
import ResultRange from "./ResultRange.vue";
import ResultValue from "./ResultValue.vue";
import { useDocumentTypeColors } from "../composables/useDocumentTypeColors.js";
import {
	abnormalOnly,
	allTests,
	flagCounts,
	hasResult,
	isAbnormal,
	isNarrative,
	levelCount,
	plainText,
} from "../utils/observation";

const pillLimit = 4;
const props = defineProps({
	record: { type: Object, required: true },
	api: { type: Object, default: null },
});
const typeColor = useDocumentTypeColors(props.api);
const expanded = ref(false),
	onlyAbnormal = ref(false);

const observation = computed(() => props.record.observation);
const rows = computed(() => allTests(observation.value));
const reported = computed(() => rows.value.filter(hasResult));
const pending = computed(() => rows.value.length - reported.value.length);
const abnormal = computed(() => rows.value.filter(isAbnormal));
const hidden = computed(() => rows.value.length - abnormal.value.length);
const counts = computed(() => flagCounts(rows.value));
const visible = computed(() =>
	onlyAbnormal.value ? abnormalOnly(observation.value) : observation.value,
);
const expandable = computed(() =>
	observation.value.has_component ? Boolean(rows.value.length) : true,
);
const subtitle = computed(() => {
	const total = rows.value.length,
		levels = levelCount(observation.value);
	return [
		total === 1 ? __("1 result") : __("{0} results", [total]),
		levels > 1 && __("{0} levels", [levels]),
		observation.value.sample,
	]
		.filter(Boolean)
		.join(" · ");
});
const toggleLabel = computed(() => {
	if (!observation.value.has_component && isNarrative(observation.value))
		return expanded.value ? __("Hide report") : __("Show report");
	if (!observation.value.has_component)
		return expanded.value ? __("Show less") : __("Show more");
	if (expanded.value) return __("Hide results");
	return rows.value.length === 1
		? __("Show 1 result")
		: __("Show all {0} results", [rows.value.length]);
});

function formatTime(value) {
	return moment(value).format("DD MMM YYYY, hh:mm A");
}
function openDocument() {
	frappe.set_route(
		"Form",
		props.record.reference_doctype,
		props.record.reference_name,
	);
}
</script>
<template>
	<article
		class="ph-record ph-observation"
		:class="typeColor(record.reference_doctype)"
	>
		<div class="ph-observation-node" :class="{ 'is-expanded': expanded }"></div>
		<div class="ph-record-card">
			<header class="ph-record-header">
				<span class="ph-type-tag">{{ __(record.reference_doctype) }}</span
				><button class="ph-record-id" type="button" @click="openDocument">
					{{ record.reference_name }} ↗</button
				><time>{{ formatTime(record.communication_date) }}</time>
			</header>
			<div class="ph-practitioner">
				<strong>{{
					record.practitioner_name || record.owner || __("Care team")
				}}</strong
				><span v-if="record.department" class="ph-department"
					>· {{ record.department }}</span
				>
			</div>

			<template v-if="observation.has_component">
				<div class="ph-observation-title">
					<div>
						<h3>{{ observation.label }}</h3>
						<p v-if="rows.length">{{ subtitle }}</p>
						<p v-else>{{ __("No results recorded yet") }}</p>
					</div>
					<div class="ph-flag-counts">
						<ResultFlag
							v-for="row in counts"
							:key="row.flag"
							:flag="row.flag"
							:count="row.count"
						/>
						<span v-if="pending" class="ph-flag is-pending">{{
							__("{0} Pending", [pending])
						}}</span>
					</div>
				</div>
				<ul v-if="!expanded && abnormal.length" class="ph-result-pills">
					<li v-for="row in abnormal.slice(0, pillLimit)" :key="row.name">
						<span>{{ row.label }}</span>
						<ResultValue :row="row" />
						<ResultFlag :flag="row.flag" :text="row.flag_text" />
					</li>
					<li v-if="abnormal.length > pillLimit" class="is-more">
						{{ __("+{0} more", [abnormal.length - pillLimit]) }}
					</li>
				</ul>
			</template>
			<template v-else>
				<div class="ph-single-result">
					<div class="ph-single-name">
						<h3>{{ observation.label }}</h3>
						<span
							v-if="observation.status !== 'Approved'"
							class="ph-result-status"
							>{{ __(observation.status) }}</span
						>
					</div>
					<ResultValue :row="observation" />
					<ResultRange v-if="observation.range.text" :row="observation" />
					<ResultFlag
						v-if="observation.flag"
						:flag="observation.flag"
						:text="observation.flag_text"
					/>
					<span v-if="observation.previous" class="ph-single-previous"
						>{{ __("Prev") }} <PreviousResult :row="observation" show-date
					/></span>
				</div>
				<p v-if="plainText(observation.note)" class="ph-result-note">
					{{ __("Note") }}: {{ plainText(observation.note) }}
				</p>
			</template>

			<section
				v-if="expanded"
				class="ph-observation-details"
				:aria-label="__('Observation results')"
			>
				<dl class="ph-sample-strip">
					<div v-if="observation.sample || observation.sample_details">
						<dt>{{ __("Sample") }}</dt>
						<dd>
							{{ observation.sample }}
							<small
								v-if="observation.sample_details"
								:title="observation.sample_details"
								>{{ observation.sample_details }}</small
							>
						</dd>
					</div>
					<div v-if="observation.collected_on">
						<dt>{{ __("Collected") }}</dt>
						<dd>{{ formatTime(observation.collected_on) }}</dd>
					</div>
					<div v-if="observation.result_date">
						<dt>{{ __("Result date") }}</dt>
						<dd>{{ formatTime(observation.result_date) }}</dd>
					</div>
					<div>
						<dt>{{ __("Status") }}</dt>
						<dd>
							{{ __(observation.status)
							}}<template v-if="observation.approved_by">
								· {{ observation.approved_by }}</template
							>
						</dd>
					</div>
				</dl>
				<template v-if="observation.has_component">
					<div class="ph-results-toolbar">
						<div
							v-if="abnormal.length"
							class="ph-segmented"
							role="group"
							:aria-label="__('Filter results')"
						>
							<button
								type="button"
								:aria-pressed="!onlyAbnormal"
								@click="onlyAbnormal = false"
							>
								{{ __("All ({0})", [rows.length]) }}
							</button>
							<button
								type="button"
								:aria-pressed="onlyAbnormal"
								@click="onlyAbnormal = true"
							>
								{{ __("Abnormal only ({0})", [abnormal.length]) }}
							</button>
						</div>
						<span v-if="onlyAbnormal && hidden">{{
							hidden === 1
								? __("1 other result hidden")
								: __("{0} other results hidden", [hidden])
						}}</span>
						<span v-if="observation.previous_date" class="ph-previous-date"
							>{{ __("Previous") }}:
							{{
								moment(observation.previous_date).format("DD MMM YYYY")
							}}</span
						>
					</div>
					<p v-if="plainText(observation.note)" class="ph-result-note">
						{{ __("Note") }}: {{ plainText(observation.note) }}
					</p>
					<ObservationPanel
						:panel="visible"
						:previous-date="observation.previous_date"
						:filtered="onlyAbnormal"
					/>
				</template>
				<template v-else>
					<dl v-if="!isNarrative(observation)" class="ph-single-details">
						<div v-if="observation.range.all || observation.range.text">
							<dt>{{ __("Reference ranges") }}</dt>
							<dd>
								{{ observation.range.all || observation.range.text }}
							</dd>
						</div>
						<div v-if="observation.flag_text">
							<dt>{{ __("Reference band") }}</dt>
							<dd>{{ observation.flag_text }}</dd>
						</div>
						<div>
							<dt>{{ __("Previous") }}</dt>
							<dd><PreviousResult :row="observation" show-date /></dd>
						</div>
						<div>
							<dt>{{ __("Method") }}</dt>
							<dd>{{ observation.method || "—" }}</dd>
						</div>
					</dl>
					<RecordBody v-else :markup="observation.result" />
					<div
						v-if="plainText(observation.interpretation)"
						class="ph-interpretation"
					>
						<h5>{{ __("Result interpretation") }}</h5>
						<RecordBody :markup="observation.interpretation" />
					</div>
				</template>
			</section>

			<footer class="ph-record-actions">
				<button
					v-if="expandable"
					type="button"
					class="ph-toggle-record"
					:class="{ 'is-expanded': expanded }"
					:aria-expanded="expanded"
					@click="expanded = !expanded"
				>
					<span>{{ toggleLabel }}</span
					><svg
						class="ph-toggle-chevron"
						viewBox="0 0 20 20"
						aria-hidden="true"
					>
						<path
							d="m5 7.5 5 5 5-5"
							fill="none"
							stroke="currentColor"
							stroke-width="2"
							stroke-linecap="round"
							stroke-linejoin="round"
						/>
					</svg></button
				><OpenDocumentButton @click="openDocument" />
			</footer>
		</div>
	</article>
</template>
