// Labels for the encoder kinds a GPU probe reports, and the per-encoder failures
// it records. Encoder ids look like `nvenc_h265_10bit`; kinds like `h265_10`.

const REASON_LIMIT = 120;

export interface ProbeFailure {
	id: string;
	label: string;
	reason: string;
	/** False when the GPU simply has no such encoder: worth a note, not an error. */
	isFault: boolean;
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

// ffmpeg's wording when the driver offers no encoder for the codec.
const NO_ENCODER = /No usable encoding (entrypoint|profile) found/;
// A line ffmpeg's VAAPI encoder wrote itself: `[av1_vaapi @ 0x5f82] <message>`.
const VAAPI_ENCODER_LINE = /^\[\w+_vaapi @ \w+\] /;

/** The part of a probe's output that says why the encoder failed. The VAAPI encoder states the cause
 *  before the errors that follow from it; HandBrake's deciding line is its last. */
function failureReason(output: string): string {
	if (NO_ENCODER.test(output)) return 'not supported by this GPU';
	const lines = output.split('|').flatMap((line) => line.trim() || []);
	const cause = lines.find((line) => VAAPI_ENCODER_LINE.test(line)) ?? lines.at(-1) ?? '';
	return cause.replace(VAAPI_ENCODER_LINE, '').slice(0, REASON_LIMIT);
}

/** The failed encoders of a probe, sorted by id, each with why it failed. */
export function probeFailures(errors: Record<string, string>): ProbeFailure[] {
	return Object.keys(errors)
		.sort()
		.map((id) => ({
			id,
			label: encoderKindLabel(encoderIdKind(id)),
			reason: failureReason(errors[id]),
			isFault: !id.endsWith('_10bit') && !NO_ENCODER.test(errors[id])
		}));
}
