<script lang="ts">
	// One family of titles hanging off a kept row, as one line: what the titles are and why they are
	// left out. A versions family carries its `set`, the input VersionSetChoice takes.
	import { familyHeading } from '$lib/jobs/title-class';
	import { familyAnchor, type TitleFamily } from '$lib/jobs/title-groups';

	interface Props {
		family: TitleFamily;
	}
	let { family }: Props = $props();

	let heading = $derived(familyHeading(family));
</script>

<div class="panel-section" id={familyAnchor(family)} data-testid="title-family" data-kind={family.kind}>
	<span class="review-tracks-table-title">{heading.title}</span>
	<span class="review-tracks-table-muted">{heading.reason}</span>
</div>
