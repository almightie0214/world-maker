export function storedValue(key: string) {
  try { return localStorage.getItem(key); } catch { return null; }
}

export function storeValue(key: string, value: string) {
  try { localStorage.setItem(key, value); } catch { /* 저장이 막혀도 현재 대화는 유지한다. */ }
}

export function loadToken() {
  if (window.location.hash.startsWith('#token=')) {
    const token = new URLSearchParams(window.location.hash.slice(1)).get('token');
    if (token) storeValue('wm.token', token);
    window.history.replaceState(null, '', window.location.pathname + window.location.search);
    return token;
  }
  return storedValue('wm.token');
}
