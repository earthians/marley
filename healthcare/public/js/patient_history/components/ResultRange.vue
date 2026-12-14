<script setup>
import { computed } from "vue";
import { rangeBar } from "../utils/observation";
const props = defineProps({ row: { type: Object, required: true } });
const bar = computed(() => rangeBar(props.row));
</script>
<template>
	<div class="ph-range" :title="row.range.all || null">
		<span class="ph-range-text">{{ row.range.text || "—" }}</span>
		<span v-if="bar" class="ph-range-bar" aria-hidden="true"
			><i :style="{ left: `${bar.from}%`, width: `${bar.width}%` }"></i
			><b :class="`is-${row.flag}`" :style="{ left: `${bar.value}%` }"></b
		></span>
	</div>
</template>
