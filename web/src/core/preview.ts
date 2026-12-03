type Entry = { promise: Promise<string>; url?: string; owners: number };
const urls = new Map<string, Entry>();
const MAX_URLS = 300;

// URL을 받기 전부터 소비자가 사용을 포기할 때까지 소유한다. DOM commit 여부를
// 다른 소비자의 effect에서 추측하지 않는다. 각 lease는 정확히 한 번 반납한다.
export function acquireUrl(key: string, load: () => Promise<Blob>) {
  let entry = urls.get(key);
  if (entry) {
    urls.delete(key); urls.set(key, entry);
  } else {
    const created: Entry = { promise: Promise.resolve(''), owners: 0 };
    created.promise = Promise.resolve().then(load).then((blob) => {
      created.url = URL.createObjectURL(blob);
      // 읽는 도중 모든 소비자가 사라진 경우도 정리한다. 전달 중인 URL은 owners가 지킨다.
      evictUrls();
      return created.url;
    }).catch((error) => {
      if (urls.get(key) === created) urls.delete(key);
      throw error;
    });
    urls.set(key, created);
    entry = created;
  }
  entry.owners++;
  let released = false;
  return {
    promise: entry.promise,
    release: () => {
      if (released) return;
      released = true;
      entry.owners--;
      evictUrls();
    },
  };
}

// 소유자가 없는 주소에만 상한을 적용한다. 숨은 패널을 포함해 문서에 붙은
// 그림·영상도 보호한다. 모든 주소가 사용 중이면 캐시가 300개를 넘을 수 있다.
export function evictUrls(): void {
  const inUse = new Set([...document.querySelectorAll<HTMLImageElement | HTMLVideoElement>('img, video')].map((media) => media.src));
  for (const [key, entry] of urls) {
    if (urls.size <= MAX_URLS) break;
    if (entry.owners || !entry.url || inUse.has(entry.url)) continue;
    urls.delete(key);
    URL.revokeObjectURL(entry.url);
  }
}
