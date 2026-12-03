import { useEffect, useState } from 'react';

export const MOBILE_QUERY = '(max-width: 768px)';

export function useMobile() {
  const [query] = useState(() => window.matchMedia(MOBILE_QUERY));
  const [mobile, setMobile] = useState(query.matches);
  useEffect(() => {
    const update = () => setMobile(query.matches);
    query.addEventListener('change', update);
    update();
    return () => query.removeEventListener('change', update);
  }, [query]);
  return mobile;
}
