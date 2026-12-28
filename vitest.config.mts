import { defineConfig } from 'vitest/config'

// Pure functions and server code only; pages are tested in a real browser (playwright.config.ts).
export default defineConfig({ test: { projects: ['apps/web', 'apps/admin'].map(root => ({ root, test: { name: root, include: ['tests/*.test.{mjs,ts}'] } })) } })
