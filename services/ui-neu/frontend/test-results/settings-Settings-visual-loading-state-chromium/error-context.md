# Instructions

- Following Playwright test failed.
- Explain why, be concise, respect Playwright best practices.
- Provide a snippet of code with the fix, if possible.

# Test info

- Name: settings.spec.ts >> Settings visual >> loading state
- Location: tests/visual/settings.spec.ts:4:2

# Error details

```
TimeoutError: page.waitForSelector: Timeout 3000ms exceeded.
Call log:
  - waiting for locator('[aria-busy="true"]') to be visible

```

# Page snapshot

```yaml
- generic [ref=e2]:
  - generic [ref=e3]:
    - complementary [ref=e4]:
      - generic [ref=e5]:
        - img "ARM" [ref=e7]
        - separator [ref=e8]
        - navigation [ref=e9]:
          - link "Dashboard" [ref=e10] [cursor=pointer]:
            - /url: /
            - img [ref=e11]
            - text: Dashboard
          - link "Notifications" [ref=e13] [cursor=pointer]:
            - /url: /notifications
            - img [ref=e14]
            - text: Notifications
          - link "Logs" [ref=e16] [cursor=pointer]:
            - /url: /logs
            - img [ref=e17]
            - text: Logs
          - link "Files" [ref=e19] [cursor=pointer]:
            - /url: /files
            - img [ref=e20]
            - text: Files
          - link "Transcoder" [ref=e22] [cursor=pointer]:
            - /url: /transcoder
            - img [ref=e23]
            - text: Transcoder
          - link "Help" [ref=e30] [cursor=pointer]:
            - /url: /help
            - img [ref=e31]
            - text: Help
    - generic [ref=e33]:
      - banner [ref=e34]:
        - generic [ref=e35]:
          - generic [ref=e36]:
            - generic [ref=e39]: ARM
            - generic [ref=e42]: DB
            - link "Transcode" [ref=e43] [cursor=pointer]:
              - /url: /transcoder
              - generic [ref=e45]: Transcode
            - generic "MakeMKV key not checked yet" [ref=e46]:
              - generic [ref=e48]: Key
          - generic [ref=e51]: "-- drives"
        - generic [ref=e52]:
          - button "Login" [ref=e53] [cursor=pointer]
          - button "Switch theme" [ref=e54] [cursor=pointer]:
            - img [ref=e55]
      - main [ref=e57]:
        - status [ref=e58]:
          - img [ref=e59]
          - generic [ref=e61]:
            - paragraph [ref=e62]: Live updates unavailable
            - generic [ref=e63]: The live connection to the server keeps failing, so rip progress and events will not refresh until it recovers. Reconnecting in the background; pages still load current data when opened. If this persists behind a reverse proxy, add its origin to ARM_ALLOWED_ORIGINS.
        - generic [ref=e65]:
          - heading "Dashboard" [level=1] [ref=e67]
          - generic [ref=e68]:
            - generic [ref=e71]:
              - img [ref=e72]
              - paragraph [ref=e74]: No active rips or transcodes
              - paragraph [ref=e75]: Insert a disc to get started - 0 drives online, ARM offline, transcoder offline
            - generic [ref=e76]:
              - generic [ref=e77]:
                - heading "All Jobs" [level=2] [ref=e78]
                - generic [ref=e79]: 0 jobs
                - combobox [ref=e80]:
                  - option "All Status" [selected]
                  - option "Created"
                  - option "Awaiting ID"
                  - 'option "Ready: review"'
                  - option "Identified"
                  - option "Ripping"
                  - option "Ripped"
                  - option "Ripped (partial)"
                  - option "Ripped (awaiting ID)"
                  - option "Abandoned"
                  - option "Failed"
                - generic [ref=e81]:
                  - button "Cards" [pressed] [ref=e82] [cursor=pointer]
                  - button "Table" [ref=e83] [cursor=pointer]
              - paragraph [ref=e86]: "Failed to load: API 502: Bad Gateway"
              - paragraph [ref=e89]: Showing 0-0 of 0
  - generic [ref=e90]:
    - generic [ref=e91]:
      - generic [ref=e92]: CPU
      - generic [ref=e95]: 0%
    - generic [ref=e97]:
      - generic [ref=e98]: Mem
      - generic [ref=e101]: 0 / 0 GB
  - generic [ref=e102]: ARM - Dashboard
```

# Test source

```ts
  1  | import { test, expect } from '@playwright/test';
  2  | 
  3  | test.describe('Settings visual', () => {
  4  | 	test('loading state', async ({ page }) => {
  5  | 		let resolve: (v: unknown) => void = () => {};
  6  | 		await page.route('**/api/settings', (route) => {
  7  | 			new Promise((r) => {
  8  | 				resolve = r;
  9  | 			}).then(() =>
  10 | 				route.fulfill({
  11 | 					status: 200,
  12 | 					contentType: 'application/json',
  13 | 					body: JSON.stringify({
  14 | 						arm_config: {},
  15 | 						arm_metadata: null,
  16 | 						naming_variables: null,
  17 | 						transcoder_config: null,
  18 | 						transcoder_gpu_support: null,
  19 | 						transcoder_auth_status: null,
  20 | 						gpu_support: null
  21 | 					})
  22 | 				})
  23 | 			);
  24 | 		});
  25 | 		await page.goto('/settings');
> 26 | 		await page.waitForSelector('[aria-busy="true"]', { timeout: 3000 });
     |              ^ TimeoutError: page.waitForSelector: Timeout 3000ms exceeded.
  27 | 		await expect(page).toHaveScreenshot('settings-loading.png', { fullPage: true });
  28 | 		resolve(undefined);
  29 | 	});
  30 | });
  31 | 
```