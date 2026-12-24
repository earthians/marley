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
		<svg viewBox="0 0 20 20" aria-hidden="true">
			<path
				d="M11.5 3.5h5v5M16.5 3.5 9 11M14 11.5v4a1 1 0 0 1-1 1H4.5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h4"
				fill="none"
				stroke="currentColor"
				stroke-width="1.6"
				stroke-linecap="round"
				stroke-linejoin="round"
			/>
		</svg>
	</button>
</template>
