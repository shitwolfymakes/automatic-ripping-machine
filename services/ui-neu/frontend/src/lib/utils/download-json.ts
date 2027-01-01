/** Offer `data` to the user as a JSON file download. */
export function downloadJson(fileName: string, data: unknown): void {
	const url = URL.createObjectURL(new Blob([`${JSON.stringify(data, null, 2)}\n`], { type: 'application/json' }));
	const link = document.createElement('a');
	link.href = url;
	link.download = fileName;
	link.click();
	URL.revokeObjectURL(url);
}
