import { expect, test } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

function resolveFfmpegBinary(): string {
  if (process.env.FFMPEG_BIN && fs.existsSync(process.env.FFMPEG_BIN)) {
    return process.env.FFMPEG_BIN;
  }
  const localAppData = process.env.LOCALAPPDATA;
  if (localAppData) {
    const wingetLink = path.join(localAppData, 'Microsoft', 'WinGet', 'Links', 'ffmpeg.exe');
    if (fs.existsSync(wingetLink)) return wingetLink;
    const pkgsDir = path.join(localAppData, 'Microsoft', 'WinGet', 'Packages');
    if (fs.existsSync(pkgsDir)) {
      for (const entry of fs.readdirSync(pkgsDir)) {
        if (entry.startsWith('Gyan.FFmpeg')) {
          const base = path.join(pkgsDir, entry);
          for (const sub of fs.readdirSync(base)) {
            const candidate = path.join(base, sub, 'bin', 'ffmpeg.exe');
            if (fs.existsSync(candidate)) return candidate;
          }
        }
      }
    }
  }
  return 'ffmpeg';
}

test.describe('Phase 8: Moment Finder — Full Browser E2E', () => {
  let syntheticMp4Path = '';

  test.beforeAll(() => {
    const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'clipvault-e2e-moment-'));
    syntheticMp4Path = path.join(tmpDir, 'three_colors_15s.webm');
    const ffmpegBin = resolveFfmpegBinary();
    const filterComplex =
      'color=c=blue:s=640x360:d=5:r=15[v0];' +
      'color=c=red:s=640x360:d=5:r=15[v1];' +
      'color=c=green:s=640x360:d=5:r=15[v2];' +
      '[v0][v1][v2]concat=n=3:v=1:a=0[v];' +
      'anullsrc=r=44100:cl=stereo:d=15[a]';

    execFileSync(
      ffmpegBin,
      [
        '-hide_banner',
        '-loglevel',
        'error',
        '-y',
        '-filter_complex',
        filterComplex,
        '-map',
        '[v]',
        '-map',
        '[a]',
        '-c:v',
        'libvpx',
        '-b:v',
        '400k',
        '-c:a',
        'libvorbis',
        '-shortest',
        syntheticMp4Path,
      ],
      { stdio: 'pipe' },
    );
    expect(fs.existsSync(syntheticMp4Path)).toBeTruthy();
  });

  test('Upload 15s MP4 -> index READY -> search -> jump marker -> cut & export sub-clip', async ({
    page,
  }) => {
    await page.goto('/moments');

    // 1. Upload synthetic 15-second MP4 and wait for READY status
    await page.getByTestId('moment-video-file-input').setInputFiles(syntheticMp4Path);
    await page.getByTestId('moment-upload-button').click();

    const statusBadge = page.getByTestId('video-index-status-badge');
    await expect(statusBadge).toBeVisible();
    await expect(statusBadge).toHaveText('READY', { timeout: 30_000 });

    // 2. Submit moment search targeting the middle red segment (5-10s)
    await page.getByTestId('moment-search-input').fill('red scene');
    await page.getByTestId('moment-search-button').click();

    // 3. Assert timeline markers and moment cards render
    const markers = page.getByTestId('timeline-marker');
    await expect(markers.first()).toBeVisible({ timeout: 20_000 });

    const momentCards = page.getByTestId('moment-card');
    await expect(momentCards.first()).toBeVisible();

    // 4. Click timeline marker and verify <video> currentTime updates
    const expectedStart = Number(await markers.first().getAttribute('data-start-sec'));
    expect(expectedStart).toBeGreaterThanOrEqual(4.0);

    const videoEl = page.getByTestId('moment-video-player');
    await expect(videoEl).toBeVisible();
    // Wait for video metadata to load before seeking
    await expect
      .poll(async () => videoEl.evaluate((v: HTMLVideoElement) => v.readyState), {
        timeout: 15_000,
      })
      .toBeGreaterThanOrEqual(1);

    await markers.first().click();
    await expect
      .poll(async () => videoEl.evaluate((v: HTMLVideoElement) => v.currentTime), {
        timeout: 10_000,
      })
      .toBeGreaterThanOrEqual(expectedStart - 0.5);

    // 5. Cut & Export Sub-Clip and assert file exists on disk
    await momentCards.first().getByTestId('cut-export-button').click();

    const exportResult = page.getByTestId('exported-clip-result');
    await expect(exportResult).toBeVisible({ timeout: 25_000 });

    const exportedPathText = await page.getByTestId('exported-clip-path').first().innerText();
    const extractedPath = exportedPathText.replace(/\s+\([^)]+\)\s*$/, '').trim();
    expect(fs.existsSync(extractedPath)).toBeTruthy();
  });
});
