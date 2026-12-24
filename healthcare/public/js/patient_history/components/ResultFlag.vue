<script setup>
defineProps({ flag: String, text: String, count: Number });
const labels = {
	high: __("High"),
	low: __("Low"),
	borderline: __("Borderline"),
	abnormal: __("Abnormal"),
	normal: __("Normal"),
};
const arrows = { high: "↑", low: "↓" };
</script>
<template>
	<span class="ph-flag" :class="`is-${flag}`" :title="text || null"
		><span v-if="arrows[flag]" aria-hidden="true">{{ arrows[flag] }}</span
		><span v-if="count">{{ count }}</span
		>{{ labels[flag] }}</span
	>
</template>
