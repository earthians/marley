<script setup>
import { plainText } from "../utils/observation";
defineProps({ row: { type: Object, required: true }, showDate: Boolean });
const changes = {
	up: { arrow: "▲", label: __("Increased since") },
	down: { arrow: "▼", label: __("Decreased since") },
	same: { arrow: "=", label: __("Unchanged since") },
};
</script>
<template>
	<span v-if="row.previous" class="ph-previous"
		><span
			>{{ plainText(row.previous.result)
			}}<template v-if="row.previous.unit !== row.unit">
				{{ row.previous.unit }}</template
			></span
		><span
			v-if="row.previous.change"
			class="ph-previous-change"
			role="img"
			:title="changes[row.previous.change].label"
			:aria-label="changes[row.previous.change].label"
			>{{ changes[row.previous.change].arrow }}</span
		><small v-if="showDate">{{
			moment(row.previous.date).format("DD MMM YYYY")
		}}</small></span
	><span v-else class="ph-empty-value">—</span>
</template>
