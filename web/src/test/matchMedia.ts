type MediaListener = (this: MediaQueryList, event: MediaQueryListEvent) => void;

/** 768px/1024px 뷰포트에서 width 조건을 평가하는 matchMedia 대역. */
export function mockMatchMedia(mobile: boolean) {
  const original = Object.getOwnPropertyDescriptor(window, 'matchMedia');
  const queries = new Set<TestMediaQueryList>();
  let width = mobile ? 768 : 1024;

  function matches(query: string): boolean {
    return query.split(',').some((part) => {
      const conditions = [...part.matchAll(/\((min|max)-width:\s*(\d+(?:\.\d+)?)px\)/g)];
      const remainder = part.replace(/\((min|max)-width:\s*(\d+(?:\.\d+)?)px\)/g, '')
        .replace(/\b(screen|all|and)\b/g, '').trim();
      return !remainder && conditions.every(([, bound, value]) =>
        bound === 'max' ? width <= Number(value) : width >= Number(value));
    });
  }

  class TestMediaQueryList extends EventTarget {
    readonly media: string;
    onchange: MediaListener | null = null;
    private current: boolean;

    constructor(query: string) {
      super();
      this.media = query;
      this.current = matches(query);
    }

    get matches() { return this.current; }

    addListener(listener: MediaListener | null) {
      if (listener) this.addEventListener('change', listener as EventListener);
    }

    removeListener(listener: MediaListener | null) {
      if (listener) this.removeEventListener('change', listener as EventListener);
    }

    override dispatchEvent(event: Event): boolean {
      const result = super.dispatchEvent(event);
      if (event.type === 'change') this.onchange?.call(this as unknown as MediaQueryList, event as MediaQueryListEvent);
      return result;
    }

    update() {
      const next = matches(this.media);
      if (next === this.current) return;
      this.current = next;
      const event = new Event('change');
      Object.defineProperties(event, {
        matches: { value: next },
        media: { value: this.media },
      });
      this.dispatchEvent(event);
    }
  }

  Object.defineProperty(window, 'matchMedia', {
    configurable: true,
    writable: true,
    value: (query: string): MediaQueryList => {
      const result = new TestMediaQueryList(query);
      queries.add(result);
      return result as unknown as MediaQueryList;
    },
  });

  return {
    setMobile(next: boolean) {
      width = next ? 768 : 1024;
      queries.forEach((query) => query.update());
    },
    restore() {
      if (original) Object.defineProperty(window, 'matchMedia', original);
      else Reflect.deleteProperty(window, 'matchMedia');
      queries.clear();
    },
  };
}
