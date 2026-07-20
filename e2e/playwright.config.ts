import { defineConfig } from '@playwright/test'

export default defineConfig({
  timeout: 60_000,
  use: { baseURL: 'http://localhost:5173' },
  webServer: [
    {
      command: 'cd ../server && DYLD_LIBRARY_PATH=/opt/homebrew/lib uv run uvicorn app:app --port 8500',
      url: 'http://localhost:8500/api/health',
      reuseExistingServer: true,
    },
    {
      command: 'cd ../frontend && npm run dev',
      url: 'http://localhost:5173',
      reuseExistingServer: true,
    },
  ],
})
