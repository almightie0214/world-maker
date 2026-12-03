/** jsdom에 없는 popover 열림/닫힘 수명만 대체한다. top layer·inert·배치는 검증하지 않는다. */
export function mockPopover() {
  const show = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'showPopover');
  const hide = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'hidePopover');
  Object.defineProperty(HTMLElement.prototype, 'showPopover', { configurable: true, value(this: HTMLElement) { this.style.display = 'flex'; } });
  Object.defineProperty(HTMLElement.prototype, 'hidePopover', { configurable: true, value(this: HTMLElement) { this.style.display = 'none'; } });
  return () => {
    if (show) Object.defineProperty(HTMLElement.prototype, 'showPopover', show); else delete (HTMLElement.prototype as unknown as Record<string, unknown>).showPopover;
    if (hide) Object.defineProperty(HTMLElement.prototype, 'hidePopover', hide); else delete (HTMLElement.prototype as unknown as Record<string, unknown>).hidePopover;
  };
}
