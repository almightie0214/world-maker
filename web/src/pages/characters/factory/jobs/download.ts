import type { Api } from '../../../../core';

type Writable = { write: (chunk: Uint8Array) => Promise<void>; close: () => Promise<void>; abort: () => Promise<void> };
type SavePicker = (options: { suggestedName: string }) => Promise<{ createWritable: () => Promise<Writable> }>;

/**
 * 인증 헤더가 필요한 서버 파일을 받는다. GGUF는 수 GB라 가능한 브라우저(크로미움)에서는
 * 저장 위치를 먼저 고르고 응답을 그대로 흘려 쓴다. 그 밖에서는 Blob으로 받아 링크로 저장한다.
 * 저장 창을 닫으면 false를 돌려준다.
 */
export async function downloadFile(api: Api, path: string, filename: string): Promise<boolean> {
  const picker = (window as unknown as { showSaveFilePicker?: SavePicker }).showSaveFilePicker;
  if (picker) {
    let handle;
    try { handle = await picker({ suggestedName: filename }); }
    catch (reason) {
      if ((reason as { name?: string }).name === 'AbortError') return false;
      throw reason;
    }
    const response = await api(path, { raw: true });
    const writable = await handle.createWritable();
    try {
      const reader = response.body!.getReader();
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        await writable.write(value);
      }
      await writable.close();
    } catch (reason) {
      await writable.abort().catch(() => {});
      throw reason;
    }
    return true;
  }
  const blob = await api(path, { raw: true }).then(response => response.blob());
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url; link.download = filename;
  document.body.append(link);
  try { link.click(); }
  finally {
    link.remove();
    // 브라우저가 저장을 시작할 때까지 주소를 유지한다.
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  return true;
}
