import { useEffect, useLayoutEffect, useRef } from 'react';

/** x/y는 무대 너비/높이에 대한 이동 비율이다. */
export type ZoomView = { k: number; x: number; y: number };
const initialView: ZoomView = { k: 1, x: 0, y: 0 };
function paint(stage: HTMLDivElement, image: HTMLImageElement, { k, x, y }: ZoomView) {
  const box = stage.getBoundingClientRect();
  image.style.transform = `translate(${x * box.width}px, ${y * box.height}px) scale(${k})`;
  image.style.cursor = k > 1 ? 'grab' : 'zoom-in';
}

/** 제어 값이 없으면 크게 보기 안에서만 확대한다. 미디어 교체 때 포인터와 구독을 해제한다. */
export function ZoomImage({ src, name, view, onView }: { src?: string; name: string; view?: ZoomView; onView?: (view: ZoomView) => void }) {
  const stageRef = useRef<HTMLDivElement>(null), imageRef = useRef<HTMLImageElement>(null);
  const current = useRef({ view: view ?? initialView, controlled: !!view, onView });
  useLayoutEffect(() => {
    current.current = { view: view ?? current.current.view, controlled: !!view, onView };
    paint(stageRef.current!, imageRef.current!, current.current.view);
  });
  useEffect(() => {
    const stage = stageRef.current!, image = imageRef.current!;
    if (!current.current.controlled) current.current.view = initialView;
    const points = new Map<number, [number, number]>();
    const relative = (cx: number, cy: number): [number, number] => {
      const box = stage.getBoundingClientRect();
      return [(cx - box.left) / box.width - 0.5, (cy - box.top) / box.height - 0.5];
    };
    // 확대와 중심 이동을 합성한 최종값에만 경계를 적용한다.
    const transform = (from: [number, number], to: [number, number], factor: number) => {
      if (!stage.getBoundingClientRect().width || !stage.getBoundingClientRect().height) return;
      const old = current.current.view, k = Math.min(8, Math.max(1, old.k * factor)), ratio = k / old.k;
      const limit = (k - 1) / 2;
      const clamp = (value: number) => Math.min(limit, Math.max(-limit, value));
      const next = { k, x: clamp(to[0] - (from[0] - old.x) * ratio), y: clamp(to[1] - (from[1] - old.y) * ratio) };
      current.current.view = next;
      paint(stage, image, next);
      current.current.onView?.(next);
    };
    const zoom = (cx: number, cy: number, factor: number) => { const point = relative(cx, cy); transform(point, point, factor); };
    const wheel = (event: WheelEvent) => { event.preventDefault(); zoom(event.clientX, event.clientY, event.deltaY < 0 ? 1.25 : 0.8); };
    const double = (event: MouseEvent) => zoom(event.clientX, event.clientY, current.current.view.k > 1 ? 0 : 2.5);
    const down = (event: PointerEvent) => {
      stage.setPointerCapture(event.pointerId); points.set(event.pointerId, [event.clientX, event.clientY]);
    };
    const move = (event: PointerEvent) => {
      const previous = points.get(event.pointerId); if (!previous) return;
      const before = [...points.values()];
      points.set(event.pointerId, [event.clientX, event.clientY]);
      if (points.size === 2) {
        const [a, b] = before, [c, d] = [...points.values()];
        const distance = Math.hypot(a[0] - b[0], a[1] - b[1]);
        transform(relative((a[0] + b[0]) / 2, (a[1] + b[1]) / 2), relative((c[0] + d[0]) / 2, (c[1] + d[1]) / 2),
          distance ? Math.hypot(c[0] - d[0], c[1] - d[1]) / distance : 1);
      } else if (points.size === 1) transform(relative(...previous), relative(event.clientX, event.clientY), 1);
    };
    const up = (event: PointerEvent) => { points.delete(event.pointerId); };
    const redraw = () => paint(stage, image, current.current.view);
    const observer = new ResizeObserver(redraw); observer.observe(stage);
    stage.addEventListener('wheel', wheel, { passive: false }); stage.addEventListener('dblclick', double);
    stage.addEventListener('pointerdown', down); stage.addEventListener('pointermove', move);
    stage.addEventListener('pointerup', up); stage.addEventListener('pointercancel', up); stage.addEventListener('lostpointercapture', up);
    redraw();
    return () => {
      observer.disconnect();
      stage.removeEventListener('wheel', wheel); stage.removeEventListener('dblclick', double);
      stage.removeEventListener('pointerdown', down); stage.removeEventListener('pointermove', move);
      stage.removeEventListener('pointerup', up); stage.removeEventListener('pointercancel', up); stage.removeEventListener('lostpointercapture', up);
    };
  }, [src]);
  return <div className="wm-zoom-stage" ref={stageRef}><img ref={imageRef} src={src} alt={name} draggable={false} /></div>;
}
