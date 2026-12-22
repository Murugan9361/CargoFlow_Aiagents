/** RM3, RM5 and RM6 for the frontend source: nothing of the desktop agent is left. */
import { describe, expect, it } from 'vitest'

const sources = import.meta.glob(['../**/*.ts', '../**/*.tsx', '../**/*.css'], { query: '?raw', import: 'default', eager: true }) as Record<string, string>
const page = Object.entries(sources).filter(([file]) => !/\.test\.tsx?$/.test(file))
// Built from pieces so this file does not find itself.
const words = ['desk' + 'top-agent', 'Desk' + 'topChat', 'Desk' + 'topActivity', 'use' + 'DesktopAgent', 'run' + '\\.bat', 'Agent ' + 'activity', 'dsk' + '-', 'py' + 'autogui']

describe('the desktop agent is gone from the page code', () => {
  it('has no desktop file under src', () => {
    expect(Object.keys(sources).filter((f) => /desktop/i.test(f))).toEqual([])
  })
  for (const word of words) {
    it(`never mentions ${word}`, () => {
      expect(page.filter(([, text]) => new RegExp(word, 'i').test(text)).map(([f]) => f)).toEqual([])
    })
  }
  it('calls no mouse or keyboard control', () => {
    const control = /\b(robotjs|nut-tree|nutjs|pyautogui|SendInput|mouse_event)\b/
    expect(page.filter(([, text]) => control.test(text)).map(([f]) => f)).toEqual([])
  })
})
