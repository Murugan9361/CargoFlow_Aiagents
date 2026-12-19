// Each with the path of a 24 by 24 line icon: a lens, a globe, a shield, turning arrows, a clipboard.
export const MODULES = [
  ['discover', 'Discover Organisations', 'M11 4a7 7 0 1 1 0 14a7 7 0 0 1 0-14zM16 16l4 4'],
  [
    'websites',
    'Check Official Websites',
    'M12 3a9 9 0 1 1 0 18a9 9 0 0 1 0-18zM3 12h18M12 3c3 3 3 15 0 18c-3-3-3-15 0-18',
  ],
  [
    'verify',
    'Verify Company Details & Contacts',
    'M12 3l8 3v6c0 5-3.5 8-8 9c-4.500-1-8-4-8-9V6zM8.500 12l2.500 2.500l4.500-5',
  ],
  ['dedupe', 'Remove Duplicates', 'M4 12a8 8 0 0 1 14-5.300M18 3v4h-4M20 12a8 8 0 0 1-14 5.300M6 21v-4h4'],
  ['prepare', 'Prepare Results for Approval', 'M9 4h6v3H9zM9 5H5v16h14V5h-4M8.500 14l2.500 2.500l4.500-5'],
] as const

export type Module = (typeof MODULES)[number][0]
