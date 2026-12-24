<script setup>
defineEmits(["click"]);
</script>
<template>
	<button
		type="button"
		class="btn btn-default btn-xs ph-open-document"
		:title="__('Open Document')"
		:aria-label="__('Open Document')"
		@click="$emit('click')"
	>
		<svg viewBox="0 0 24 24" aria-hidden="true">
			<path
				d="M7 7h10v10M7 17 17 7"
				fill="none"
				stroke="currentColor"
				stroke-width="2"
				stroke-linecap="round"
				stroke-linejoin="round"
			/>
		</svg>
	</button>
</template>
