import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { dirname, join } from 'node:path';
import { describe, it, expect } from 'vitest';
import { buildMaterialPaths, renderModule } from '../../../../../scripts/gen-material-pack';
import { MATERIAL_PATHS, MATERIAL_SYMBOLS_VERSION } from '../material-paths.gen';
import materialNames from '../material-names.json';

const require = createRequire(import.meta.url);
const pkgDir = dirname(require.resolve('@material-symbols/svg-400/package.json'));
const readSvgFromNodeModules = (file: string) => readFileSync(join(pkgDir, file), 'utf8');

describe('material-paths.gen.ts', () => {
	it('matches what the generator builds from the installed package', () => {
		expect(buildMaterialPaths(readSvgFromNodeModules, materialNames)).toEqual(MATERIAL_PATHS);
	});

	it('records the installed package version', () => {
		const pkg = JSON.parse(readFileSync(join(pkgDir, 'package.json'), 'utf8'));
		expect(MATERIAL_SYMBOLS_VERSION).toBe(pkg.version);
		expect(MATERIAL_SYMBOLS_VERSION).toBe('0.51.0');
	});

	it('holds path data per name, with a filled form only where asked for', () => {
		expect(MATERIAL_PATHS.check.outline.startsWith('M378-246')).toBe(true);
		expect(MATERIAL_PATHS.check.filled).toBeUndefined();
		expect(MATERIAL_PATHS.warning.filled).toBeDefined();
	});
});

describe('buildMaterialPaths', () => {
	const svgs: Record<string, string> = {
		'outlined/check.svg': '<svg viewBox="0 -960 960 960"><path d="M1 1"/></svg>',
		'outlined/warning.svg': '<svg viewBox="0 -960 960 960"><path d="M2 2"/></svg>',
		'outlined/warning-fill.svg': '<svg viewBox="0 -960 960 960"><path d="M3 3"/></svg>',
		'outlined/priority_high.svg': '<svg viewBox="0 -960 960 960"><path d="M4 4"/></svg>'
	};
	const readSvg = (file: string) => svgs[file];
	const mapping = {
		warning: { symbol: 'warning', filled: true },
		check: { symbol: 'check' },
		'alert-mark': { symbol: 'priority_high' }
	};

	it('reads the outline, and the filled form where the mapping asks, sorted by name', () => {
		expect(Object.entries(buildMaterialPaths(readSvg, mapping))).toEqual([
			['alert-mark', { outline: 'M4 4' }],
			['check', { outline: 'M1 1' }],
			['warning', { outline: 'M2 2', filled: 'M3 3' }]
		]);
	});

	it('quotes a key only when it is not a plain word', () => {
		const out = renderModule(buildMaterialPaths(readSvg, mapping), '9.9.9');
		expect(out).toContain("\n\t'alert-mark': {");
		expect(out).toContain('\n\tcheck: {');
	});

	it('renders a module naming the package version and a filled line only where drawn', () => {
		const out = renderModule(buildMaterialPaths(readSvg, mapping), '9.9.9');
		expect(out).toContain('export const MATERIAL_PATHS');
		expect(out).toContain("export const MATERIAL_SYMBOLS_VERSION = '9.9.9';");
		expect(out.match(/filled:/g)).toHaveLength(1);
		expect(out.endsWith('\n')).toBe(true);
	});
});

describe('buildMaterialPaths on a file with no path', () => {
	it('names the file in the error', () => {
		expect(() => buildMaterialPaths(() => '<svg></svg>', { check: { symbol: 'check' } })).toThrow(
			'outlined/check.svg: no path data'
		);
	});
});
