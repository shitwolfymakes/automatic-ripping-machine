# Instructions

- Following Playwright test failed.
- Explain why, be concise, respect Playwright best practices.
- Provide a snippet of code with the fix, if possible.

# Test info

- Name: transcoder.spec.ts >> Transcoder visual >> loading state
- Location: tests/visual/transcoder.spec.ts:4:2

# Error details

```
Error: expect(page).toHaveScreenshot(expected) failed

  13587 pixels (ratio 0.02 of all image pixels) are different.

  Snapshot: transcoder-loading.png

Call log:
  - Expect "toHaveScreenshot(transcoder-loading.png)" with timeout 5000ms
    - verifying given screenshot expectation
  - taking page screenshot
    - disabled all CSS animations
  - waiting for fonts to load...
  - fonts loaded
  - 13587 pixels (ratio 0.02 of all image pixels) are different.
  - waiting 100ms before taking screenshot
  - taking page screenshot
    - disabled all CSS animations
  - waiting for fonts to load...
  - fonts loaded
  - captured a stable screenshot
  - 13587 pixels (ratio 0.02 of all image pixels) are different.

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
        - generic [ref=e59]:
          - heading "Transcoder" [level=1] [ref=e60]
          - generic [ref=e62]:
            - img [ref=e63]
            - generic [ref=e65]: "Failed to reach transcoder: API 502: Bad Gateway"
          - generic [ref=e69]:
            - paragraph [ref=e70]: Transcoder Offline
            - paragraph [ref=e71]: The transcoder service is not responding. Transcoding features are unavailable.
          - generic [ref=e72]:
            - heading "Transcode Jobs" [level=2] [ref=e73]
            - generic [ref=e74]:
              - button "All" [ref=e75] [cursor=pointer]
              - button "Queued" [ref=e76] [cursor=pointer]
              - button "In Progress" [ref=e77] [cursor=pointer]
              - button "Done" [ref=e78] [cursor=pointer]
              - button "Failed" [ref=e79] [cursor=pointer]
              - button "Cancelled" [ref=e80] [cursor=pointer]
            - paragraph [ref=e82]: "Failed to load: API 502: Bad Gateway"
  - generic [ref=e83]:
    - generic [ref=e84]:
      - generic [ref=e85]: CPU
      - generic [ref=e88]: 0%
    - generic [ref=e90]:
      - generic [ref=e91]: Mem
      - generic [ref=e94]: 0 / 0 GB
```

# Test source

```ts
  1  | import { test, expect } from '@playwright/test';
  2  | 
  3  | test.describe('Transcoder visual', () => {
  4  | 	test('loading state', async ({ page }) => {
  5  | 		let resolve: (v: unknown) => void = () => {};
  6  | 		await page.route('**/api/transcoder/**', (route) => {
  7  | 			new Promise((r) => {
  8  | 				resolve = r;
  9  | 			}).then(() =>
  10 | 				route.fulfill({
  11 | 					status: 200,
  12 | 					contentType: 'application/json',
  13 | 					body: JSON.stringify({ jobs: [], total: 0 })
  14 | 				})
  15 | 			);
  16 | 		});
  17 | 		await page.goto('/transcoder');
  18 | 		await page.waitForSelector('[aria-busy="true"]', { timeout: 3000 });
> 19 | 		await expect(page).toHaveScreenshot('transcoder-loading.png', { fullPage: true });
     |                      ^ Error: expect(page).toHaveScreenshot(expected) failed
  20 | 		resolve(undefined);
  21 | 	});
  22 | });
  23 | 
```