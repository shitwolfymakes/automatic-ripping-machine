import { describe, it, expect } from 'vitest';
import { ALERT_ICON } from '../alert';

describe('ALERT_ICON', () => {
	it('names the icon a notice draws for each tone', () => {
		expect(ALERT_ICON).toEqual({ info: 'info', warning: 'warning', danger: 'stop-octagon', success: 'check-circle' });
	});
});
