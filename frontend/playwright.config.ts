import { defineConfig } from '@playwright/test'
import path from 'node:path'
import os from 'node:os'
import fs from 'node:fs'
import { fileURLToPath } from 'node:url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const root = path.resolve(__dirname, '..')
const runId = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`
const dataDir = path.join(os.tmpdir(), `quotaforge-e2e-data-${runId}`)
const workspaceDir = path.join(os.tmpdir(), 'quotaforge-e2e-ws')
const backendPort = 8876
const frontendPort = 5174
const pythonExe = `"${process.env.QF_PYTHON || (process.platform === 'win32' ? path.join(root, '.venv', 'Scripts', 'python.exe') : 'python')}"`

// Every run starts from a brand-new data dir; project folders use unique names inside a shared workspace root.
// Exercise the actual preview endpoint without relying on a developer's installed skills.
const previewFixture = path.join(dataDir, 'skills', 'impeccable')
fs.mkdirSync(previewFixture, { recursive: true })
fs.writeFileSync(path.join(previewFixture, 'SKILL.md'), '# Preview fixture\nCheck spacing and contrast.\n')
fs.mkdirSync(workspaceDir, { recursive: true })

export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  workers: 1,
  timeout: 120_000,
  expect: { timeout: 12_000 },
  reporter: [['list']],
  outputDir: path.join(os.tmpdir(), `quotaforge-e2e-results-${runId}`),
  use: {
    baseURL: `http://127.0.0.1:${frontendPort}`,
    channel: process.platform === 'win32' ? 'msedge' : undefined,
    viewport: { width: 1440, height: 900 },
    locale: 'zh-CN',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  webServer: [
    {
      command: `${pythonExe} -m uvicorn app.main:app --host 127.0.0.1 --port ${backendPort} --log-level warning`,
      cwd: path.join(root, 'backend'),
      url: `http://127.0.0.1:${backendPort}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
      env: {
        ...process.env,
        QF_PORT: String(backendPort),
        QF_CORS_ORIGINS: `http://127.0.0.1:${frontendPort}`,
        QF_DATA_DIR: dataDir,
        QF_WORKSPACE_DIR: workspaceDir,
        QF_SECRET_BACKEND: 'vault',
        QF_MOCK_STEP_DELAY: '0.01',
        QF_MAX_PARALLEL: '2',
        // Test-only simulation for the isolated e2e backend; production builds stay allow_mock=false.
        QF_ALLOW_MOCK: '1',
        QF_LIVE_TOOLS: '0',
      },
    },
    {
      command: `npm run dev -- --port ${frontendPort}`,
      cwd: path.join(root, 'frontend'),
      url: `http://127.0.0.1:${frontendPort}`,
      reuseExistingServer: false,
      timeout: 60_000,
      env: {
        ...process.env,
        QF_API_TARGET: `http://127.0.0.1:${backendPort}`,
      },
    },
  ],
})
