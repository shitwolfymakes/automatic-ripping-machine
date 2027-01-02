/** The sidebar's CPU temperature mark: warm from 70 degrees, hot from 85, nothing below. */
export function cpuHeat(celsius: number): 'warm' | 'hot' | null {
	if (celsius >= 85) return 'hot';
	if (celsius >= 70) return 'warm';
	return null;
}
