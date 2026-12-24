// @vitest-environment node
/**
 * The hooks rules are on, they are errors, and a build or a test run fails on one. This runs ESLint itself with the
 * project's own config, so a rule that is switched off, or a hook that slips in after a return, fails here.
 *
 * What a linter cannot see: a component called as a function through a lookup table (`TABLE[key](props)`), whose
 * hooks then belong to the caller. That was the Research page crash. ResearchHooks.test.tsx covers it at run time.
 */
import { ESLint } from 'eslint'
import { describe, expect, it, vi } from 'vitest'
import pkg from '../../package.json'
import dockerfile from '../../Dockerfile?raw'

// The first use of ESLint reads the whole config and every plugin: slow when the whole suite is running at once.
vi.setConfig({ testTimeout: 120_000 })

// Run from the frontend folder, as `npm test` does: ESLint finds eslint.config.js there.
const eslint = new ESLint()
const PROBE = 'src/pages/Probe.tsx'

async function lint(code: string, filePath = PROBE) {
  const [result] = await eslint.lintText(code, { filePath })
  return result!.messages
}
const rule = (messages: Awaited<ReturnType<typeof lint>>, id: string) => messages.filter((m) => m.ruleId === id)

describe('the hooks rules are configured', () => {
  it('rules-of-hooks is an error and exhaustive-deps is a warning', async () => {
    const rules = (await eslint.calculateConfigForFile(PROBE))?.rules ?? {}
    expect(rules['react-hooks/rules-of-hooks']?.[0]).toBe(2)
    expect(rules['react-hooks/exhaustive-deps']?.[0]).toBe(1)
  })

  it('the build runs the check, and so does the Docker build that makes the page', () => {
    const scripts = pkg.scripts
    expect(scripts['lint:hooks']).toMatch(/eslint/)
    expect(scripts.build.indexOf('lint:hooks')).toBeGreaterThanOrEqual(0)
    expect(scripts.build.indexOf('lint:hooks')).toBeLessThan(scripts.build.indexOf('vite build'))
    expect(dockerfile).toMatch(/COPY .*eslint\.config\.js/)
  })
})

describe('a hook that is not called on every render fails the lint', () => {
  const cases: [string, string][] = [
    ['after an early return', `export function P({ a }: { a: boolean }) {\n  if (a) return null\n  const [x] = useState(1)\n  return <p>{x}</p>\n}`],
    ['inside an if', `export function P({ a }: { a: boolean }) {\n  if (a) { useEffect(() => {}) }\n  return <p />\n}`],
    ['inside a loop', `export function P({ n }: { n: number[] }) {\n  for (const i of n) { useState(i) }\n  return <p />\n}`],
    ['after a && ', `export function P({ a }: { a: boolean }) {\n  a && useRef(0)\n  return <p />\n}`],
    ['inside a ternary', `export function P({ a }: { a: boolean }) {\n  const v = a ? useMemo(() => 1, []) : 0\n  return <p>{v}</p>\n}`],
    ['in a custom hook, after a return', `export function useThing(a: boolean) {\n  if (!a) return null\n  return useState(1)\n}`],
    ['in a callback', `export function P() {\n  const f = () => { useState(1) }\n  return <button onClick={f} />\n}`],
  ]
  it.each(cases)('%s', async (_name, code) => {
    const found = rule(await lint(`import { useState, useEffect, useRef, useMemo } from 'react'\n${code}`), 'react-hooks/rules-of-hooks')
    expect(found.length).toBeGreaterThan(0)
    expect(found.every((m) => m.severity === 2)).toBe(true)
  })

  it('and a component that calls its hooks first is clean', async () => {
    const found = await lint(
      `import { useState } from 'react'\nexport function P({ a }: { a: boolean }) {\n  const [x] = useState(1)\n  if (a) return null\n  return <p>{x}</p>\n}`,
    )
    expect(rule(found, 'react-hooks/rules-of-hooks')).toEqual([])
  })

  it('a missing dependency is a warning, not an error', async () => {
    const found = await lint(
      `import { useEffect } from 'react'\nexport function P({ id }: { id: number }) {\n  useEffect(() => { void id }, [])\n  return <p />\n}`,
    )
    const deps = rule(found, 'react-hooks/exhaustive-deps')
    expect(deps.length).toBe(1)
    expect(deps[0]!.severity).toBe(1)
  })
})

describe('the whole frontend', () => {
  it('has no hooks error', async () => {
    const results = await eslint.lintFiles(['src/**/*.{ts,tsx}'])
    const errors = results.flatMap((r) =>
      r.messages
        .filter((m) => m.severity === 2)
        .map((m) => `${r.filePath}:${m.line} ${m.ruleId}: ${m.message}`),
    )
    expect(errors).toEqual([])
  }, 180_000)
})
