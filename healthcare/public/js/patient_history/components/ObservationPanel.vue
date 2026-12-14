<script setup>
import { computed } from "vue";
import RecordBody from "./RecordBody.vue";
import PreviousResult from "./PreviousResult.vue";
import ResultFlag from "./ResultFlag.vue";
import ResultRange from "./ResultRange.vue";
import ResultValue from "./ResultValue.vue";
import { isNarrative, panels, plainText, tests } from "../utils/observation";

const props = defineProps({
	panel: { type: Object, required: true },
	parentLabel: String,
	previousDate: String,
	filtered: Boolean,
});
const rows = computed(() => tests(props.panel));
function isOtherDay(row) {
	return (
		row.previous &&
		!moment(row.previous.date).isSame(moment(props.previousDate), "day")
	);
}
</script>
<template>
	<section class="ph-panel">
		<header class="ph-panel-heading">
			<span v-if="parentLabel" class="ph-panel-connector" aria-hidden="true"
				>└</span
			>
			<h4>{{ panel.label }}</h4>
			<span class="ph-panel-tag"
				>{{ __("Level {0}", [panel.level]) }}
				<template v-if="parentLabel">
					· {{ __("component of {0}", [parentLabel]) }}</template
				><template v-if="rows.length">
					·
					{{
						filtered
							? __("{0} abnormal", [rows.length])
							: rows.length === 1
							  ? __("1 test")
							  : __("{0} tests", [rows.length])
					}}</template
				></span
			>
		</header>
		<table v-if="rows.length" class="ph-results">
			<thead>
				<tr>
					<th class="ph-col-test">{{ __("Test") }}</th>
					<th class="ph-col-result">{{ __("Result") }}</th>
					<th class="ph-col-range">{{ __("Reference range") }}</th>
					<th class="ph-col-flag">{{ __("Flag") }}</th>
					<th class="ph-col-previous">{{ __("Previous") }}</th>
					<th class="ph-col-method">{{ __("Method") }}</th>
				</tr>
			</thead>
			<tbody v-for="row in rows" :key="row.name">
				<tr>
					<td class="ph-col-test">
						<strong>{{ row.label }}</strong>
						<span
							v-if="row.status !== 'Approved'"
							class="ph-result-status"
							>{{ __(row.status) }}</span
						>
						<p v-if="plainText(row.note)" class="ph-result-note">
							{{ __("Note") }}: {{ plainText(row.note) }}
						</p>
						<p v-if="plainText(row.interpretation)" class="ph-result-note">
							{{ __("Interpretation") }}:
							{{ plainText(row.interpretation) }}
						</p>
					</td>
					<td :data-label="__('Result')"><ResultValue :row="row" /></td>
					<td :data-label="__('Reference range')">
						<ResultRange :row="row" />
					</td>
					<td :data-label="__('Flag')">
						<ResultFlag
							v-if="row.flag"
							:flag="row.flag"
							:text="row.flag_text"
						/>
						<span v-else class="ph-empty-value">—</span>
					</td>
					<td :data-label="__('Previous')">
						<PreviousResult
							:row="row"
							:show-date="Boolean(isOtherDay(row))"
						/>
					</td>
					<td :data-label="__('Method')">
						<span v-if="row.method">{{ row.method }}</span>
						<span v-else class="ph-empty-value">—</span>
					</td>
				</tr>
				<tr v-if="isNarrative(row)" class="ph-result-report">
					<td colspan="6"><RecordBody :markup="row.result" /></td>
				</tr>
			</tbody>
		</table>
		<div v-if="parentLabel && plainText(panel.note)" class="ph-result-note">
			{{ __("Note") }}: {{ plainText(panel.note) }}
		</div>
		<div v-if="panels(panel).length" class="ph-panel-children">
			<ObservationPanel
				v-for="child in panels(panel)"
				:key="child.name"
				:panel="child"
				:parent-label="panel.label"
				:previous-date="previousDate"
				:filtered="filtered"
			/>
		</div>
		<div v-if="plainText(panel.interpretation)" class="ph-interpretation">
			<h5>{{ __("Result interpretation") }}</h5>
			<RecordBody :markup="panel.interpretation" />
		</div>
	</section>
</template>
