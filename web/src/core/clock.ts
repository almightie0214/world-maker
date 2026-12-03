import { useEffect, useState } from 'react';

/** 시작 시각별 분 반올림 경계와 정확한 45분 경계에서 표시만 바꾼다. 서버 조회는 없다. */
export function useMinuteClock(starts: readonly string[]): number {
  const [now, setNow] = useState(Date.now);
  const times = starts.join('|');
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout>;
    const tick = () => {
      const current = Date.now();
      setNow(current);
      const delays = times.split('|').filter(Boolean).map(time => {
        const age = current - Date.parse(time);
        const minute = 60000 - ((age + 30000) % 60000);
        return age < 45 * 60000 ? Math.min(minute, 45 * 60000 - age) : minute;
      }).filter(Number.isFinite);
      if (delays.length) timer = setTimeout(tick, Math.max(1, Math.min(...delays)));
    };
    tick();
    return () => clearTimeout(timer);
  }, [times]);
  return now;
}
