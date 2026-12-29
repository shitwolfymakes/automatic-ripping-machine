import { describe, expect, it } from 'vitest';
import { buildDeploymentReport, shortCommit, versionLabel } from '../deployment-report';
import type { DiagnosticsServiceView, SystemDiagnosticsResponse, SystemEnvironmentResponse } from '$lib/types/api.gen';

const now = new Date('2026-11-20T12:00:00Z');

function makeEnv(tokenSet = true): SystemEnvironmentResponse {
	return {
		version: 'v3.1.0',
		summary: { host_paths_set: true, transcode_capable: true, gpus: ['nvidia'] },
		groups: [
			{
				name: 'Paths',
				vars: [{ key: 'RAW_ROOT', value: '/raw', secret: false, is_set: false, source: 'default' }]
			},
			{ name: 'Logging', vars: [{ key: 'LOG_LEVEL', value: 'info', secret: false, is_set: true, source: 'env' }] },
			{
				name: 'Security',
				vars: [
					{
						key: 'ARM_SERVICE_TOKEN',
						value: null,
						secret: true,
						is_set: tokenSet,
						source: 'env'
					}
				]
			},
			{
				name: 'Transcoding',
				vars: [
					{
						key: 'MAX_PARALLEL_TRANSCODES',
						value: '2',
						secret: false,
						is_set: true,
						source: 'env',
						effective: { value: '4', setting_key: 'max_parallel_transcodes', tab: 'Transcoding' }
					},
					{
						key: 'ARM_GPUS',
						value: 'all',
						secret: false,
						is_set: false,
						source: 'default',
						effective: { value: 'nvidia', setting_key: 'gpus', tab: 'Transcoding' }
					}
				]
			}
		],
		containers: [
			{
				kind: 'ripper',
				label: 'Pioneer BDR',
				state: 'enrolled, online',
				image: 'arm-ripper:3.1',
				network: 'arm',
				docker_host: null,
				mounts: [{ host: '/mnt/raw', container: '/raw', mode: 'rw' }],
				devices: ['/dev/sr0'],
				env: [
					{ key: 'LOG_LEVEL', value: 'debug', secret: false },
					{ key: 'TOKEN', value: null, secret: true }
				]
			},
			{
				kind: 'transcode',
				label: 'job 7',
				state: null,
				image: 'arm-transcoder:3.1',
				network: null,
				docker_host: 'tcp://gpu:2375',
				mounts: [],
				devices: [],
				env: []
			}
		]
	};
}

const health: SystemDiagnosticsResponse = {
	status: 'warning',
	checks: [
		{ name: 'config', status: 'ok' },
		{ name: 'makemkv_key', status: 'error', detail: 'key expired' }
	],
	paths: []
};

const logLevels: DiagnosticsServiceView[] = [{ name: 'arm-ripper', log_level: 'debug' }];

