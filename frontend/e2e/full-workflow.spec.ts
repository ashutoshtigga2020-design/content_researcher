import { expect, test } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';

// Minimal valid 1x1 PNG buffer for Reference Tracer upload test
const SAMPLE_PNG_BASE64 =
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==';

test.describe.serial('ClipVault Local — Full End-to-End Workflow', () => {
  let createdJobId = '';

  test('Flow A: SearchLauncher creates job, expands queries, and completes', async ({ page }) => {
    await page.goto('/');

    const topicInput = page.getByTestId('topic-input');
    await topicInput.fill('Tasmanian tiger');

    // Wait for live expanded query chips including scientific name
    await expect(page.getByTestId('expanded-query-chip').first()).toBeVisible();
    await expect(page.getByText('Thylacinus cynocephalus')).toBeVisible();

    await page.getByTestId('launch-job-button').click();

    // Progress card appears and transitions to COMPLETED
    const progressCard = page.getByTestId('job-progress-card');
    await expect(progressCard).toBeVisible();
    await expect(page.getByTestId('job-status-badge')).toHaveText('COMPLETED');

    // Capture job_id from Review Studio link
    const reviewLink = page.getByTestId('open-review-studio-link');
    const href = await reviewLink.getAttribute('href');
    expect(href).toBeTruthy();
    const parsed = new URL(href!, 'http://127.0.0.1:5173');
    createdJobId = parsed.searchParams.get('job_id') || '';
    expect(createdJobId.length).toBeGreaterThan(5);
  });

  test('Flow B: ReviewStudio renders 4-frame filmstrips, enforces trust ceiling, and persists shortcuts', async ({
    page,
  }) => {
    expect(createdJobId).toBeTruthy();
    await page.goto(`/review?job_id=${encodeURIComponent(createdJobId)}`);

    const cards = page.getByTestId('filmstrip-card');
    await expect(cards).toHaveCount(4);

    // Verify 4-frame filmstrip images load with naturalWidth > 0 on VLM Approved card
    await page.getByTestId('filter-tab-VLM_APPROVED').click();
    const approvedCards = page.getByTestId('filmstrip-card');
    await expect(approvedCards).toHaveCount(1);

    const images = approvedCards.first().getByTestId('filmstrip-image');
    await expect(images).toHaveCount(4);
    for (let i = 0; i < 4; i++) {
      const img = images.nth(i);
      await expect(img).toBeVisible();
      const naturalWidth = await img.evaluate((el: HTMLImageElement) => el.naturalWidth);
      expect(naturalWidth).toBeGreaterThan(0);
    }

    // Verify UNKNOWN YouTube uploader is in Manual Review (NEVER in VLM Approved)
    await page.getByTestId('filter-tab-MANUAL_REVIEW').click();
    const manualCards = page.getByTestId('filmstrip-card');
    await expect(manualCards).toHaveCount(1);
    await expect(manualCards.first()).toHaveAttribute('data-trust-tier', 'UNKNOWN');

    // Verify watermarked clip is in VLM Rejected
    await page.getByTestId('filter-tab-VLM_REJECTED').click();
    const rejectedCards = page.getByTestId('filmstrip-card');
    await expect(rejectedCards).toHaveCount(1);
    await expect(rejectedCards.first()).toContainText('[WATERMARK]');

    // Keyboard shortcut 'A' verifies the VLM Approved clip
    await page.getByTestId('filter-tab-VLM_APPROVED').click();
    await expect(page.getByTestId('filmstrip-card')).toHaveCount(1);
    await page.getByTestId('filmstrip-card').first().click();
    await page.keyboard.press('a');
    await expect(page.getByTestId('filter-tab-HUMAN_VERIFIED')).toContainText('(1)');

    // Keyboard shortcut 'R' rejects the Manual Review clip
    await page.getByTestId('filter-tab-MANUAL_REVIEW').click();
    await expect(page.getByTestId('filmstrip-card')).toHaveCount(1);
    await page.getByTestId('filmstrip-card').first().click();
    await page.keyboard.press('r');
    await expect(page.getByTestId('filter-tab-MANUAL_REVIEW')).toContainText('(0)');

    // Reload page and confirm MongoDB state persists
    await page.reload();
    await expect(page.getByTestId('filter-tab-HUMAN_VERIFIED')).toContainText('(1)');
    await expect(page.getByTestId('filter-tab-MANUAL_REVIEW')).toContainText('(0)');
  });

  test('Flow C: ReferenceTracer analyzes uploaded PNG screenshot and spawns archive job', async ({
    page,
  }) => {
    await page.goto('/reference');

    const fileInput = page.getByTestId('reference-file-input');
    await fileInput.setInputFiles({
      name: 'tasmanian_tiger_reel.png',
      mimeType: 'image/png',
      buffer: Buffer.from(SAMPLE_PNG_BASE64, 'base64'),
    });

    await page.getByTestId('trace-submit-button').click();

    const resultPanel = page.getByTestId('trace-result-panel');
    await expect(resultPanel).toBeVisible();
    await expect(resultPanel).toContainText('Thylacinus cynocephalus');
    await expect(page.getByTestId('trace-open-job-link')).toBeVisible();
  });

  test('Flow D: ExportLibrary creates bundle on disk and renders 4-field youtube_credits.txt', async ({
    page,
  }) => {
    expect(createdJobId).toBeTruthy();
    await page.goto('/exports');

    const jobSelect = page.getByTestId('export-job-select');
    await expect(jobSelect).toBeVisible();
    await jobSelect.selectOption(createdJobId);

    await page.getByTestId('export-bundle-button').click();

    const summary = page.getByTestId('export-manifest-summary');
    await expect(summary).toBeVisible();

    const creditsPreview = page.getByTestId('credits-preview');
    await expect(creditsPreview).toBeVisible();
    const creditsText = await creditsPreview.innerText();
    expect(creditsText).toContain('Title:');
    expect(creditsText).toContain('Author / Creator:');
    expect(creditsText).toContain('Source URL:');
    expect(creditsText).toContain('License:');

    // Verify manifest.json and youtube_credits.txt exist on disk via API manifest path
    const apiBase = process.env.E2E_API_URL || 'http://127.0.0.1:8000';
    const exportResp = await page.request.get(
      `${apiBase}/api/v1/exports/${encodeURIComponent(createdJobId)}`,
    );
    expect(exportResp.ok()).toBeTruthy();
    const manifest = (await exportResp.json()) as {
      export_dir: string;
      credits_file_path: string;
    };
    expect(fs.existsSync(path.join(manifest.export_dir, 'manifest.json'))).toBeTruthy();
    expect(fs.existsSync(manifest.credits_file_path)).toBeTruthy();
  });
});
