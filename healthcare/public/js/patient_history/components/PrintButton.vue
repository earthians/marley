<script setup>
const props = defineProps({
	target: { type: Object, default: null },
	disabled: Boolean,
});
const icon = window.frappe?.utils?.icon
	? window.frappe.utils.icon("printer", "sm")
	: "";
function print() {
	if (!props.disabled) window.print();
}
</script>
<template>
	<Teleport v-if="target" :to="target">
		<button
			type="button"
			class="btn btn-default btn-sm ph-print-button"
			:disabled="disabled"
			:title="__('Print')"
			@click="print"
		>
			<span v-if="icon" class="ph-print-icon" v-html="icon"></span>
			<span>{{ __("Print") }}</span>
		</button>
	</Teleport>
	<button
		v-else
		type="button"
		class="btn btn-default btn-sm ph-print-button ph-print-button-inline"
		:disabled="disabled"
		@click="print"
	>
		<span v-if="icon" class="ph-print-icon" v-html="icon"></span>
		<span>{{ __("Print") }}</span>
	</button>
</template>
