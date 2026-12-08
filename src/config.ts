/** Runtime configuration. Data can be moved to object storage by setting VITE_DATA_BASE at build time. */
export const config = {
  dataBase: (import.meta.env.VITE_DATA_BASE as string | undefined) ?? `${import.meta.env.BASE_URL}data/`,
  lookupZoom: 9,
  usBounds: [[-125.5, 24.0], [-66.5, 49.6]] as [[number, number], [number, number]],
  /** Population above which a utility's sources show on the national map. */
  majorPopulation: 10_000,
};

export const SOURCE_COLORS: Record<string, string> = {
  river: '#4fd1e8',
  reservoir: '#3b82f6',
  groundwater: '#e0a458',
  spring: '#6ee7b7',
  purchased: '#a78bfa',
  other: '#94a3b8',
};

export const SOURCE_LABELS: Record<string, string> = {
  river: 'River',
  reservoir: 'Lake or reservoir',
  groundwater: 'Groundwater',
  spring: 'Spring',
  purchased: 'Bought from another utility',
  other: 'Other',
};

export const CONFIDENCE_LABELS: Record<string, { label: string; hint: string }> = {
  A: { label: 'Documented', hint: 'Taken from the utility’s own published description of its supply.' },
  B: { label: 'Matched', hint: 'A source name EPA lists for this utility matches a mapped river or lake nearby.' },
  C: { label: 'Likely', hint: 'A partial or distant match, or the only large water body nearby.' },
  D: { label: 'Rough guess', hint: 'Only the source type is known; the location is the service area itself.' },
};