describe('buildDeploymentReport', () => {
	it('opens with the sharing notice, then version and timestamp', () => {
		const [notice, blank, heading] = buildDeploymentReport(makeEnv(), null, [], now).split('\n');
		expect(notice).toBe(
			'> Review this report before you share it publicly: it shows host paths, usernames, hostnames, LAN addresses, drive serials and file names. Edit out anything you do not want to share.'
		);
		expect(blank).toBe('');
		expect(heading).toBe('## ARM deployment report | v3.1.0 | 2026-11-20T12:00:00.000Z');
	});

	it('names the commit beside the version in the heading', () => {
		const heading = buildDeploymentReport({ ...makeEnv(), commit: '43506aa25c1d' }, null, [], now).split('\n')[2];
		expect(heading).toBe('## ARM deployment report | v3.1.0 (43506aa25c1d) | 2026-11-20T12:00:00.000Z');
	});

	it('renders a summary', () => {
		const md = buildDeploymentReport(makeEnv(), null, [], now);
		expect(md).toContain('**Summary**');
		expect(md).toContain('- Transcode capable: yes');
		expect(md).toContain('- GPUs: nvidia');
	});

	it('one ### section per group, KEY=value lines in a code block, defaults marked', () => {
		const md = buildDeploymentReport(makeEnv(), null, [], now);
		expect(md).toContain('### Paths\n```\nRAW_ROOT=/raw  (default)\n');
		expect(md).toContain('### Security');
	});

	it('secrets render as set / not set', () => {
		expect(buildDeploymentReport(makeEnv(), null, [], now)).toContain('ARM_SERVICE_TOKEN=<set>');
		expect(buildDeploymentReport(makeEnv(false), null, [], now)).toContain('ARM_SERVICE_TOKEN=<not set>');
	});

	it('seed-only vars show the value in use', () => {
		const md = buildDeploymentReport(makeEnv(), null, [], now);
		expect(md).toContain('MAX_PARALLEL_TRANSCODES=2  | in use: 4 (Settings > Transcoding)');
		expect(md).toContain('ARM_GPUS=all  (default)  | in use: nvidia (Settings > Transcoding)');
	});

	it('containers render as <details> with image, mounts, devices, env', () => {
		const md = buildDeploymentReport(makeEnv(), null, [], now);
		expect(md).toMatch(/<details><summary>ripper: Pioneer BDR \(enrolled, online\)<\/summary>/);
		expect(md).toContain('image: arm-ripper:3.1');
		expect(md).toContain('/mnt/raw -> /raw (rw)');
		expect(md).toContain('/dev/sr0');
		expect(md).toContain('LOG_LEVEL=debug');
		expect(md).toContain('TOKEN=<secret>');
		expect(md).toContain('<details><summary>transcode: job 7</summary>');
		expect(md).toContain('docker host: tcp://gpu:2375');
		expect(md).toContain('</details>');
	});

	it('health renders pass/fail list; omitted section when health is null', () => {
		const md = buildDeploymentReport(makeEnv(), health, [], now);
		expect(md).toContain('### Health');
		expect(md).toContain('- PASS Configuration');
		expect(md).toContain('- FAIL MakeMKV key: ` key expired `');
		expect(buildDeploymentReport(makeEnv(), null, [], now)).not.toContain('### Health');
	});

	it('log levels appear under an existing Logging group after a blank line', () => {
		const md = buildDeploymentReport(makeEnv(), null, logLevels, now);
		expect(md).toContain('### Logging\n```\nLOG_LEVEL=info\n```\n\n- arm-ripper: debug');
		expect(md.match(/### Logging/g)).toHaveLength(1);
	});

	it('appends a Logging section when no Logging group exists', () => {
		const env = makeEnv();
		env.groups = env.groups.filter((g) => g.name !== 'Logging');
		const md = buildDeploymentReport(env, null, logLevels, now);
		expect(md).toContain('### Logging\n\n- arm-ripper: debug');
	});

	it('leaves a blank line after </summary>', () => {
		expect(buildDeploymentReport(makeEnv(), null, [], now)).toContain('</summary>\n\n```');
	});

	it('values with backticks or newlines cannot break the fence or the line', () => {
		const env = makeEnv();
		env.groups[0].vars[0].value = 'a\n```\n## injected';
		env.containers[0].env[0].value = 'x\r\n```` y';
		const md = buildDeploymentReport(env, null, [], now);
		expect(md).toContain('RAW_ROOT=a\\n```\\n## injected  (default)');
		expect(md).toContain('### Paths\n````\nRAW_ROOT=');
		expect(md).toContain('`````\nimage: arm-ripper:3.1');
		expect(md).not.toContain('\n## injected');
	});

	it('escapes HTML in the container summary', () => {
		const env = makeEnv();
		env.containers[0].label = 'a</summary><b>&';
		const md = buildDeploymentReport(env, null, [], now);
		expect(md).toContain('ripper: a&lt;/summary&gt;&lt;b&gt;&amp; (enrolled, online)</summary>');
	});

	it('collapses newlines in health details', () => {
		const h: SystemDiagnosticsResponse = {
			status: 'error',
			checks: [{ name: 'config', status: 'error', detail: 'line1\nline2' }],
			paths: []
		};
		expect(buildDeploymentReport(makeEnv(), h, [], now)).toContain('- FAIL Configuration: ` line1\\nline2 `');
	});

	it('wraps health details in inline code so Markdown specials stay literal', () => {
		const h: SystemDiagnosticsResponse = {
			status: 'error',
			checks: [{ name: 'config', status: 'error', detail: '*bold* [x](http://e) `tick`' }],
			paths: []
		};
		expect(buildDeploymentReport(makeEnv(), h, [], now)).toContain(
			'- FAIL Configuration: `` *bold* [x](http://e) `tick` ``'
		);
	});

	it('summarises unknown and false flags, no GPUs and no containers', () => {
		const env = {
			...makeEnv(),
			summary: { host_paths_set: null, transcode_capable: false, gpus: [] },
			containers: []
		};
		const out = buildDeploymentReport(env, null, [], now);
		expect(out).toContain('- Host paths set: unknown');
		expect(out).toContain('- Transcode capable: no');
		expect(out).toContain('- GPUs: none');
		expect(out).not.toContain('### Containers');
	});

	it('lists storage paths as PASS when writable and FAIL with the reason otherwise', () => {
		const h: SystemDiagnosticsResponse = {
			status: 'error',
			checks: [],
			paths: [
				{ name: 'Raw', path: '/raw', exists: true, writable: true },
				{ name: 'Media', path: '/media', exists: false, writable: false }
			]
		};
		const out = buildDeploymentReport(makeEnv(), h, [], now);
		expect(out).toContain('- PASS Raw: /raw');
		expect(out).toContain('- FAIL Media: /media, ` missing `');
	});

	it('renders a public var or container env entry with no value as empty', () => {
		const env = makeEnv();
		env.groups[0].vars.push({ key: 'EMPTY_VAR', value: null, secret: false, is_set: false, source: 'env' });
		env.containers[0].env.push({ key: 'EMPTY_ENV', value: null, secret: false });
		const out = buildDeploymentReport(env, null, [], now);
		expect(out).toContain('EMPTY_VAR=\n');
		expect(out).toContain('  EMPTY_ENV=\n');
	});
});

describe('versionLabel', () => {
	it('is the version alone when the build recorded no commit', () => {
		expect(versionLabel('3.1.0', null)).toBe('3.1.0');
		expect(versionLabel('3.1.0', undefined)).toBe('3.1.0');
	});

	it('names a short commit as given, dirty marker included', () => {
		expect(versionLabel('3.1.0', '43506aa25c1d')).toBe('3.1.0 (43506aa25c1d)');
		expect(versionLabel('3.1.0', '43506aa25c1d-dirty')).toBe('3.1.0 (43506aa25c1d-dirty)');
	});

	it('shortens a full commit hash to 12 characters', () => {
		expect(versionLabel('3.1.0', '43506aa25c1d5e0f9a8b7c6d5e4f3a2b1c0d9e8f')).toBe('3.1.0 (43506aa25c1d)');
	});
});

describe('shortCommit', () => {
	it('shortens a full hash, keeps a short one as given, and is null without one', () => {
		expect(shortCommit('43506aa25c1d5e0f9a8b7c6d5e4f3a2b1c0d9e8f')).toBe('43506aa25c1d');
		expect(shortCommit('43506aa25c1d'.padEnd(64, 'e'))).toBe('43506aa25c1d');
		expect(shortCommit('43506aa25c1d'.padEnd(50, 'e'))).toBe('43506aa25c1d'.padEnd(50, 'e'));
		expect(shortCommit('43506aa25c1d-dirty')).toBe('43506aa25c1d-dirty');
		expect(shortCommit(null)).toBeNull();
		expect(shortCommit('')).toBeNull();
	});
});
