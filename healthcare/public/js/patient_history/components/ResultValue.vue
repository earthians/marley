<script setup>
import { hasResult, isAttachment, isNarrative, plainText } from "../utils/observation";
defineProps({ row: { type: Object, required: true } });
</script>
<template>
	<span v-if="!hasResult(row)" class="ph-result-pending">{{ __("Pending") }}</span>
	<a
		v-else-if="isAttachment(row)"
		:href="row.result"
		target="_blank"
		rel="noopener noreferrer"
		>{{ __("View attachment") }}</a
	>
	<span v-else-if="isNarrative(row)" class="ph-result-pending">{{
		__("See report")
	}}</span>
	<span v-else class="ph-result" :class="`is-${row.flag}`"
		><strong>{{ plainText(row.result) }}</strong
		><small v-if="row.unit">{{ row.unit }}</small></span
	>
</template>
