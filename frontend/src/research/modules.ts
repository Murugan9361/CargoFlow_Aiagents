// The five stages of the Research -> Outreach flow, each with the path of a 24 by 24 line icon.
export const MODULES = [
  ['query', 'User query', 'M4 5h16v11H9l-5 4z'],
  ['discover', 'Discover', 'M11 4a7 7 0 1 1 0 14a7 7 0 0 1 0-14zM16 16l4 4'],
  ['verify', 'Verify', 'M12 3l8 3v6c0 5-3.5 8-8 9c-4.500-1-8-4-8-9V6zM8.500 12l2.500 2.500l4.500-5'],
  ['review', 'Review', 'M9 4h6v3H9zM9 5H5v16h14V5h-4M8.500 14l2.500 2.500l4.500-5'],
  ['outreach', 'Outreach', 'M4 12l16-8l-6 16l-3-7z'],
] as const

export type Module = (typeof MODULES)[number][0]
