import type { Job } from '../../jobs/types';
import type { GalleryItem } from './gallery';

export interface PendingItem {
  key: string;
  job: Job;
  arm?: number;
  value?: unknown;
}

export function pendingTiles(jobs: Job[]): PendingItem[] {
  return [...jobs].sort((a, b) => b.created_at.localeCompare(a.created_at) || b.id.localeCompare(a.id)).flatMap(job => {
    const arms = job.params?.arms;
    if (job.kind !== 'gen.ab' || !Array.isArray(arms)) return [{ key: `${job.id}:-`, job }];
    return arms.flatMap((value, arm) => job.outputs.some(out => out.arm === arm)
      ? [] : [{ key: `${job.id}:${arm}`, job, arm, value }]);
  });
}

export function resultGroups(items: GalleryItem[], pending: PendingItem[]) {
  const groups = new Map<string, { day: string; items: GalleryItem[]; pending: PendingItem[] }>();
  const groupFor = (created: string) => {
    const day = new Date(created).toLocaleDateString('sv');
    if (!groups.has(day)) groups.set(day, { day, items: [], pending: [] });
    return groups.get(day)!;
  };
  for (const item of items) groupFor(item.job.created_at).items.push(item);
  for (const tile of pending) groupFor(tile.job.created_at).pending.push(tile);
  return [...groups.values()].sort((a, b) => b.day.localeCompare(a.day));
}
