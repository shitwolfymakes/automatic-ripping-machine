// Labels for the encoder kinds a GPU probe reports, and the per-encoder failures
// it records. Encoder ids look like `nvenc_h265_10bit`; kinds like `h265_10`.

const REASON_LIMIT = 120;

export interface ProbeFailure {
	id: string;
	label: string;
	reason: string;
}

/** `h265` reads "H265"; the 10-bit kind `h265_10` reads "H265 10-bit". */
export function encoderKindLabel(kind: string): string {
	return kind.endsWith('_10') ? `${kind.slice(0, -3).toUpperCase()} 10-bit` : kind.toUpperCase();
}

/** The kind of an encoder id: the vendor prefix dropped, `_10bit` shortened to `_10`. */
export function encoderIdKind(encoderId: string): string {
	const kind = encoderId.slice(encoderId.indexOf('_') + 1);
	return kind.endsWith('_10bit') ? kind.slice(0, -3) : kind;
}

/** The failed encoders of a probe, sorted by id, each with the last segment of its reason. */
export function probeFailures(errors: Record<string, string>): ProbeFailure[] {
	return Object.keys(errors)
		.sort()
		.map((id) => ({
			id,
			label: encoderKindLabel(encoderIdKind(id)),
			reason: (errors[id].split(' | ').pop() ?? '').slice(0, REASON_LIMIT)
		}));
}
