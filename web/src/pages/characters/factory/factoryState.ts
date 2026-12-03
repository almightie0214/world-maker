export interface PackSummary {
  id: string; name: string; token: string; stages: Record<string, string>; stale: string[];
}
export interface Pack extends PackSummary {
  version: string;
  files: Record<string, { sha256: string; mode: string; edited: boolean }>;
}

export const sources = ['concept.json', 'canon.md', 'canon.json', 'refs/refs.json', 'dataset/coverage.json',
  'dataset/items.jsonl', 'dataset/eval.jsonl', 'dataset/scoring-groups.json'];
export const encPath = (path: string) => path.split('/').map(encodeURIComponent).join('/');
export const sourceUrl = (id: string, path: string) => `/packs/${encodeURIComponent(id)}/files/${encPath(path)}`;
