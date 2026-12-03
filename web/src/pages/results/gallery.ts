import type { Api } from '../../core';
import { IMAGE, VIDEO, type OutputItem, type OutputJob } from '../../outputs';

export type GalleryItem = OutputItem & { job: OutputJob & { created_at: string } };

// 보관된 작업도 포함한다. 파일은 표시할 48개부터 미리보기를 받는다.
export async function loadGallery(api: Api): Promise<GalleryItem[]> {
  const lists = await Promise.all([false, true].map(archived =>
    api<GalleryItem['job'][]>(`/jobs?archived=${archived}&limit=1000`)));
  return lists.flat().sort((a, b) => a.created_at < b.created_at ? 1 : -1)
    .flatMap(job => job.outputs.filter(out => IMAGE.test(out.name) || VIDEO.test(out.name)).map(out => ({ job, out })));
}
